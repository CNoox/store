from decimal import Decimal

from django.contrib import admin
from django.core.exceptions import ValidationError
from django.test import TestCase

from product.admin import ProductAdmin
from product.models import (
    AttributeModel,
    AttributeValueModel,
    CategoryModel,
    ColorModel,
    MAX_STOCK,
    ProductModel,
    VariantAttributeModel,
    VariantModel,
)


class ProductVariantModelTests(TestCase):
    def setUp(self):
        self.category = CategoryModel.objects.create(name="Computers")
        self.material = AttributeModel.objects.create(key="material")
        self.material_value = AttributeValueModel.objects.create(
            attribute=self.material, value="metal"
        )
        self.color = AttributeModel.objects.create(key="color")
        self.black = AttributeValueModel.objects.create(
            attribute=self.color, value="black"
        )
        self.colors = [
            ColorModel.objects.create(
                value=f"test-color-{index}",
                label=f"Test Color {index}",
                hex=f"#{index:06x}",
            )
            for index in range(10)
        ]

    def create_product(self, title="Laptop", variants=None):
        variants = variants or [{"base_price": 100, "stock": 1}]
        prepared = []
        for data in variants:
            data = dict(data)
            attributes = data.pop("attributes", [self.material_value])
            if not attributes:
                attributes = [self.material_value]
            prepared.append((data, attributes))
        product = ProductModel.objects.create_with_first_variant(
            title=title,
            description="Description",
            category=self.category,
            variant_data=prepared[0][0],
            variant_attributes=prepared[0][1],
            color=self.colors[0],
        )
        for index, (data, attributes) in enumerate(prepared[1:], start=1):
            VariantModel.objects.create_complete(
                product=product,
                variant_attributes=attributes,
                color=self.colors[index],
                **data,
            )
        return product

    def test_product_stores_no_sales_fields(self):
        field_names = {field.name for field in ProductModel._meta.get_fields()}
        self.assertTrue({"price", "base_price", "discounted_price", "stock"}.isdisjoint(field_names))

    def test_product_requires_variant_creation_path(self):
        with self.assertRaises(ValidationError):
            ProductModel.objects.create(
                title="Unpriced", description="Description", category=self.category
            )

    def test_create_with_invalid_first_variant_rolls_back_product(self):
        with self.assertRaises(ValidationError):
            ProductModel.objects.create_with_first_variant(
                title="Invalid Variant",
                description="Description",
                category=self.category,
                variant_data={"base_price": 0, "stock": 1},
                variant_attributes=[self.material_value],
                color=self.colors[0],
            )
        self.assertFalse(ProductModel.objects.filter(title="Invalid Variant").exists())

    def test_variant_creation_managers_allow_missing_color_and_attributes(self):
        product = ProductModel.objects.create_with_first_variant(
            title="Unconfigured variants",
            description="Description",
            category=self.category,
            variant_data={"base_price": 100, "stock": 1},
        )
        second = VariantModel.objects.create_complete(
            product=product,
            base_price=200,
            stock=2,
        )

        for variant in product.variants.order_by("pk"):
            self.assertFalse(variant.attributes.exists())
            self.assertFalse(variant.colors.exists())

    def test_creates_single_and_multiple_variants_with_decimal_sales_data(self):
        one = self.create_product()
        self.assertEqual(one.variants.count(), 1)
        self.assertEqual(one.variants.get().base_price, Decimal("100.00"))

        many = self.create_product(
            "Multi",
            [
                {"base_price": 120, "discounted_price": 100, "stock": 3},
                {"base_price": 150, "discounted_price": None, "stock": 4},
            ],
        )
        self.assertEqual(many.variants.count(), 2)

    def test_variant_rejects_nonpositive_base_and_invalid_discount(self):
        product = self.create_product()
        for data in (
            {"base_price": 0, "stock": 1},
            {"base_price": 100, "discounted_price": 0, "stock": 1},
            {"base_price": 100, "discounted_price": 100, "stock": 1},
            {"base_price": 100, "discounted_price": 101, "stock": 1},
        ):
            with self.subTest(data=data), self.assertRaises(ValidationError):
                VariantModel(product=product, **data).full_clean()

    def test_negative_stock_is_rejected(self):
        product = self.create_product()
        with self.assertRaises(ValidationError):
            VariantModel(
                product=product, base_price=100, stock=-1
            ).full_clean()

    def test_stock_above_database_integer_range_is_rejected(self):
        product = self.create_product()
        with self.assertRaises(ValidationError):
            VariantModel(
                product=product, base_price=100, stock=MAX_STOCK + 1
            ).full_clean()

    def test_product_admin_cannot_bypass_complete_creation_path(self):
        product_admin = ProductAdmin(ProductModel, admin.site)
        self.assertFalse(product_admin.has_add_permission(None))

    def test_last_variant_cannot_be_deleted(self):
        product = self.create_product()
        variant = product.variants.get()
        with self.assertRaises(ValidationError):
            variant.delete()
        with self.assertRaises(ValidationError):
            VariantModel.objects.filter(pk=variant.pk).delete()
        self.assertEqual(product.variants.count(), 1)

    def test_deleting_product_cascades_to_variants(self):
        product = self.create_product(
            variants=[
                {"base_price": 100, "stock": 1},
                {"base_price": 200, "stock": 2},
            ]
        )
        variant_ids = list(product.variants.values_list("pk", flat=True))
        product.delete()
        self.assertFalse(ProductModel.objects.filter(pk=product.pk).exists())
        self.assertFalse(VariantModel.objects.filter(pk__in=variant_ids).exists())

    def test_stock_sum_and_variant_price_or_stock_changes_are_live(self):
        product = self.create_product(
            variants=[
                {"base_price": 100, "stock": 2},
                {"base_price": 200, "stock": 5},
            ]
        )
        self.assertEqual(product.stock, 7)
        first = product.variants.order_by("pk").first()
        first.stock = 0
        first.base_price = Decimal("90.50")
        first.save()
        product.refresh_from_db()
        self.assertEqual(product.stock, 5)
        self.assertTrue(product.is_available)
        self.assertEqual(first.base_price, Decimal("90.50"))

    def test_different_attributes_can_be_assigned_to_a_variant(self):
        product = self.create_product()
        variant = product.variants.get()
        VariantAttributeModel.objects.create(
            variant=variant, attribute_value=self.black
        )
        self.assertEqual(variant.attributes.count(), 2)

    def test_attribute_assignments_remain_attached_to_variants(self):
        product = self.create_product()
        assignment = VariantAttributeModel.objects.create(
            variant=product.variants.get(), attribute_value=self.black
        )
        self.assertEqual(assignment.variant.product, product)
