from decimal import Decimal
import json
from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError
from django.db import transaction
from rest_framework import serializers

from .models import (
    AttributeModel,
    AttributeValueModel,
    CategoryModel,
    ProductImageModel,
    ProductModel,
    VariantAttributeModel,
    VariantModel,
    ColorModel,
    ColorVariantModel,
    MAX_STOCK,
    variant_configuration_batch,
    validate_product_variant_combinations,
)
from .exceptions import AuthError


def _is_super_admin(user):
    return bool(
        user and getattr(user, "is_authenticated", False)
        and getattr(user, "is_superuser", False)
    )


def _is_website_admin(user):
    return bool(
        user and getattr(user, "is_authenticated", False)
        and getattr(user, "is_staff", False)
        and not getattr(user, "is_superuser", False)
    )


def _can_manage_attribute_values(user):
    return _is_super_admin(user) or _is_website_admin(user)


def _normalize_assignments(assignments, user):
    normalized = {}
    seen_keys = set()
    for raw_key, raw_value in assignments.items():
        key = raw_key.strip()
        value = raw_value.strip()
        if not key or not value:
            raise serializers.ValidationError(
                {"attributes": "Attribute keys and values cannot be blank."}
            )
        if key in seen_keys:
            raise serializers.ValidationError(
                {"attributes": f'Duplicate attribute key "{key}".'}
            )
        seen_keys.add(key)
        try:
            attribute = AttributeModel.objects.get(key=key)
        except AttributeModel.DoesNotExist:
            raise serializers.ValidationError(
                {"attributes": f'Unknown attribute key "{key}".'}
            )
        if not attribute.values.filter(value=value).exists() and not _can_manage_attribute_values(user):
            raise serializers.ValidationError(
                {"attributes": f'Unknown value "{value}" for "{key}".'}
            )
        normalized[key] = value
    return normalized


def _raise_integrity_validation(exc):
    cause = getattr(exc, "__cause__", None)
    diagnostic = getattr(cause, "diag", None)
    constraint = getattr(diagnostic, "constraint_name", None)
    fields = {
        "productmodel_title_key": "title",
        "productmodel_slug_key": "slug",
        "product_productmodel_title_key": "title",
        "product_productmodel_slug_key": "slug",
        "product_categorymodel_name_key": "name",
        "product_categorymodel_slug_key": "slug",
        "product_attributemodel_key_key": "key",
        "product_colormodel_value_key": "value",
        "product_colormodel_label_key": "label",
        "product_colormodel_hex_key": "hex",
        "unique_value_per_attribute": "attributes",
        "unique_variant_attribute_value": "variants",
        "unique_color_per_variant": "variants",
    }
    if constraint in fields:
        raise serializers.ValidationError(
            {fields[constraint]: "The value conflicts with an existing record."}
        ) from exc
    if constraint:
        related_fields = {
            "category_id": "category",
            "color_id": "color",
            "attribute_value_id": "attributes",
            "product_id": "product",
            "variant_id": "variants",
        }
        for column, field in related_fields.items():
            if column in constraint:
                raise serializers.ValidationError(
                    {field: "The related record no longer exists."}
                ) from exc
    raise exc


def _django_validation_error(exc):
    detail = exc.message_dict if hasattr(exc, "message_dict") else {"detail": exc.messages}
    raise serializers.ValidationError(detail) from exc


class _StrictSerializerMixin:
    allowed_fields = ()

    def to_internal_value(self, data):
        if not isinstance(data, dict):
            raise serializers.ValidationError("Expected a JSON object.")
        unexpected = set(data) - set(self.allowed_fields)
        if unexpected:
            raise serializers.ValidationError(
                {key: "This field is not allowed." for key in unexpected}
            )
        return super().to_internal_value(data)


class _ModelValidationErrorMixin:
    def create(self, validated_data):
        try:
            return super().create(validated_data)
        except DjangoValidationError as exc:
            _django_validation_error(exc)
        except IntegrityError as exc:
            _raise_integrity_validation(exc)

    def update(self, instance, validated_data):
        try:
            return super().update(instance, validated_data)
        except DjangoValidationError as exc:
            _django_validation_error(exc)
        except IntegrityError as exc:
            _raise_integrity_validation(exc)


class CategorySerializer(
    _ModelValidationErrorMixin, _StrictSerializerMixin, serializers.ModelSerializer
):
    allowed_fields = ("name",)
    name = serializers.CharField(max_length=100, trim_whitespace=True)

    class Meta:
        model = CategoryModel
        fields = ["id", "name", "slug"]
        read_only_fields = ["id", "slug"]


class AttributeValueSerializer(serializers.ModelSerializer):
    key = serializers.CharField(source="attribute.key", read_only=True)

    class Meta:
        model = AttributeValueModel
        fields = ["id", "key", "value", "label"]


class AttributeSerializer(serializers.ModelSerializer):
    values = AttributeValueSerializer(many=True, read_only=True)

    class Meta:
        model = AttributeModel
        fields = ["id", "key", "label", "values"]
        read_only_fields = ["id"]

class JSONListField(serializers.ListField):
    def to_internal_value(self, data):
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except (TypeError, ValueError):
                self.fail("not_a_list")

        return super().to_internal_value(data)

class AttributeKeyReadSerializer(serializers.ModelSerializer):
    label = serializers.SerializerMethodField()

    class Meta:
        model = AttributeModel
        fields = ["key", "label"]

    def get_label(self, obj):
        return obj.label or obj.key


class AttributeValueReadSerializer(serializers.ModelSerializer):
    label = serializers.SerializerMethodField()

    class Meta:
        model = AttributeValueModel
        fields = ["value", "label"]

    def get_label(self, obj):
        return obj.label or obj.value


class AttributeValuesReadSerializer(AttributeKeyReadSerializer):
    values = AttributeValueReadSerializer(many=True, read_only=True)

    class Meta(AttributeKeyReadSerializer.Meta):
        fields = ["key", "label", "values"]


class AttributeKeySerializer(
    _ModelValidationErrorMixin, _StrictSerializerMixin, serializers.ModelSerializer
):
    allowed_fields = ("key", "label")

    class Meta:
        model = AttributeModel
        fields = ["id", "key", "label"]
        read_only_fields = ["id"]

    def validate(self, attrs):
        request = self.context.get("request")
        if not _is_super_admin(getattr(request, "user", None)):
            raise serializers.ValidationError(
                {"key": "Only a super admin may create or modify attribute keys."}
            )
        return attrs


class AttributeValueManagementSerializer(
    _ModelValidationErrorMixin, _StrictSerializerMixin, serializers.ModelSerializer
):
    allowed_fields = ("attribute", "value", "label")

    class Meta:
        model = AttributeValueModel
        fields = ["id", "attribute", "value", "label"]
        read_only_fields = ["id"]

    def validate(self, attrs):
        user = getattr(self.context.get("request"), "user", None)
        if not _can_manage_attribute_values(user):
            raise serializers.ValidationError(
                {"value": "Only admins may manage attribute values."}
            )
        if _is_website_admin(user) and self.instance:
            raise serializers.ValidationError(
                {"value": "Website admins may add values but cannot edit existing values."}
            )
        return attrs


class VariantFieldsSerializer(_StrictSerializerMixin, serializers.Serializer):
    allowed_fields = ("base_price", "discounted_price", "stock", "attributes", "color")
    base_price = serializers.DecimalField(
        max_digits=15, decimal_places=2, min_value=Decimal("0.01")
    )
    discounted_price = serializers.DecimalField(
        max_digits=15,
        decimal_places=2,
        min_value=Decimal("0.01"),
        required=False,
        allow_null=True,
    )
    stock = serializers.IntegerField(min_value=0, max_value=MAX_STOCK)
    attributes = serializers.DictField(
        child=serializers.CharField(max_length=100, trim_whitespace=True),
        required=False,
    )
    color = serializers.IntegerField(required=False, allow_null=True, min_value=1)

def validate(self, attrs):
    base_price = attrs.get("base_price")
    if base_price is not None and not base_price.is_finite():
        raise serializers.ValidationError(
            {"base_price": "Enter a finite decimal value."}
        )

    discount = attrs.get("discounted_price")
    if discount is not None and not discount.is_finite():
        raise serializers.ValidationError(
            {"discounted_price": "Enter a finite decimal value."}
        )

    if self.instance is not None:
        if base_price is None:
            base_price = self.instance.base_price
        if discount is None:
            discount = self.instance.discounted_price

    if discount is not None and base_price is not None and discount >= base_price:
        raise serializers.ValidationError(
            {"discounted_price": "Must be less than base_price."}
        )

    return attrs

    def validate_color(self, color):
        if color is None:
            return None
        if not ColorModel.objects.filter(id=color).exists():
            raise serializers.ValidationError("Invalid color.")
        return color

    def validate_attributes(self, assignments):
        user = getattr(self.context.get("request"), "user", None)
        return _normalize_assignments(assignments, user)


class VariantWriteSerializer(VariantFieldsSerializer):
    allowed_fields = ("id", *VariantFieldsSerializer.allowed_fields)
    id = serializers.IntegerField(required=False, min_value=1)


class ProductImageSerializer(serializers.ModelSerializer):
    image = serializers.ImageField(required=False)
    url = serializers.SerializerMethodField()

    class Meta:
        model = ProductImageModel
        fields = ["id", "image", "url", "alt"]
        read_only_fields = ["id", "url"]

    def get_url(self, obj):
        if not obj.image:
            return None
        request = self.context.get("request")
        return request.build_absolute_uri(obj.image.url) if request else obj.image.url

    def update(self, instance, validated_data):
        try:
            return super().update(instance, validated_data)
        except DjangoValidationError as exc:
            _django_validation_error(exc)
        except IntegrityError as exc:
            _raise_integrity_validation(exc)


class ProductImageOutputSerializer(serializers.ModelSerializer):
    url = serializers.SerializerMethodField()
    alt = serializers.SerializerMethodField()

    class Meta:
        model = ProductImageModel
        fields = ["id" ,"url", "alt"]

    def get_url(self, obj):
        if not obj.image:
            return None
        request = self.context.get("request")
        return request.build_absolute_uri(obj.image.url) if request else obj.image.url

    def get_alt(self, obj):
        if not obj.alt:
            return obj.product.title
        return obj.alt


def _price_value(value):
    if value is None:
        return None
    amount = Decimal(value)
    if amount == amount.to_integral_value():
        return int(amount)
    return str(amount)


def _attribute_list_from_variants(variants):
    values_by_key = {}
    labels_by_key = {}
    for variant in variants:
        assignments = getattr(variant, "_prefetched_objects_cache", {}).get(
            "attributes", variant.attributes.all()
        )
        for assignment in assignments:
            value = assignment.attribute_value
            attribute = value.attribute
            values_by_key.setdefault(attribute.key, {})[value.value] = (
                value.label or value.value
            )
            labels_by_key[attribute.key] = attribute.label or attribute.key
    return [
        {
            "key": key,
            "label": labels_by_key[key],
            "values": [
                {"label": values_by_key[key][value], "value": value}
                for value in sorted(values_by_key[key])
            ],
        }
        for key in sorted(values_by_key)
    ]

def _color_list_from_variants(variants):
    seen = {}
    for variant in variants:
        colors = getattr(variant, "_prefetched_objects_cache", {}).get(
            "colors", variant.colors.all()
        )
        for item in colors:
            c = item.color
            seen.setdefault(c.id, {
                "value": c.value,
                "label": c.label or c.value,
                "hex": c.hex,
            })
    return list(seen.values())




class ProductListSerializer(serializers.ModelSerializer):
    id = serializers.IntegerField(read_only=True)
    title = serializers.CharField(read_only=True)
    category = serializers.CharField(source="category.slug", read_only=True)
    category_label = serializers.CharField(source="category.name", read_only=True)
    stock = serializers.IntegerField(source="total_stock", read_only=True)
    base_price = serializers.SerializerMethodField()
    discounted_price = serializers.SerializerMethodField()
    images = ProductImageOutputSerializer(many=True, read_only=True)
    attribute_list = serializers.SerializerMethodField()
    is_available = serializers.BooleanField(read_only=True)
    color_list = serializers.SerializerMethodField()

    class Meta:
        model = ProductModel
        fields = [
            "id", "title", "category", "category_label", "description", "stock",
            "base_price", "discounted_price", "images", "attribute_list",
            "is_available","color_list",
        ]

    def get_color_list(self, obj):
        variants = getattr(obj, "_prefetched_objects_cache", {}).get(
            "variants", obj.variants.all()
        )
        return _color_list_from_variants(variants)

    def get_base_price(self, obj):
        return _price_value(getattr(obj, "list_base_price", None))

    def get_discounted_price(self, obj):
        return _price_value(getattr(obj, "list_discounted_price", None))

    def get_attribute_list(self, obj):
        variants = getattr(obj, "_prefetched_objects_cache", {}).get(
            "variants", obj.variants.all()
        )
        return _attribute_list_from_variants(variants)


class VariantReadSerializer(serializers.ModelSerializer):
    base_price = serializers.SerializerMethodField()
    discounted_price = serializers.SerializerMethodField()
    attributes = serializers.SerializerMethodField()
    color = serializers.SerializerMethodField()

    class Meta:
        model = VariantModel
        fields = ["id", "stock", "base_price", "discounted_price", "attributes", "color"]

    def get_color(self, obj):
        colors = getattr(obj, "_prefetched_objects_cache", {}).get(
            "colors", obj.colors.all()
        )
        if not colors:
            return None

        color = colors[0].color
        return {
            "value": color.value,
            "label": color.label or color.value,
            "hex": color.hex,
        }

    def get_base_price(self, obj):
        return _price_value(obj.base_price)

    def get_discounted_price(self, obj):
        return _price_value(obj.discounted_price)

    def get_attributes(self, obj):
        assignments = getattr(obj, "_prefetched_objects_cache", {}).get(
            "attributes", obj.attributes.all()
        )
        return {
            item.attribute_value.attribute.key: item.attribute_value.value
            for item in assignments
        }


class ProductDetailSerializer(serializers.ModelSerializer):
    id = serializers.IntegerField(read_only=True)
    category = serializers.CharField(source="category.slug", read_only=True)
    category_label = serializers.CharField(source="category.name", read_only=True)
    images = ProductImageOutputSerializer(many=True, read_only=True)
    is_available = serializers.BooleanField(read_only=True)
    stock = serializers.IntegerField(source="total_stock", read_only=True)
    attribute_list = serializers.SerializerMethodField()
    variants = VariantReadSerializer(many=True, read_only=True)
    color_list = serializers.SerializerMethodField()

    class Meta:
        model = ProductModel
        fields = [
            "id", "title", "category", "category_label", "description", "images",
            "is_available", "stock", "attribute_list", "variants", "color_list"
        ]

    def get_attribute_list(self, obj):
        variants = getattr(obj, "_prefetched_objects_cache", {}).get(
            "variants", obj.variants.all()
        )
        return _attribute_list_from_variants(variants)

    def get_color_list(self, obj):
        variants = getattr(obj, "_prefetched_objects_cache", {}).get(
            "variants", obj.variants.all()
        )
        return _color_list_from_variants(variants)

class ProductSerializer(serializers.ModelSerializer):
    title = serializers.CharField(max_length=100, trim_whitespace=True)
    category = serializers.PrimaryKeyRelatedField(queryset=CategoryModel.objects.all())
    images = serializers.ListField(
        child=serializers.ImageField(allow_empty_file=False),
        required=False,
        write_only=True,
    )
    remove_image_ids = JSONListField(
        child=serializers.IntegerField(min_value=1), required=False, write_only=True
    )
    variants = VariantWriteSerializer(many=True, required=False)
    is_available = serializers.BooleanField(required=True)

    class Meta:
        model = ProductModel
        fields = [
            "id", "title", "slug", "description", "category", "images",
            "remove_image_ids", "variants",'is_available',
        ]
        read_only_fields = ["id", "slug"]
        extra_kwargs = {"description": {"required": True}}

    def to_internal_value(self, data):
        if not isinstance(data, dict):
            raise serializers.ValidationError("Expected a JSON object.")
        unexpected = set(data) - self.allowed_input_fields
        if unexpected:
            raise serializers.ValidationError(
                {key: "This field is not allowed." for key in unexpected}
            )
        return super().to_internal_value(data)

    def validate_title(self, title):
        title = title.strip()
        queryset = ProductModel.objects.filter(title=title)
        if self.instance:
            queryset = queryset.exclude(pk=self.instance.pk)
        if queryset.exists():
            raise AuthError("A product with this title already exists.")
        return title

    allowed_input_fields = frozenset(
        {
            "title",
            "description",
            "category",
            "images",
            "remove_image_ids",
            "variants",
            "is_available"
        }
    )

    def _validate_assignments(self, assignments, field):
        user = getattr(self.context.get("request"), "user", None)
        try:
            return _normalize_assignments(assignments, user)
        except serializers.ValidationError as exc:
            raise serializers.ValidationError({field: exc.detail}) from exc

    def validate_variants(self, variants):
        if not variants:
            raise serializers.ValidationError("A product must have at least one variant.")
        ids = [item["id"] for item in variants if "id" in item]
        if len(ids) != len(set(ids)):
            raise serializers.ValidationError("A variant ID may appear only once.")
        if ids:
            if self.instance is None:
                raise serializers.ValidationError(
                    "Variant IDs may only reference variants of this product."
                )
            owned = set(
                self.instance.variants.filter(pk__in=ids).values_list("pk", flat=True)
            )
            if owned != set(ids):
                raise serializers.ValidationError(
                    "A variant ID does not belong to this product."
                )

        combinations = set()
        for item in variants:
            assignments = item.get("attributes", {})
            if assignments:
                assignments = self._validate_assignments(assignments, field="variants")
                item["attributes"] = assignments
            else:
                assignments = {}
            color = item.get("color")
            if color is None or color <= 0:
                color = None
            if assignments and color is not None:
                combination = (tuple(sorted(assignments.items())), color)
                if combination in combinations:
                    raise serializers.ValidationError(
                        "Duplicate variant combination (attributes + color)."
                    )
                combinations.add(combination)
        return variants

    def validate_images(self, images):
        maximum = getattr(settings, "MAX_IMAGE_PER_PRODUCT", 8)
        if len(images) > maximum:
            raise serializers.ValidationError(f"Maximum {maximum} images are allowed.")
        max_size = getattr(settings, "MAX_IMAGE_SIZE", 5 * 1024 * 1024)
        for image in images:
            if getattr(image, "size", 0) > max_size:
                raise serializers.ValidationError(
                    f"Each image must not exceed {max_size // (1024 * 1024)} MB."
                )
        return images

    def validate_remove_image_ids(self, ids):
        if len(ids) != len(set(ids)):
            raise serializers.ValidationError("Image IDs must be unique.")
        if self.instance and ids:
            owned = set(self.instance.images.filter(pk__in=ids).values_list("pk", flat=True))
            if owned != set(ids):
                raise serializers.ValidationError("An image ID does not belong to this product.")
        return ids

    def validate(self, attrs):
        if self.instance is None and not attrs.get("variants"):
            raise serializers.ValidationError(
                {"variants": "At least one variant is required to create a product."}
            )
        variants = attrs.get("variants")
        if variants is not None and not variants:
            raise serializers.ValidationError(
                {"variants": "A product must retain at least one variant."}
            )
        if self.instance:
            kept_images = self.instance.images.exclude(
                pk__in=attrs.get("remove_image_ids", [])
            ).count()
            new_images = len(attrs.get("images", []))
            maximum = getattr(settings, "MAX_IMAGE_PER_PRODUCT", 8)
            if kept_images + new_images > maximum:
                raise serializers.ValidationError(
                    {"images": f"Maximum {maximum} images are allowed."}
                )
        return attrs

    def _resolve_assignment(self, key, value):
        key, value = key.strip(), value.strip()
        try:
            attribute = AttributeModel.objects.get(key=key)
        except AttributeModel.DoesNotExist:
            raise serializers.ValidationError(
                {"attributes": f'Attribute "{key}" no longer exists.'}
            )
        attribute_value = AttributeValueModel.objects.filter(
            attribute=attribute, value=value
        ).first()
        if attribute_value is None:
            user = getattr(self.context.get("request"), "user", None)
            if not _can_manage_attribute_values(user):
                raise serializers.ValidationError(
                    {"attributes": f'Value "{value}" does not exist for "{key}".'}
                )
            attribute_value, _ = AttributeValueModel.objects.get_or_create(
                attribute=attribute, value=value
            )
        return attribute_value

    def _replace_variants(self, product, variants_data):
        existing = {variant.pk: variant for variant in product.variants.all()}
        requested_ids = [item["id"] for item in variants_data if "id" in item]
        if len(requested_ids) != len(set(requested_ids)):
            raise serializers.ValidationError(
                {"variants": "A variant ID may appear only once."}
            )
        if not set(requested_ids).issubset(existing):
            raise serializers.ValidationError(
                {"variants": "A variant ID does not belong to this product."}
            )
        retained = set()
        with variant_configuration_batch():
            for data in variants_data:
                item = dict(data)
                variant_id = item.pop("id", None)
                attributes_supplied = "attributes" in item
                desired_values = {}
                if attributes_supplied:
                    for key, raw_value in item["attributes"].items():
                        value = self._resolve_assignment(key, raw_value)
                        desired_values[value.attribute_id] = value

                color = None
                color_supplied = "color" in item
                if color_supplied and item["color"] is not None:
                    try:
                        color = ColorModel.objects.get(pk=item["color"])
                    except ColorModel.DoesNotExist:
                        raise serializers.ValidationError(
                            {"color": "The selected color no longer exists."}
                        )

                if variant_id is not None:
                    variant = existing[variant_id]
                    for field in ("base_price", "discounted_price", "stock"):
                        if field in item:
                            setattr(variant, field, item[field])
                    variant.save()
                    retained.add(variant.pk)
                    current_assignments = {
                        assignment.attribute_value.attribute_id: assignment
                        for assignment in variant.attributes.select_related(
                            "attribute_value"
                        )
                    }
                else:
                    required_fields = ("base_price", "stock")
                    missing_fields = [field for field in required_fields if field not in item]

                    if missing_fields:
                        raise serializers.ValidationError({
                            "variants": {
                                "missing_fields": missing_fields,
                                "message": "New variants require base_price and stock."
                            }
                        })

                    VariantModel.objects.create_complete(
                        product=product,
                        variant_attributes=list(desired_values.values()),
                        color=color,
                        base_price=item["base_price"],
                        discounted_price=item.get("discounted_price"),
                        stock=item["stock"],
                    )
                    continue

                if attributes_supplied:
                    for attribute_id, value in desired_values.items():
                        assignment = current_assignments.pop(attribute_id, None)
                        if assignment is None:
                            VariantAttributeModel.objects.create(
                                variant=variant, attribute_value=value
                            )
                        elif assignment.attribute_value_id != value.pk:
                            assignment.attribute_value = value
                            assignment.save()

                    if current_assignments:
                        VariantAttributeModel.objects.filter(
                            pk__in=[item.pk for item in current_assignments.values()]
                        ).delete()

                if color_supplied:
                    color_assignment = variant.colors.first()
                    if color is not None:
                        if color_assignment:
                            color_assignment.color = color
                            color_assignment.save()
                        else:
                            ColorVariantModel.objects.create(variant=variant, color=color)
                    elif color_assignment:
                        color_assignment.delete()

            omitted = set(existing) - retained
            if omitted:
                VariantModel.objects.filter(pk__in=omitted).delete()

        validate_product_variant_combinations(product.pk)
        getattr(product, "_prefetched_objects_cache", {}).pop("variants", None)

    def create(self, validated_data):
        saved_files = []
        success = False
        try:
            with transaction.atomic():
                images = validated_data.pop("images", [])
                validated_data.pop("remove_image_ids", None)
                variants = validated_data.pop("variants")
                first_variant = {
                    field: variants[0].get(field)
                    for field in ("base_price", "discounted_price", "stock")
                }
                first_attributes = [
                    self._resolve_assignment(key, value)
                    for key, value in variants[0].get("attributes", {}).items()
                ]
                first_color = None
                if variants[0].get("color"):
                    try:
                        first_color = ColorModel.objects.get(pk=variants[0]["color"])
                    except ColorModel.DoesNotExist:
                        raise serializers.ValidationError(
                            {"color": "The selected color no longer exists."}
                        )
                product = ProductModel.objects.create_with_first_variant(
                    variant_data=first_variant,
                    variant_attributes=first_attributes,
                    color=first_color,
                    **validated_data,
                )
                variants = [dict(variant) for variant in variants]
                variants[0]["id"] = product.variants.get().pk
                self._replace_variants(product, variants)
                for image_data in images:
                    image = ProductImageModel.objects.create(
                        product=product, image=image_data
                    )
                    saved_files.append((image.image.storage, image.image.name))
                product.full_clean()
            success = True
            return product
        except DjangoValidationError as exc:
            _django_validation_error(exc)
        except IntegrityError as exc:
            _raise_integrity_validation(exc)
        finally:
            if not success:
                for storage, name in saved_files:
                    storage.delete(name)

    def update(self, instance, validated_data):
        saved_files = []
        success = False
        try:
            with transaction.atomic():
                product = ProductModel.objects.select_for_update().get(pk=instance.pk)
                images = validated_data.pop("images", [])
                removed = validated_data.pop("remove_image_ids", [])
                variants = validated_data.pop("variants", None)
                if len(removed) != len(set(removed)):
                    raise serializers.ValidationError(
                        {"remove_image_ids": "Image IDs must be unique."}
                    )
                if removed:
                    owned = set(
                        product.images.filter(pk__in=removed).values_list(
                            "pk", flat=True
                        )
                    )
                    if owned != set(removed):
                        raise serializers.ValidationError(
                            {"remove_image_ids": "An image ID does not belong to this product."}
                        )
                remaining_images = product.images.exclude(pk__in=removed).count()
                maximum = getattr(settings, "MAX_IMAGE_PER_PRODUCT", 8)
                if remaining_images + len(images) > maximum:
                    raise serializers.ValidationError(
                        {"images": f"Maximum {maximum} images are allowed."}
                    )
                for field, value in validated_data.items():
                    setattr(product, field, value)
                product.save()
                if removed:
                    product.images.filter(pk__in=removed).delete()
                if variants is not None:
                    self._replace_variants(product, variants)
                for image_data in images:
                    image = ProductImageModel.objects.create(
                        product=product, image=image_data
                    )
                    saved_files.append((image.image.storage, image.image.name))
            success = True
            return product
        except DjangoValidationError as exc:
            _django_validation_error(exc)
        except IntegrityError as exc:
            _raise_integrity_validation(exc)
        finally:
            if not success:
                for storage, name in saved_files:
                    storage.delete(name)


class ProductPaginationSerializer(serializers.Serializer):
    count = serializers.IntegerField(read_only=True)
    page = serializers.IntegerField(read_only=True)
    page_size = serializers.IntegerField(read_only=True)
    total_pages = serializers.IntegerField(read_only=True)
    results = ProductListSerializer(many=True, read_only=True)


AllProductSerializer = ProductDetailSerializer



class ProductCreateSerializer(ProductSerializer):
    variants = VariantFieldsSerializer(many=True, required=True)
    allowed_input_fields = frozenset({
        "title", "description", "category", "images", "variants", "is_available"
    })

    class Meta(ProductSerializer.Meta):
        fields = [
            "id", "title", "slug", "description", "category", "images",
            "variants", "is_available"
        ]

class ColorSerializer(serializers.ModelSerializer):
    class Meta:
        model = ColorModel
        fields = ["id","value","label","hex"]
