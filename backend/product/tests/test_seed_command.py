from django.core.management import call_command
from django.test import TestCase
from rest_framework.test import APIClient

from account.models import UserModel
from product.models import (
    AttributeModel,
    AttributeValueModel,
    CategoryModel,
    ProductModel,
    VariantAttributeModel,
    VariantModel,
)


class SeedProductsCommandTests(TestCase):
    def test_seed_is_variant_only_connected_and_idempotent(self):
        call_command(
            "seed_products", products=12, max_variants=3, seed=1729, verbosity=0
        )
        self.assertEqual(ProductModel.objects.count(), 12)
        self.assertGreaterEqual(CategoryModel.objects.count(), 8)
        self.assertTrue(
            all(
                1 <= product.variants.count() <= 3
                for product in ProductModel.objects.all()
            )
        )
        self.assertGreater(VariantModel.objects.count(), ProductModel.objects.count())
        self.assertGreater(AttributeModel.objects.count(), 0)
        self.assertGreater(AttributeValueModel.objects.count(), 0)
        self.assertGreater(VariantAttributeModel.objects.count(), 0)
        assignments = list(
            VariantAttributeModel.objects.select_related(
                "attribute_value__attribute"
            )
        )
        self.assertTrue(all(a.variant_id for a in assignments))
        self.assertNotIn(
            "is_variant",
            {field.name for field in AttributeModel._meta.get_fields()},
        )
        self.assertTrue(
            all(
                variant.discounted_price is None
                or variant.discounted_price < variant.base_price
                for variant in VariantModel.objects.all()
            )
        )
        self.assertTrue(
            {"price", "base_price", "discounted_price", "stock"}.isdisjoint(
                {field.name for field in ProductModel._meta.get_fields()}
            )
        )
        self.assertNotIn(
            "product_attribute_values",
            {field.name for field in ProductModel._meta.get_fields()},
        )
        first_counts = (
            ProductModel.objects.count(),
            VariantModel.objects.count(),
            VariantAttributeModel.objects.count(),
            AttributeModel.objects.count(),
            AttributeValueModel.objects.count(),
            CategoryModel.objects.count(),
        )
        call_command(
            "seed_products", products=12, max_variants=3, seed=1729, verbosity=0
        )
        second_counts = (
            ProductModel.objects.count(),
            VariantModel.objects.count(),
            VariantAttributeModel.objects.count(),
            AttributeModel.objects.count(),
            AttributeValueModel.objects.count(),
            CategoryModel.objects.count(),
        )
        self.assertEqual(first_counts, second_counts)

    def test_seeded_products_are_available_through_product_api(self):
        call_command(
            "seed_products", products=10, max_variants=5, seed=2718, verbosity=0
        )
        owner = UserModel.objects.create(
            email="seed-owner@example.com", is_superuser=True, is_staff=True
        )
        client = APIClient()
        client.force_authenticate(owner)
        listing = client.get("/api/product/", {"page_size": 100})
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(listing.data["count"], 10)
        self.assertIn("base_price", listing.data["results"][0])
        self.assertNotIn("min_price", listing.data["results"][0])

        product = ProductModel.objects.order_by("pk").first()
        detail = client.get(f"/api/product/{product.pk}/")
        self.assertEqual(detail.status_code, 200)
        self.assertGreaterEqual(len(detail.data["variants"]), 1)
        self.assertNotIn("base_price", detail.data)
        self.assertNotIn("min_price", detail.data)
