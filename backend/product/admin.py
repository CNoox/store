from django.contrib import admin
from django.core.exceptions import ValidationError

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

    def has_add_permission(self, request):
        return False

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
