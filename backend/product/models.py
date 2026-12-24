from decimal import Decimal, InvalidOperation
from contextlib import contextmanager
from contextvars import ContextVar
import re
import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models, transaction
from django.db.models import F, Q
from django.utils.text import slugify
from PIL import Image, UnidentifiedImageError


MAX_STOCK = 2147483647
_variant_configuration_batch = ContextVar(
    "variant_configuration_batch", default=False
)


@contextmanager
def variant_configuration_batch():
    token = _variant_configuration_batch.set(True)
    try:
        yield
    finally:
        _variant_configuration_batch.reset(token)


def _unique_slug(instance, value, fallback):
    base = slugify(value) or f"{fallback}-{uuid.uuid4().hex[:12]}"
    max_length = instance._meta.get_field("slug").max_length
    base = base[:max_length].rstrip("-") or fallback
    candidate = base
    suffix = 2
    queryset = type(instance)._default_manager
    while queryset.filter(slug=candidate).exclude(pk=instance.pk).exists():
        tail = f"-{suffix}"
        candidate = f"{base[:max_length - len(tail)].rstrip('-')}{tail}"
        suffix += 1
    return candidate


def _variant_combination(variant_id):
    assignments = list(
        VariantAttributeModel.objects.filter(variant_id=variant_id)
        .values_list("attribute_value__attribute_id", "attribute_value_id")
        .order_by("attribute_value__attribute_id", "attribute_value_id")
    )
    colors = list(
        ColorVariantModel.objects.filter(variant_id=variant_id)
        .values_list("color_id", flat=True)
    )
    if not assignments or len(colors) != 1:
        return None
    return tuple(assignments), colors[0]


def _ensure_unique_variant_combination(product_id, variant_id):
    combination = _variant_combination(variant_id)
    if combination is None:
        return
    assignments, color_id = combination
    for other_id in VariantModel.objects.filter(product_id=product_id).exclude(
        pk=variant_id
    ).values_list("pk", flat=True):
        if _variant_combination(other_id) == (assignments, color_id):
            raise ValidationError(
                {"attributes": "This attribute and color combination already exists."}
            )


def validate_product_variant_combinations(product_id):
    seen = set()
    variant_ids = VariantModel.objects.filter(product_id=product_id).values_list(
        "pk", flat=True
    )
    for variant_id in variant_ids:
        combination = _variant_combination(variant_id)
        if combination is None:
            continue
        if combination in seen:
            raise ValidationError(
                {"variants": "This attribute and color combination already exists."}
            )
        seen.add(combination)


class ProductQuerySet(models.QuerySet):
    @transaction.atomic
    def create_with_first_variant(
        self, variant_data, *, variant_attributes=(), color=None, **kwargs
    ):
        if not variant_data:
            raise ValidationError(
                "A product must be created with a complete first variant."
            )
        product = self.model(**kwargs)
        product.title = (product.title or "").strip()
        if not product.slug:
            product.slug = _unique_slug(product, product.title, "product")
        product.full_clean()
        models.Model.save(product, force_insert=True)
        VariantModel.objects.create_complete(
            product=product,
            variant_attributes=variant_attributes,
            color=color,
            **variant_data,
        )
        return product

    def update(self, **kwargs):
        raise ValidationError("Update products through ProductModel.save().")

    def bulk_create(self, objs, **kwargs):
        raise ValidationError(
            "Create products through a transaction that also creates a variant."
        )

    def bulk_update(self, objs, fields, batch_size=None):
        raise ValidationError("Update products through ProductModel.save().")

    def delete(self):
        with transaction.atomic():
            product_ids = list(self.order_by("pk").values_list("pk", flat=True))
            list(
                ProductModel.objects.select_for_update()
                .filter(pk__in=product_ids)
                .order_by("pk")
                .values_list("pk", flat=True)
            )
            return super().delete()


class AttributeQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValidationError("Update attributes through AttributeModel.save().")

    def bulk_create(self, objs, **kwargs):
        objs = list(objs)
        keys = set()
        for obj in objs:
            obj.key = (obj.key or "").strip()
            if obj.key in keys:
                raise ValidationError({"key": "Attribute keys must be unique."})
            keys.add(obj.key)
            obj.full_clean()
        return super().bulk_create(objs, **kwargs)

    def bulk_update(self, objs, fields, batch_size=None):
        raise ValidationError("Update attributes through AttributeModel.save().")


class CategoryQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValidationError("Update categories through CategoryModel.save().")

    def bulk_create(self, objs, **kwargs):
        raise ValidationError(
            "Bulk category creation bypasses slug generation; save categories individually."
        )

    def bulk_update(self, objs, fields, batch_size=None):
        raise ValidationError("Update categories through CategoryModel.save().")

class AttributeValueQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValidationError("Update attribute values through AttributeValueModel.save().")

    def bulk_create(self, objs, **kwargs):
        objs = list(objs)
        values = set()
        for obj in objs:
            obj.value = (obj.value or "").strip()
            identity = (obj.attribute_id, obj.value)
            if identity in values:
                raise ValidationError(
                    {"value": "Attribute values must be unique within their attribute."}
                )
            values.add(identity)
            obj.full_clean()
        return super().bulk_create(objs, **kwargs)

    def bulk_update(self, objs, fields, batch_size=None):
        raise ValidationError("Update attribute values through AttributeValueModel.save().")


class VariantQuerySet(models.QuerySet):
    def create(self, **kwargs):
        raise ValidationError(
            "Create variants with VariantModel.objects.create_complete()."
        )

    @transaction.atomic
    def create_complete(
        self, *, product, variant_attributes=(), color=None, **kwargs
    ):
        attribute_values = list(variant_attributes or ())
        if color is not None and not isinstance(color, ColorModel):
            try:
                color = ColorModel.objects.get(pk=color)
            except ColorModel.DoesNotExist:
                raise ValidationError({"color": "The selected color does not exist."})
        product = ProductModel.objects.select_for_update().get(pk=product.pk)
        variant = self.model(product=product, **kwargs)
        variant.full_clean()
        models.Model.save(variant, force_insert=True)
        for attribute_value in attribute_values:
            VariantAttributeModel.objects.create(
                variant=variant, attribute_value=attribute_value
            )
        if color is not None:
            ColorVariantModel.objects.create(variant=variant, color=color)
        if not _variant_configuration_batch.get():
            _ensure_unique_variant_combination(product.pk, variant.pk)
        return variant

    def update(self, **kwargs):
        raise ValidationError("Update variants through VariantModel.save().")

    def bulk_create(self, objs, **kwargs):
        raise ValidationError("Create variants through VariantModel.save().")

    def bulk_update(self, objs, fields, batch_size=None):
        raise ValidationError("Update variants through VariantModel.save().")

    def delete(self):
        with transaction.atomic():
            product_ids = sorted(
                set(self.values_list("product_id", flat=True))
            )
            list(
                ProductModel.objects.select_for_update()
                .filter(pk__in=product_ids)
                .order_by("pk")
                .values_list("pk", flat=True)
            )
            for product_id in product_ids:
                total = VariantModel.objects.filter(product_id=product_id).count()
                deleting = self.filter(product_id=product_id).count()
                if total <= deleting:
                    raise ValidationError("A product must retain at least one variant.")
            return super().delete()


class AttributeAssignmentQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValidationError(
            "Update attribute assignments through their model save() method."
        )

    def bulk_create(self, objs, **kwargs):
        raise ValidationError(
            "Bulk creation of attribute assignments is unsafe; create them individually."
        )

    def bulk_update(self, objs, fields, batch_size=None):
        raise ValidationError("Bulk updates of attribute assignments are not supported.")

    def delete(self):
        with transaction.atomic():
            variant_ids = sorted(set(self.values_list("variant_id", flat=True)))
            product_ids = sorted(
                set(
                    VariantModel.objects.filter(pk__in=variant_ids)
                    .values_list("product_id", flat=True)
                )
            )
            list(
                ProductModel.objects.select_for_update()
                .filter(pk__in=product_ids)
                .order_by("pk")
                .values_list("pk", flat=True)
            )
            return super().delete()


class ColorVariantQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValidationError("Update variant colors through ColorVariantModel.save().")

    def bulk_create(self, objs, **kwargs):
        raise ValidationError(
            "Bulk creation of variant colors is unsafe; create them individually."
        )

    def bulk_update(self, objs, fields, batch_size=None):
        raise ValidationError("Update variant colors through ColorVariantModel.save().")

    def delete(self):
        with transaction.atomic():
            variant_ids = sorted(set(self.values_list("variant_id", flat=True)))
            product_ids = sorted(
                set(
                    VariantModel.objects.filter(pk__in=variant_ids)
                    .values_list("product_id", flat=True)
                )
            )
            list(
                ProductModel.objects.select_for_update()
                .filter(pk__in=product_ids)
                .order_by("pk")
                .values_list("pk", flat=True)
            )
            return super().delete()


class ProductImageQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValidationError("Update product images through ProductImageModel.save().")

    def bulk_create(self, objs, **kwargs):
        raise ValidationError("Create product images through ProductImageModel.save().")

    def bulk_update(self, objs, fields, batch_size=None):
        raise ValidationError("Update product images through ProductImageModel.save().")


class ColorQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValidationError("Update colors through ColorModel.save().")

    def bulk_create(self, objs, **kwargs):
        objs = list(objs)
        for obj in objs:
            obj.full_clean()
        return super().bulk_create(objs, **kwargs)

    def bulk_update(self, objs, fields, batch_size=None):
        raise ValidationError("Update colors through ColorModel.save().")

    def delete(self):
        with transaction.atomic():
            total = 0
            details = {}
            for color in list(self.order_by("pk")):
                deleted, model_counts = color.delete()
                total += deleted
                for label, count in model_counts.items():
                    details[label] = details.get(label, 0) + count
            return total, details

class CategoryModel(models.Model):
    name = models.CharField(max_length=100, unique=True)
    slug = models.SlugField(max_length=150, unique=True, blank=True)
    objects = CategoryQuerySet.as_manager()

    class Meta:
        indexes = [models.Index(fields=["name"])]

    def save(self, *args, **kwargs):
        self.name = (self.name or "").strip()
        if not self.slug:
            self.slug = _unique_slug(self, self.name, "category")
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name


def product_image_path(instance, filename):
    return f"products/{instance.product_id}/{filename}"

class ColorModel(models.Model):
    value = models.CharField(max_length=100, unique=True)
    label = models.CharField(max_length=100, unique=True)
    hex = models.CharField(max_length=100, unique=True)
    objects = ColorQuerySet.as_manager()

    def clean(self):
        super().clean()
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", self.hex or ""):
            raise ValidationError({"hex": "Enter a valid six-digit hex color."})

    def save(self, *args, **kwargs):
        self.value = (self.value or "").strip()
        self.label = (self.label or "").strip()
        self.hex = (self.hex or "").strip()
        self.full_clean()
        return super().save(*args, **kwargs)

    @transaction.atomic
    def delete(self, *args, **kwargs):
        product_ids = sorted(
            set(
                VariantModel.objects.filter(colors__color_id=self.pk)
                .values_list("product_id", flat=True)
            )
        )
        list(
            ProductModel.objects.select_for_update()
            .filter(pk__in=product_ids)
            .order_by("pk")
            .values_list("pk", flat=True)
        )
        if ColorVariantModel.objects.filter(color_id=self.pk).exists():
            raise ValidationError({"color": "Cannot delete a color used by a variant."})
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f"{self.value} ({self.label})"


class ColorVariantModel(models.Model):
    color = models.ForeignKey(ColorModel, on_delete=models.CASCADE, related_name="variants")
    variant = models.ForeignKey("VariantModel", on_delete=models.CASCADE, related_name="colors")
    objects = ColorVariantQuerySet.as_manager()

    class Meta:
        base_manager_name = "objects"
        constraints = [
            models.UniqueConstraint(
                fields=["variant"],
                name="unique_color_per_variant",
            ),
        ]

    def clean(self):
        super().clean()
        if self.pk:
            old_variant_id = type(self).objects.filter(pk=self.pk).values_list(
                "variant_id", flat=True
            ).first()
            if old_variant_id and old_variant_id != self.variant_id:
                raise ValidationError(
                    {"variant": "A color assignment cannot be moved to another variant."}
                )

    @transaction.atomic
    def save(self, *args, **kwargs):
        variant = VariantModel.objects.select_related("product").get(pk=self.variant_id)
        ProductModel.objects.select_for_update().get(pk=variant.product_id)
        variant = VariantModel.objects.select_for_update().get(pk=self.variant_id)
        if self.pk:
            existing = type(self).objects.select_for_update().filter(pk=self.pk).first()
            if existing and existing.variant_id != self.variant_id:
                raise ValidationError(
                    {"variant": "A color assignment cannot be moved to another variant."}
                )
        self.variant = variant
        self.full_clean()
        other_color = type(self).objects.filter(variant_id=self.variant_id)
        if self.pk:
            other_color = other_color.exclude(pk=self.pk)
        if other_color.exists():
            raise ValidationError({"color": "A variant may have only one color."})
        result = super().save(*args, **kwargs)
        if not _variant_configuration_batch.get():
            _ensure_unique_variant_combination(variant.product_id, variant.pk)
        return result

    @transaction.atomic
    def delete(self, *args, **kwargs):
        variant = VariantModel.objects.select_related("product").get(pk=self.variant_id)
        ProductModel.objects.select_for_update().get(pk=variant.product_id)
        return super().delete(*args, **kwargs)

class AttributeModel(models.Model):
    key = models.CharField(max_length=100, unique=True)
    label = models.CharField(max_length=100, blank=True, default="")
    objects = AttributeQuerySet.as_manager()

    class Meta:
        base_manager_name = "objects"

    def clean(self):
        super().clean()
        if not self.key or not self.key.strip():
            raise ValidationError({"key": "Attribute key cannot be blank."})

    @transaction.atomic
    def save(self, *args, **kwargs):
        self.key = (self.key or "").strip()
        if self.pk:
            type(self).objects.select_for_update().filter(pk=self.pk).first()
        self.full_clean()
        return super().save(*args, **kwargs)

    @transaction.atomic
    def delete(self, *args, **kwargs):
        if self.pk:
            type(self).objects.select_for_update().filter(pk=self.pk).first()
        return super().delete(*args, **kwargs)

    def __str__(self):
        return self.key


class AttributeValueModel(models.Model):
    attribute = models.ForeignKey(
        AttributeModel,
        on_delete=models.CASCADE,
        related_name="values",
    )
    value = models.CharField(max_length=100)
    label = models.CharField(max_length=100, blank=True, default="")
    objects = AttributeValueQuerySet.as_manager()

    class Meta:
        base_manager_name = "objects"
        constraints = [
            models.UniqueConstraint(
                fields=["attribute", "value"],
                name="unique_value_per_attribute",
            ),
        ]
        indexes = [models.Index(fields=["attribute", "value"])]

    def clean(self):
        super().clean()
        if not self.value or not self.value.strip():
            raise ValidationError({"value": "Attribute value cannot be blank."})

    @transaction.atomic
    def save(self, *args, **kwargs):
        current = None
        if self.pk:
            current = type(self).objects.select_for_update().filter(pk=self.pk).first()
        attribute_ids = {self.attribute_id} if self.attribute_id else set()
        if current:
            attribute_ids.add(current.attribute_id)
        locked = {
            item.pk: item
            for item in AttributeModel.objects.select_for_update()
            .filter(pk__in=attribute_ids)
            .order_by("pk")
        }
        if self.attribute_id in locked:
            self.attribute = locked[self.attribute_id]
        self.value = (self.value or "").strip()
        if current and current.attribute_id != self.attribute_id:
            if VariantAttributeModel.objects.filter(attribute_value_id=self.pk).exists():
                raise ValidationError(
                    {"attribute": "Cannot move an assigned attribute value."}
                )
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.attribute.key}: {self.value}"


class ProductModel(models.Model):
    title = models.CharField(max_length=100, unique=True)
    slug = models.SlugField(max_length=150, unique=True, blank=True)
    description = models.TextField()
    category = models.ForeignKey(
        CategoryModel,
        on_delete=models.PROTECT,
        related_name="products",
    )
    is_available = models.BooleanField(default=True)
    objects = ProductQuerySet.as_manager()

    class Meta:
        base_manager_name = "objects"
        indexes = [models.Index(fields=["category", "-id"])]

    @property
    def name(self):
        return self.title

    @property
    def stock(self):
        if not self.pk:
            return 0
        return self.variants.aggregate(total=models.Sum("stock"))["total"] or 0

    def save(self, *args, **kwargs):
        self.title = (self.title or "").strip()
        if not self.slug:
            self.slug = _unique_slug(self, self.title, "product")
        if self._state.adding:
            raise ValidationError(
                "Create products with ProductModel.objects.create_with_first_variant()."
            )
        try:
            type(self).objects.select_for_update().get(pk=self.pk)
        except type(self).DoesNotExist:
            raise ValidationError({"id": "This product no longer exists."})
        if not self.variants.exists():
            raise ValidationError("A product must have at least one variant.")
        self.full_clean()
        return super().save(*args, **kwargs)

    @transaction.atomic
    def delete(self, *args, **kwargs):
        if self.pk:
            type(self).objects.select_for_update().filter(pk=self.pk).first()
        return super().delete(*args, **kwargs)

    def __str__(self):
        return self.title


class ProductImageModel(models.Model):
    image = models.ImageField(upload_to=product_image_path)
    alt = models.CharField(max_length=200, blank=True, default="")
    product = models.ForeignKey(
        ProductModel,
        on_delete=models.CASCADE,
        related_name="images",
    )
    objects = ProductImageQuerySet.as_manager()

    class Meta:
        base_manager_name = "objects"
        indexes = [models.Index(fields=["product"])]

    def clean(self):
        super().clean()
        if self.pk:
            old_product_id = type(self).objects.filter(pk=self.pk).values_list(
                "product_id", flat=True
            ).first()
            if old_product_id and old_product_id != self.product_id:
                raise ValidationError(
                    {"product": "An image cannot be moved to another product."}
                )
        if not self.image:
            raise ValidationError({"image": "An image file is required."})
        if self.image.size <= 0:
            raise ValidationError({"image": "The image file cannot be empty."})
        max_size = getattr(settings, "MAX_IMAGE_SIZE", 5 * 1024 * 1024)
        if self.image.size > max_size:
            raise ValidationError(
                {"image": f"Image size must not exceed {max_size} bytes."}
            )
        file_obj = self.image.file
        try:
            current_position = file_obj.tell()
        except (AttributeError, OSError):
            current_position = None
        try:
            file_obj.seek(0)
            with Image.open(file_obj) as image:
                image.verify()
        except (
            UnidentifiedImageError,
            Image.DecompressionBombError,
            OSError,
            SyntaxError,
            ValueError,
        ) as exc:
            raise ValidationError({"image": "Upload a valid image file."}) from exc
        finally:
            if current_position is not None:
                file_obj.seek(current_position)

    @transaction.atomic
    def save(self, *args, **kwargs):
        old_image_name = None
        product_ids = {self.product_id}
        if self.pk:
            current = type(self).objects.filter(pk=self.pk).first()
            if current:
                product_ids.add(current.product_id)
                if current.image.name != self.image.name:
                    old_image_name = current.image.name
        locked_products = {
            product.pk: product
            for product in ProductModel.objects.select_for_update()
            .filter(pk__in=product_ids)
            .order_by("pk")
        }
        product = locked_products.get(self.product_id)
        if product is None:
            raise ValidationError({"product": "This product no longer exists."})
        if self.pk:
            current = type(self).objects.select_for_update().filter(pk=self.pk).first()
            if current and current.product_id != self.product_id:
                raise ValidationError(
                    {"product": "An image cannot be moved to another product."}
                )
        self.product = product
        self.full_clean()
        if not self.pk:
            maximum = getattr(settings, "MAX_IMAGE_PER_PRODUCT", 8)
            if ProductImageModel.objects.filter(product_id=product.pk).count() >= maximum:
                raise ValidationError(
                    {"images": f"Maximum {maximum} images are allowed."}
                )
        try:
            result = super().save(*args, **kwargs)
        except Exception:
            if (
                self.image
                and self.image.name
                and getattr(self.image, "_committed", False)
                and (self._state.adding or self.image.name != old_image_name)
            ):
                self.image.storage.delete(self.image.name)
            raise
        if old_image_name:
            storage = self.image.storage
            transaction.on_commit(lambda: storage.delete(old_image_name))
        return result

    def __str__(self):
        return self.product.title


class VariantModel(models.Model):
    product = models.ForeignKey(
        ProductModel,
        on_delete=models.CASCADE,
        related_name="variants",
    )
    base_price = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    discounted_price = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    stock = models.PositiveIntegerField(
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(MAX_STOCK)],
    )
    objects = VariantQuerySet.as_manager()

    class Meta:
        base_manager_name = "objects"
        constraints = [
            models.CheckConstraint(
                condition=Q(base_price__gt=0),
                name="variant_base_price_positive",
            ),
            models.CheckConstraint(
                condition=Q(discounted_price__isnull=True)
                | Q(discounted_price__gt=0, discounted_price__lt=F("base_price")),
                name="variant_discounted_price_valid",
            ),
        ]
        indexes = [models.Index(fields=["product", "stock"])]

    def clean_fields(self, exclude=None):
        for field in ("base_price", "discounted_price"):
            value = getattr(self, field)
            if value is None:
                continue
            try:
                finite = Decimal(value).is_finite()
            except (InvalidOperation, TypeError, ValueError):
                finite = False
            if not finite:
                raise ValidationError(
                    {field: "Price must be a finite decimal value."}
                )
        return super().clean_fields(exclude=exclude)

    def clean(self):
        super().clean()
        if self.discounted_price is not None and (
            self.discounted_price <= 0 or self.discounted_price >= self.base_price
        ):
            raise ValidationError(
                {"discounted_price": "Discounted price must be positive and lower than base price."}
            )
        if self.pk:
            previous_product_id = type(self).objects.filter(pk=self.pk).values_list(
                "product_id", flat=True
            ).first()
            if previous_product_id and previous_product_id != self.product_id:
                raise ValidationError({"product": "A variant cannot be moved to another product."})

    @transaction.atomic
    def save(self, *args, **kwargs):
        if self._state.adding:
            raise ValidationError(
                "Create variants with VariantModel.objects.create_complete()."
            )
        if self.product_id:
            product = ProductModel.objects.select_for_update().get(pk=self.product_id)
            self.product = product
        if self.pk:
            current = type(self).objects.select_for_update().filter(pk=self.pk).first()
            if current and current.product_id != self.product_id:
                raise ValidationError(
                    {"product": "A variant cannot be moved to another product."}
                )
        self.full_clean()
        return super().save(*args, **kwargs)

    @transaction.atomic
    def delete(self, *args, **kwargs):
        if self.pk:
            product = ProductModel.objects.select_for_update().get(pk=self.product_id)
            if product.variants.count() <= 1:
                raise ValidationError("A product must retain at least one variant.")
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f"{self.product.title} variant {self.pk}"


class VariantAttributeModel(models.Model):
    variant = models.ForeignKey(
        VariantModel,
        on_delete=models.CASCADE,
        related_name="attributes",
    )
    attribute_value = models.ForeignKey(
        AttributeValueModel,
        on_delete=models.PROTECT,
        related_name="variant_assignments",
    )
    objects = AttributeAssignmentQuerySet.as_manager()

    class Meta:
        base_manager_name = "objects"
        constraints = [
            models.UniqueConstraint(
                fields=["variant", "attribute_value"],
                name="unique_variant_attribute_value",
            ),
        ]
        indexes = [models.Index(fields=["variant", "attribute_value"])]

    def clean(self):
        super().clean()
        if self.attribute_value_id:
            if self.pk:
                old_variant_id = type(self).objects.filter(pk=self.pk).values_list(
                    "variant_id", flat=True
                ).first()
                if old_variant_id and old_variant_id != self.variant_id:
                    raise ValidationError(
                        {"variant": "An attribute assignment cannot be moved to another variant."}
                    )
            attr = self.attribute_value.attribute
            duplicate_key = VariantAttributeModel.objects.filter(
                variant_id=self.variant_id,
                attribute_value__attribute_id=attr.pk,
            ).exclude(pk=self.pk).exists()
            if duplicate_key:
                raise ValidationError(
                    {"attribute_value": "A variant may use an attribute key only once."}
                )

    @transaction.atomic
    def save(self, *args, **kwargs):
        variant = VariantModel.objects.select_related("product").get(pk=self.variant_id)
        ProductModel.objects.select_for_update().get(pk=variant.product_id)
        variant = VariantModel.objects.select_for_update().get(pk=self.variant_id)
        if self.pk:
            existing = type(self).objects.select_for_update().filter(pk=self.pk).first()
            if existing and existing.variant_id != self.variant_id:
                raise ValidationError(
                    {"variant": "An attribute assignment cannot be moved to another variant."}
                )
        attribute_value = AttributeValueModel.objects.select_for_update().get(
            pk=self.attribute_value_id
        )
        attribute = AttributeModel.objects.select_for_update().get(
            pk=attribute_value.attribute_id
        )
        attribute_value.attribute = attribute
        self.variant = variant
        self.attribute_value = attribute_value
        self.full_clean()
        result = super().save(*args, **kwargs)
        if (
            not _variant_configuration_batch.get()
            and ColorVariantModel.objects.filter(variant_id=variant.pk).exists()
        ):
            _ensure_unique_variant_combination(variant.product_id, variant.pk)
        return result

    @transaction.atomic
    def delete(self, *args, **kwargs):
        variant = VariantModel.objects.select_related("product").get(pk=self.variant_id)
        ProductModel.objects.select_for_update().get(pk=variant.product_id)
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f"{self.variant}: {self.attribute_value}"
