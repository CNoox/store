from django.contrib import admin
from django.core.exceptions import ValidationError
from django.db import models
from django.utils.text import slugify

from .models import (
    AttributeModel,
    AttributeValueModel,
    CategoryModel,
    ProductImageModel,
    ProductModel,
    VariantAttributeModel,
    VariantModel,
    ColorModel
)


class VariantInline(admin.TabularInline):
    model = VariantModel
    fields = ("base_price", "discounted_price", "stock")
    extra = 1
    min_num = 1
    validate_min = True


@admin.register(ProductModel)
class ProductAdmin(admin.ModelAdmin):
    inlines = [VariantInline]
    list_display = ("title", "category")
    search_fields = ("title", "description")
    list_filter = ("category",)

    def save_model(self, request, obj, form, change):
        if change:
            super().save_model(request, obj, form, change)
            return
        if not obj.slug:
            obj.slug = slugify(obj.title)
        obj.full_clean()
        models.Model.save(obj, force_insert=True)

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        if not form.instance.variants.exists():
            raise ValidationError("A product must have at least one variant.")


admin.site.register(CategoryModel)
admin.site.register(ProductImageModel)
admin.site.register(AttributeModel)
admin.site.register(AttributeValueModel)
admin.site.register(VariantAttributeModel)
admin.site.register(ColorModel)
