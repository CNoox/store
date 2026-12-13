from decimal import Decimal

from django.conf import settings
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
    ColorVariantModel
)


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


class CategorySerializer(serializers.ModelSerializer):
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


class AttributeKeySerializer(_StrictSerializerMixin, serializers.ModelSerializer):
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
    _StrictSerializerMixin, serializers.ModelSerializer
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
    allowed_fields = ("base_price", "discounted_price", "stock", "attributes","color")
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
    stock = serializers.IntegerField(min_value=0)
    attributes = serializers.DictField(
        child=serializers.CharField(max_length=100, trim_whitespace=True),
        default=dict,
    )
    color = serializers.IntegerField()

    def validate(self, attrs):
        discount = attrs.get("discounted_price")
        if discount is not None and discount >= attrs["base_price"]:
            raise serializers.ValidationError(
                {"discounted_price": "Must be less than base_price."}
            )
        return attrs

    def validate_color(self, color):
        if not ColorModel.objects.filter(id=color).exists():
            raise serializers.ValidationError("Invalid color.")
        return color

    def validate_attributes(self, assignments):
        for key, value in assignments.items():
            if not key:
                raise serializers.ValidationError("Attribute key cannot be blank.")
            if not AttributeModel.objects.filter(key=key).exists():
                raise serializers.ValidationError("Attribute key does not exist.")
            if not value.strip():
                raise serializers.ValidationError(
                    {key: "Attribute value cannot be blank."}
                )
            if not AttributeValueModel.objects.filter(value=value).exists():
                raise serializers.ValidationError("Attribute value does not exist.")
        return assignments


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


class ProductImageOutputSerializer(serializers.ModelSerializer):
    url = serializers.SerializerMethodField()

    class Meta:
        model = ProductImageModel
        fields = ["url", "alt"]

    def get_url(self, obj):
        if not obj.image:
            return None
        request = self.context.get("request")
        return request.build_absolute_uri(obj.image.url) if request else obj.image.url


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
    values = []
    temp_id = ""
    for variant in variants:
        colors = getattr(variant, "_prefetched_objects_cache", {}).get(
            "colors", variant.colors.all()
        )
        for color in colors:
            value = color.color.value
            label = color.color.label or color.color.value
            hex_color = color.color.hex
            if temp_id != color.color.id:
                values.append({"value": value, "label": label, "hex": hex_color})
                temp_id = color.color.id
    return values




class ProductListSerializer(serializers.ModelSerializer):
    id = serializers.IntegerField(read_only=True)
    title = serializers.CharField(read_only=True)
    category = serializers.CharField(source="category.slug", read_only=True)
    category_label = serializers.CharField(source="category.name", read_only=True)
    stock = serializers.IntegerField(source="total_stock", read_only=True)
    base_price = serializers.SerializerMethodField()
    discounted_price = serializers.SerializerMethodField()
    images = serializers.SerializerMethodField()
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

    def get_images(self, obj):
        prefetched = getattr(obj, "card_images", None)
        images = prefetched if prefetched is not None else obj.images.all()
        first = next(iter(images), None)
        return (
            [ProductImageOutputSerializer(first, context=self.context).data]
            if first is not None else []
        )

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
        colors = colors.first()
        if not colors:
            return None
        value = colors.color.value
        label = colors.color.label or colors.color.value
        hex_color = colors.color.hex
        color_dict = {"value": value, "label": label, "hex": hex_color}
        return color_dict

    def get_base_price(self, obj):
        return _price_value(obj.base_price)

    def get_discounted_price(self, obj):
        return _price_value(obj.discounted_price)

    def get_attributes(self, obj):
        assignments = obj.attributes.all()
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
    category = serializers.PrimaryKeyRelatedField(queryset=CategoryModel.objects.all())
    images = serializers.ListField(
        child=serializers.ImageField(), required=False, write_only=True
    )
    remove_image_ids = serializers.ListField(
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
        extra_kwargs = {"description": {"required": False}}

    def to_internal_value(self, data):
        if not isinstance(data, dict):
            raise serializers.ValidationError("Expected a JSON object.")
        unexpected = set(data) - self.allowed_input_fields
        if unexpected:
            raise serializers.ValidationError(
                {key: "This field is not allowed." for key in unexpected}
            )
        return super().to_internal_value(data)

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
        may_create_values = _can_manage_attribute_values(user)
        for key, value in assignments.items():
            key = key.strip()
            value = value.strip()
            if not key or not value:
                raise serializers.ValidationError(
                    {field: "Attribute key and value cannot be blank."}
                )
            try:
                attribute = AttributeModel.objects.get(key=key)
            except AttributeModel.DoesNotExist:
                raise serializers.ValidationError(
                    {field: f'Unknown attribute key "{key}".'}
                )
            if not may_create_values and not attribute.values.filter(value=value).exists():
                raise serializers.ValidationError(
                    {field: f'Unknown value "{value}" for attribute "{key}".'}
                )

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
            if not assignments:
                raise serializers.ValidationError(
                    "Variant attributes cannot be blank."
                )
            color = item.get("color", {})
            if not color:
                raise serializers.ValidationError("Variant color cannot be blank.")
            self._validate_assignments(assignments, field="variants")
            combination = tuple(sorted(
                (key.strip(), value.strip())
                for key, value in assignments.items()
            ))
            if combination in combinations:
                raise serializers.ValidationError("Duplicate variant combination.")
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
        attribute = AttributeModel.objects.get(key=key)
        attribute_value = AttributeValueModel.objects.filter(
            attribute=attribute, value=value
        ).first()
        if attribute_value is None:
            user = getattr(self.context.get("request"), "user", None)
            if not _can_manage_attribute_values(user):
                raise serializers.ValidationError(
                    {"attributes": f'Value "{value}" does not exist for "{key}".'}
                )
            attribute_value = AttributeValueModel.objects.create(
                attribute=attribute, value=value
            )
        return attribute_value

    def _replace_variants(self, product, variants_data):
        existing = {variant.pk: variant for variant in product.variants.all()}
        retained = set()
        for data in variants_data:
            item = dict(data)
            variant_id = item.pop("id", None)
            if variant_id:
                variant = existing[variant_id]
                for field in ("base_price", "discounted_price", "stock"):
                    setattr(variant, field, item.get(field))
                variant.save()
                variant.attributes.all().delete()
                retained.add(variant.pk)
            else:
                variant = VariantModel.objects.create(product=product, **{
                    field: item.get(field)
                    for field in ("base_price", "discounted_price", "stock")
                })
            for key, raw_value in item.get("attributes", {}).items():
                value = self._resolve_assignment(key, raw_value)
                VariantAttributeModel.objects.create(
                    variant=variant, attribute_value=value
                )
            color = item.pop("color", None)
            ColorVariantModel.objects.create(variant=variant, color_id=color)
        omitted = set(existing) - retained
        if omitted:
            VariantModel.objects.filter(pk__in=omitted).delete()
        getattr(product, "_prefetched_objects_cache", {}).pop("variants", None)

    @transaction.atomic
    def create(self, validated_data):
        images = validated_data.pop("images", [])
        validated_data.pop("remove_image_ids", None)
        variants = validated_data.pop("variants")
        first_variant = dict(variants[0])
        first_variant.pop("attributes", None)
        first_variant.pop("id", None)
        first_variant.pop("color", None)
        product = ProductModel.objects.create_with_first_variant(
            variant_data=first_variant,
            **validated_data,
        )
        variants = [dict(variant) for variant in variants]
        variants[0]["id"] = product.variants.get().pk
        for image in images:
            ProductImageModel.objects.create(product=product, image=image)
        self._replace_variants(product, variants)
        product.full_clean()
        return product

    @transaction.atomic
    def update(self, instance, validated_data):
        images = validated_data.pop("images", [])
        removed = validated_data.pop("remove_image_ids", [])
        variants = validated_data.pop("variants", None)
        for field, value in validated_data.items():
            setattr(instance, field, value)
        instance.save()
        if variants is not None:
            self._replace_variants(instance, variants)
        if removed:
            instance.images.filter(pk__in=removed).delete()
        for image in images:
            ProductImageModel.objects.create(product=instance, image=image)
        return instance


class ProductPaginationSerializer(serializers.Serializer):
    count = serializers.IntegerField(read_only=True)
    page = serializers.IntegerField(read_only=True)
    page_size = serializers.IntegerField(read_only=True)
    total_pages = serializers.IntegerField(read_only=True)
    results = ProductListSerializer(many=True, read_only=True)


AllProductSerializer = ProductDetailSerializer
JSONListField = serializers.ListField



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
