from decimal import Decimal
from io import BytesIO
from types import SimpleNamespace

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from PIL import Image

from product.models import (
    AttributeModel,
    AttributeValueModel,
    CategoryModel,
    ColorModel,
    ProductModel,
    VariantModel,
)
from product.serializer import (
    ProductCreateSerializer,
    ProductDetailSerializer,
    ProductListSerializer,
    ProductSerializer,
)


class ProductSerializerTests(TestCase):
    def setUp(self):
        self.category = CategoryModel.objects.create(name="Computers")
        self.material = AttributeModel.objects.create(
            key="material", label="Material"
        )
        AttributeValueModel.objects.create(
            attribute=self.material, value="metal", label="Aluminum"
        )
        self.color = AttributeModel.objects.create(
            key="color", label="Color"
        )
        AttributeValueModel.objects.create(
            attribute=self.color, value="black", label="Black"
        )
        self.black_color = ColorModel.objects.create(
            value="black", label="Black", hex="#000000"
        )
        self.admin_context = {
            "request": SimpleNamespace(
                user=SimpleNamespace(
                    is_authenticated=True, is_superuser=True, is_staff=True
                )
            )
        }

    def payload(self, **updates):
        data = {
            "title": "Laptop",
            "description": "Description",
            "category": self.category.pk,
            "is_available": True,
            "variants": [{
                "base_price": "500.00",
                "discounted_price": "450.00",
                "stock": 3,
                "attributes": {"material": "metal", "color": "black"},
                "color": self.black_color.pk,
            }],
        }
        data.update(updates)
        return data

    def test_create_product_with_variant_sales_and_attributes(self):
        serializer = ProductSerializer(
            data=self.payload(), context=self.admin_context
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
        product = serializer.save()
        variant = product.variants.get()
        self.assertEqual(variant.base_price, Decimal("500.00"))
        self.assertEqual(variant.discounted_price, Decimal("450.00"))
        self.assertEqual(variant.attributes.count(), 2)
        field_names = {field.name for field in ProductModel._meta.get_fields()}
        self.assertNotIn("product_attribute_values", field_names)

    def test_create_product_variants_with_optional_color_and_attributes(self):
        cases = (
            ({}, 0, 0),
            ({"color": self.black_color.pk}, 0, 1),
            ({"attributes": {"material": "metal"}}, 1, 0),
            (
                {
                    "attributes": {"material": "metal"},
                    "color": self.black_color.pk,
                },
                1,
                1,
            ),
        )
        for index, (configuration, attribute_count, color_count) in enumerate(cases):
            with self.subTest(configuration=configuration):
                variant_data = {
                    "base_price": "500.00",
                    "stock": 3,
                    **configuration,
                }
                serializer = ProductSerializer(
                    data=self.payload(
                        title=f"Optional configuration {index}",
                        variants=[variant_data],
                    ),
                    context=self.admin_context,
                )
                self.assertTrue(serializer.is_valid(), serializer.errors)
                product = serializer.save()
                variant = product.variants.get()
                self.assertEqual(variant.attributes.count(), attribute_count)
                self.assertEqual(variant.colors.count(), color_count)

        empty_configuration = ProductSerializer(
            data=self.payload(
                title="Empty configuration",
                variants=[{
                    "base_price": "500.00",
                    "stock": 3,
                    "attributes": {},
                    "color": None,
                }],
            ),
            context=self.admin_context,
        )
        self.assertTrue(empty_configuration.is_valid(), empty_configuration.errors)
        product = empty_configuration.save()
        variant_data = ProductDetailSerializer(product).data["variants"][0]
        self.assertEqual(variant_data["attributes"], {})
        self.assertIsNone(variant_data["color"])

    def test_product_requires_one_or_more_variants(self):
        missing = self.payload()
        missing.pop("variants")
        serializer = ProductSerializer(data=missing, context=self.admin_context)
        self.assertFalse(serializer.is_valid())
        self.assertIn("variants", serializer.errors)

        serializer = ProductSerializer(
            data=self.payload(variants=[]), context=self.admin_context
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("variants", serializer.errors)

    def test_product_sales_fields_are_not_accepted(self):
        for field in ("price", "base_price", "discounted_price", "stock"):
            serializer = ProductSerializer(
                data=self.payload(**{field: 10}), context=self.admin_context
            )
            self.assertFalse(serializer.is_valid())
            self.assertIn(field, serializer.errors)

    def test_remove_image_ids_are_not_part_of_product_create_serializer(self):
        serializer = ProductCreateSerializer(
            data=self.payload(remove_image_ids=[1]),
            context=self.admin_context,
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("remove_image_ids", serializer.errors)
        self.assertNotIn("remove_image_ids", serializer.fields)

    def test_variant_id_is_not_part_of_create_schema_but_is_available_for_updates(self):
        create_variant_fields = ProductCreateSerializer().fields[
            "variants"
        ].child.fields
        update_variant_fields = ProductSerializer().fields["variants"].child.fields

        self.assertNotIn("id", create_variant_fields)
        self.assertIn("id", update_variant_fields)

        serializer = ProductCreateSerializer(
            data=self.payload(
                variants=[{
                    "id": 123,
                    "base_price": 500,
                    "stock": 1,
                    "attributes": {"color": "black"},
                }]
            ),
            context=self.admin_context,
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("variants", serializer.errors)

    def test_variant_price_discount_and_stock_validation(self):
        invalid_cases = (
            {"base_price": "0", "stock": 1},
            {"base_price": "100", "discounted_price": "100", "stock": 1},
            {"base_price": "100", "discounted_price": "0", "stock": 1},
            {"base_price": "100", "stock": -1},
        )
        for variant in invalid_cases:
            with self.subTest(variant=variant):
                serializer = ProductSerializer(
                    data=self.payload(variants=[variant]), context=self.admin_context
                )
                self.assertFalse(serializer.is_valid())
                self.assertIn("variants", serializer.errors)

    def test_invalid_variant_creation_does_not_persist_a_product(self):
        serializer = ProductSerializer(
            data=self.payload(
                title="Invalid Variant Product",
                variants=[{"base_price": 0, "stock": 1}],
            ),
            context=self.admin_context,
        )
        self.assertFalse(serializer.is_valid())
        self.assertFalse(
            ProductModel.objects.filter(title="Invalid Variant Product").exists()
        )

    def test_invalid_or_mixed_attribute_keys_and_values_are_rejected(self):
        product_attributes = ProductSerializer(
            data=self.payload(attributes={"material": "metal"}),
            context=self.admin_context,
        )
        self.assertFalse(product_attributes.is_valid())
        self.assertIn("attributes", product_attributes.errors)

        unknown_key = ProductSerializer(
            data=self.payload(
                variants=[{
                    "base_price": 500,
                    "stock": 1,
                    "attributes": {"unknown": "value"},
                }]
            ),
            context=self.admin_context,
        )
        self.assertFalse(unknown_key.is_valid())
        self.assertIn("variants", unknown_key.errors)

        unknown_value = ProductSerializer(
            data=self.payload(
                variants=[{
                    "base_price": 500,
                    "stock": 1,
                    "attributes": {"color": "invalid"},
                }]
            ),
            context={
                "request": SimpleNamespace(
                    user=SimpleNamespace(
                        is_authenticated=True,
                        is_superuser=False,
                        is_staff=False,
                    )
                )
            },
        )
        self.assertFalse(unknown_value.is_valid())
        self.assertIn("variants", unknown_value.errors)

    def test_duplicate_variant_combinations_fail_before_writing(self):
        variant = {
            "base_price": 500,
            "stock": 1,
            "attributes": {"color": "black"},
            "color": self.black_color.pk,
        }
        serializer = ProductSerializer(
            data=self.payload(variants=[variant, variant]),
            context=self.admin_context,
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("variants", serializer.errors)
        self.assertFalse(ProductModel.objects.filter(title="Laptop").exists())

    def test_duplicate_attribute_keys_within_variant_are_rejected(self):
        serializer = ProductSerializer(
            data=self.payload(
                variants=[{
                    "base_price": 500,
                    "stock": 1,
                    "attributes": [{"key": "color", "value": "black"}],
                }]
            ),
            context=self.admin_context,
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("variants", serializer.errors)

    def test_image_count_and_size_limits_are_validated(self):
        def image(name):
            output = BytesIO()
            Image.new("RGB", (4, 4), "red").save(output, format="PNG")
            return SimpleUploadedFile(name, output.getvalue(), content_type="image/png")

        with override_settings(MAX_IMAGE_PER_PRODUCT=1, MAX_IMAGE_SIZE=10000):
            serializer = ProductSerializer(
                data=self.payload(images=[image("one.png"), image("two.png")]),
                context=self.admin_context,
            )
            self.assertFalse(serializer.is_valid())
            self.assertIn("images", serializer.errors)

        with override_settings(MAX_IMAGE_PER_PRODUCT=2, MAX_IMAGE_SIZE=10):
            serializer = ProductSerializer(
                data=self.payload(images=[image("large.png")]),
                context=self.admin_context,
            )
            self.assertFalse(serializer.is_valid())
            self.assertIn("images", serializer.errors)

    def test_website_admin_can_add_value_only_to_existing_key(self):
        request = SimpleNamespace(
            user=SimpleNamespace(
                is_authenticated=True, is_superuser=False, is_staff=True
            )
        )
        serializer = ProductSerializer(
            data=self.payload(
                variants=[{
                    "base_price": 500,
                    "stock": 1,
                    "attributes": {"color": "blue"},
                    "color": self.black_color.pk,
                }]
            ),
            context={"request": request},
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
        product = serializer.save()
        self.assertTrue(
            AttributeValueModel.objects.filter(attribute=self.color, value="blue").exists()
        )
        self.assertEqual(product.variants.count(), 1)

    def test_patch_without_variants_preserves_existing_variants(self):
        create = ProductSerializer(
            data=self.payload(), context=self.admin_context
        )
        self.assertTrue(create.is_valid(), create.errors)
        product = create.save()
        old_variant_id = product.variants.get().pk

        update = ProductSerializer(
            product,
            data={"description": "Updated"},
            partial=True,
            context=self.admin_context,
        )
        self.assertTrue(update.is_valid(), update.errors)
        product = update.save()
        self.assertEqual(product.description, "Updated")
        self.assertEqual(list(product.variants.values_list("pk", flat=True)), [old_variant_id])

    def test_patch_omitted_variant_configuration_is_preserved_and_explicit_empty_clears(self):
        create = ProductSerializer(
            data=self.payload(), context=self.admin_context
        )
        self.assertTrue(create.is_valid(), create.errors)
        product = create.save()
        variant = product.variants.get()
        original_attribute_ids = list(
            variant.attributes.values_list("attribute_value_id", flat=True)
        )
        original_color_id = variant.colors.get().color_id

        update = ProductSerializer(
            product,
            data={
                "variants": [{
                    "id": variant.pk,
                    "base_price": "500.00",
                    "discounted_price": "450.00",
                    "stock": 3,
                }]
            },
            partial=True,
            context=self.admin_context,
        )
        self.assertTrue(update.is_valid(), update.errors)
        product = update.save()
        variant.refresh_from_db()
        self.assertEqual(
            list(variant.attributes.values_list("attribute_value_id", flat=True)),
            original_attribute_ids,
        )
        self.assertEqual(variant.colors.get().color_id, original_color_id)

        clear = ProductSerializer(
            product,
            data={
                "variants": [{
                    "id": variant.pk,
                    "base_price": "500.00",
                    "discounted_price": "450.00",
                    "stock": 3,
                    "attributes": {},
                    "color": None,
                }]
            },
            partial=True,
            context=self.admin_context,
        )
        self.assertTrue(clear.is_valid(), clear.errors)
        product = clear.save()
        variant = product.variants.get()
        self.assertFalse(variant.attributes.exists())
        self.assertFalse(variant.colors.exists())
        response_variant = ProductDetailSerializer(product).data["variants"][0]
        self.assertEqual(response_variant["attributes"], {})
        self.assertIsNone(response_variant["color"])

    def test_list_and_detail_shapes_do_not_leak_old_or_internal_fields(self):
        create = ProductSerializer(
            data=self.payload(), context=self.admin_context
        )
        self.assertTrue(create.is_valid(), create.errors)
        product = create.save()
        product = ProductModel.objects.select_related("category").get(pk=product.pk)
        product.total_stock = 3
        product.has_available_variants = True
        product.list_base_price = 500
        product.list_discounted_price = 450
        listing = ProductListSerializer(product).data
        self.assertEqual(
            set(listing),
            {
                "id", "name", "category", "category_label", "description",
                "stock", "base_price", "discounted_price", "images",
                "attribute_list", "is_available",
            },
        )
        self.assertEqual(
            listing["attribute_list"],
            [
                {
                    "key": "color",
                    "label": "Color",
                    "values": [{"label": "Black", "value": "black"}],
                },
                {
                    "key": "material",
                    "label": "Material",
                    "values": [{"label": "Aluminum", "value": "metal"}],
                },
            ],
        )
        for field in ("min_price", "max_price", "variants", "attributes"):
            self.assertNotIn(field, listing)

        detail = ProductDetailSerializer(product).data
        self.assertIn("variants", detail)
        self.assertIn("attribute_list", detail)
        self.assertNotIn("attributes", detail)
        for field in ("min_price", "max_price", "base_price", "discounted_price", "price"):
            self.assertNotIn(field, detail)
