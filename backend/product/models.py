from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models, transaction
from django.db.models import F, Q
from django.utils.text import slugify


class ProductQuerySet(models.QuerySet):
    @transaction.atomic
    def create_with_first_variant(self, variant_data, **kwargs):
        if not variant_data:
            raise ValidationError("A product must have at least one variant.")
        product = self.model(**kwargs)
        if not product.slug:
            product.slug = slugify(product.title)
        product.full_clean()
        models.Model.save(product, force_insert=True)
        VariantModel.objects.create(product=product, **variant_data)
        return product

    def bulk_create(self, objs, **kwargs):
        raise ValidationError(
            "Create products through a transaction that also creates a variant."
        )


class AttributeValueQuerySet(models.QuerySet):
    def update(self, **kwargs):
        if {"attribute", "attribute_id"}.intersection(kwargs):
            raise ValidationError(
                "Move attribute values through AttributeValueModel.save()."
            )
        return super().update(**kwargs)

    def bulk_create(self, objs, **kwargs):
        objs = list(objs)
        for obj in objs:
            obj.full_clean()
        return super().bulk_create(objs, **kwargs)

    def bulk_update(self, objs, fields, batch_size=None):
        if {"attribute", "attribute_id"}.intersection(fields):
            raise ValidationError(
                "Move attribute values through AttributeValueModel.save()."
            )
        return super().bulk_update(objs, fields, batch_size=batch_size)


class VariantQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValidationError("Update variants through VariantModel.save().")

    def bulk_create(self, objs, **kwargs):
        raise ValidationError("Create variants through VariantModel.save().")

    def bulk_update(self, objs, fields, batch_size=None):
        raise ValidationError("Update variants through VariantModel.save().")

    def delete(self):
        with transaction.atomic():
            product_ids = list(self.values_list("product_id", flat=True).distinct())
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
        relations = {
            "attribute_value", "attribute_value_id", "product", "product_id",
            "variant", "variant_id",
        }
        if relations.intersection(kwargs):
            raise ValidationError(
                "Update attribute assignments through their model save() method."
            )
        return super().update(**kwargs)

    def bulk_create(self, objs, **kwargs):
        objs = list(objs)
        for obj in objs:
            obj.full_clean()
        return super().bulk_create(objs, **kwargs)

    def bulk_update(self, objs, fields, batch_size=None):
        relations = {
            "attribute_value", "attribute_value_id", "product", "product_id",
            "variant", "variant_id",
        }
        if relations.intersection(fields):
            raise ValidationError(
                "Update attribute assignments through their model save() method."
            )
        return super().bulk_update(objs, fields, batch_size=batch_size)


class CategoryModel(models.Model):
    name = models.CharField(max_length=100, unique=True)
    slug = models.SlugField(max_length=150, unique=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=["name"])]

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = slugify(self.name)
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name


def product_image_path(instance, filename):
    return f"products/{instance.product_id}/{filename}"

class ColorModel(models.Model):
    value = models.CharField(max_length=100, unique=True)
    label = models.CharField(max_length=100, unique=True)
    hex = models.CharField(max_length=100, unique=True)

    def __str__(self):
        return f"{self.value} ({self.label})"


class ColorVariantModel(models.Model):
    color = models.ForeignKey(ColorModel, on_delete=models.CASCADE, related_name="variants")
    variant = models.ForeignKey("VariantModel", on_delete=models.CASCADE, related_name="colors")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["color", "variant"], name="unique color & variant")]

class AttributeModel(models.Model):
    key = models.CharField(max_length=100, unique=True)
    label = models.CharField(max_length=100, blank=True, default="")
    objects = models.Manager()

    class Meta:
        base_manager_name = "objects"

    def clean(self):
        super().clean()
        if not self.key or not self.key.strip():
            raise ValidationError({"key": "Attribute key cannot be blank."})

    @transaction.atomic
    def save(self, *args, **kwargs):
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
        if self.pk and self.attribute_id:
            old_attribute_id = type(self).objects.filter(pk=self.pk).values_list(
                "attribute_id", flat=True
            ).first()
            if old_attribute_id and old_attribute_id != self.attribute_id:
                used_variant = VariantAttributeModel.objects.filter(
                    attribute_value_id=self.pk
                ).exists()
                if used_variant:
                    raise ValidationError(
                        {"attribute": "Cannot move an assigned attribute value."}
                    )

    @transaction.atomic
    def save(self, *args, **kwargs):
        attribute_ids = {self.attribute_id} if self.attribute_id else set()
        if self.pk:
            previous_id = type(self).objects.filter(pk=self.pk).values_list(
                "attribute_id", flat=True
            ).first()
            if previous_id:
                attribute_ids.add(previous_id)
        locked = {
            item.pk: item
            for item in AttributeModel.objects.select_for_update()
            .filter(pk__in=attribute_ids)
            .order_by("pk")
        }
        if self.attribute_id in locked:
            self.attribute = locked[self.attribute_id]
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
    is_available = models.BooleanField(default=False)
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
        if "variants" in getattr(self, "_prefetched_objects_cache", {}):
            return sum(variant.stock for variant in self._prefetched_objects_cache["variants"])
        return self.variants.aggregate(total=models.Sum("stock"))["total"] or 0

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = slugify(self.title)
        if self._state.adding:
            raise ValidationError(
                "Create products with ProductModel.objects.create_with_first_variant()."
            )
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

    class Meta:
        indexes = [models.Index(fields=["product"])]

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
        default=0, validators=[MinValueValidator(0)]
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
        if self.product_id:
            ProductModel.objects.select_for_update().filter(pk=self.product_id).first()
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
        attr = AttributeModel.objects.select_for_update().get(
            pk=self.attribute_value.attribute_id
        )
        self.attribute_value.attribute = attr
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.variant}: {self.attribute_value}"
