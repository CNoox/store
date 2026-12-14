import re

from rest_framework.exceptions import ParseError
from rest_framework.parsers import DataAndFiles, MultiPartParser


_FIELD_PATH_RE = re.compile(r"^([^\[\]]+)((?:\[[^\[\]]+\])*)$")
_FIELD_SEGMENT_RE = re.compile(r"\[([^\[\]]+)\]")


class ProductMultipartParser(MultiPartParser):
    def parse(self, stream, media_type=None, parser_context=None):
        parsed = super().parse(
            stream, media_type=media_type, parser_context=parser_context
        )
        return DataAndFiles(self._normalize_form_data(parsed.data), parsed.files)

    def _normalize_form_data(self, form_data):
        normalized = {}
        paths = []
        variant_indexes = set()

        for key, values in form_data.lists():
            match = _FIELD_PATH_RE.fullmatch(key)
            if not match:
                paths.append(([key], values[-1]))
                continue

            root, suffix = match.groups()
            segments = [root]
            if suffix:
                bracket_segments = _FIELD_SEGMENT_RE.findall(suffix)
                if "".join(f"[{segment}]" for segment in bracket_segments) != suffix:
                    paths.append(([key], values[-1]))
                    continue
                segments.extend(bracket_segments)

            if len(segments) > 1 and segments[0] == "variants":
                index = segments[1]
                if not index.isdecimal():
                    raise ParseError("Variant indexes must be non-negative integers.")
                variant_indexes.add(int(index))
            paths.append((segments, values[-1]))

        if variant_indexes and variant_indexes != set(range(len(variant_indexes))):
            raise ParseError("Variant indexes must be contiguous and start at zero.")

        for path, value in paths:
            self._insert_value(normalized, path, value)

        return normalized

    def _insert_value(self, container, path, value):
        segment = path[0]

        if isinstance(container, list):
            if not segment.isdecimal():
                raise ParseError("Conflicting multipart field paths.")
            index = int(segment)
            while len(container) <= index:
                container.append(None)
            if len(path) == 1:
                container[index] = value
                return
            child = container[index]
            if child is None:
                child = [] if path[1].isdecimal() else {}
                container[index] = child
            self._insert_value(child, path[1:], value)
            return

        if not isinstance(container, dict):
            raise ParseError("Conflicting multipart field paths.")
        if len(path) == 1:
            container[segment] = value
            return

        child = container.get(segment)
        if child is None:
            child = [] if path[1].isdecimal() else {}
            container[segment] = child
        self._insert_value(child, path[1:], value)
