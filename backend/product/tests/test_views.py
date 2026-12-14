from decimal import Decimal
from io import BytesIO
import tempfile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import TestCase, override_settings
from PIL import Image
from rest_framework.test import APIClient

from account.models import UserModel
from product.models import (
    AttributeModel,
    AttributeValueModel,
    CategoryModel,
    ColorModel,
    ProductImageModel,
    ProductModel,
    VariantAttributeModel,
    VariantModel,
)


class ProductEndpointTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        owner = UserModel.objects.create(
            email="owner@example.com", is_superuser=True, is_staff=True
        )
        self.client.force_authenticate(owner)
        self.media = tempfile.TemporaryDirectory()
        storages = {
            "default": {
                "BACKEND": "django.core.files.storage.FileSystemStorage",
                "OPTIONS": {"location": self.media.name},
            },
            "staticfiles": {
                "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
            },
        }
        self.media_settings = override_settings(
            MEDIA_ROOT=self.media.name, STORAGES=storages
        )
        self.media_settings.enable()
        self.addCleanup(self.media.cleanup)
        self.addCleanup(self.media_settings.disable)

        self.category = CategoryModel.objects.create(name="Clothing")
        self.other_category = CategoryModel.objects.create(name="Computers")
        self.material = AttributeModel.objects.create(
            key="material", label="Material"
        )
        self.cotton = AttributeValueModel.objects.create(
            attribute=self.material, value="cotton", label="Cotton"
        )
        self.size = AttributeModel.objects.create(
            key="size", label="Size"
        )
        self.small = AttributeValueModel.objects.create(
            attribute=self.size, value="S", label="Small"
        )
        self.large = AttributeValueModel.objects.create(
            attribute=self.size, value="L", label="Large"
        )
        self.color = AttributeModel.objects.create(
            key="color", label="Color"
        )
        self.blue = AttributeValueModel.objects.create(
            attribute=self.color, value="blue", label="Blue"
        )
        self.red = AttributeValueModel.objects.create(
            attribute=self.color, value="red", label="Red"
        )

    def create_product(self, title, variants, category=None, with_material=True):
        variants = [dict(variant) for variant in variants]
        first_variant = dict(variants[0])
        first_attributes = first_variant.pop("attributes", [])
        product = ProductModel.objects.create_with_first_variant(
            title=title,
            description=f"{title} description",
            category=category or self.category,
            variant_data=first_variant,
        )
        first = product.variants.get()
        for value in (*first_attributes, *((self.cotton,) if with_material else ())):
            VariantAttributeModel.objects.create(
                variant=first, attribute_value=value
            )
        for variant_data in variants[1:]:
            attributes = variant_data.pop("attributes", [])
            variant = VariantModel.objects.create(product=product, **variant_data)
            for value in (*attributes, *((self.cotton,) if with_material else ())):
                VariantAttributeModel.objects.create(
                    variant=variant, attribute_value=value
                )
        return product

    def test_api_creation_without_variants_returns_clear_error(self):
        response = self.client.post(
            "/api/product/",
            {
                "title": "Missing Variant Product",
                "description": "Should not persist",
                "category": self.category.pk,
            },
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("variants", response.data["error"]["details"])
        self.assertFalse(
            ProductModel.objects.filter(title="Missing Variant Product").exists()
        )

    def test_api_post_rejects_client_variant_id(self):
        response = self.client.post(
            "/api/product/",
            {
                "title": "Client Variant ID",
                "description": "POST must generate variant IDs",
                "category": self.category.pk,
                "variants": [{
                    "id": 987,
                    "base_price": 100,
                    "stock": 1,
                }],
            },
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("variants", response.data["error"]["details"])
        self.assertFalse(ProductModel.objects.filter(title="Client Variant ID").exists())

    def make_png(self, name="product.png"):
        image = Image.new("RGB", (2, 2), "blue")
        output = BytesIO()
        image.save(output, format="PNG")
        return SimpleUploadedFile(name, output.getvalue(), content_type="image/png")

    def test_multipart_post_parses_bracketed_variants_and_multiple_images(self):
        blue = ColorModel.objects.create(value="blue", label="Blue", hex="#0000ff")
        red = ColorModel.objects.create(value="red", label="Red", hex="#ff0000")
        for key, value in (
            ("Memory", "96 GB"),
            ("Processor cores", "12 cores"),
            ("Body material", "Magnesium alloy"),
        ):
            attribute = AttributeModel.objects.create(key=key)
            AttributeValueModel.objects.create(
                attribute=attribute, value=value, label=value
            )
        response = self.client.post(
            "/api/product/",
            {
                "title": "Multipart Product",
                "description": "Multipart description",
                "category": str(self.category.pk),
                "is_available": "false",
                "variants[0][stock]": "42",
                "variants[0][base_price]": "39742492",
                "variants[0][discounted_price]": "34615867",
                "variants[0][attributes][Memory]": "96 GB",
                "variants[0][attributes][Processor cores]": "12 cores",
                "variants[0][attributes][Body material]": "Magnesium alloy",
                "variants[0][color]": str(blue.pk),
                "variants[1][stock]": "37",
                "variants[1][base_price]": "177186165",
                "variants[1][discounted_price]": "153190595",
                "variants[1][attributes][Memory]": "96 GB",
                "variants[1][attributes][Body material]": "Magnesium alloy",
                "variants[1][color]": str(red.pk),
                "images": [self.make_png("front.png"), self.make_png("back.png")],
            },
            format="multipart",
        )

        self.assertEqual(response.status_code, 201, response.data)
        product = ProductModel.objects.get(title="Multipart Product")
        self.assertFalse(product.is_available)
        self.assertEqual(product.variants.count(), 2)
        self.assertEqual(
            list(product.variants.order_by("stock").values_list("stock", flat=True)),
            [37, 42],
        )
        variants_by_stock = {
            variant.stock: variant
            for variant in product.variants.prefetch_related(
                "attributes__attribute_value__attribute", "colors"
            )
        }
        attributes = {
            assignment.attribute_value.attribute.key: assignment.attribute_value.value
            for assignment in variants_by_stock[42].attributes.all()
        }
        self.assertEqual(
            attributes,
            {
                "Memory": "96 GB",
                "Processor cores": "12 cores",
                "Body material": "Magnesium alloy",
            },
        )
        self.assertEqual(variants_by_stock[42].colors.get().color_id, blue.pk)
        self.assertEqual(product.images.count(), 2)

    def test_multipart_patch_parses_bracketed_variant_and_image(self):
        blue = ColorModel.objects.create(value="blue", label="Blue", hex="#0000ff")
        product = self.create_product(
            "Multipart Patch Product", [{"base_price": 100, "stock": 2}]
        )
        response = self.client.patch(
            f"/api/product/{product.pk}/",
            {
                "description": "Updated with multipart",
                "is_available": "false",
                "variants[0][stock]": "9",
                "variants[0][base_price]": "150",
                "variants[0][attributes][size]": "L",
                "variants[0][attributes][material]": "cotton",
                "variants[0][color]": str(blue.pk),
                "images": [self.make_png("updated.png")],
            },
            format="multipart",
        )

        self.assertEqual(response.status_code, 200, response.data)
        product.refresh_from_db()
        self.assertEqual(product.description, "Updated with multipart")
        self.assertFalse(product.is_available)
        self.assertEqual(product.variants.count(), 1)
        self.assertEqual(product.variants.get().stock, 9)
        self.assertEqual(product.variants.get().colors.get().color_id, blue.pk)
        self.assertEqual(product.images.count(), 1)

    def test_json_post_still_accepts_nested_variants(self):
        blue = ColorModel.objects.create(value="blue", label="Blue", hex="#0000ff")
        response = self.client.post(
            "/api/product/",
            {
                "title": "JSON Product",
                "description": "JSON description",
                "category": self.category.pk,
                "is_available": True,
                "variants": [{
                    "base_price": "100.00",
                    "stock": 2,
                    "attributes": {"size": "S", "material": "cotton"},
                    "color": blue.pk,
                }],
            },
            format="json",
        )

        self.assertEqual(response.status_code, 201, response.data)
        self.assertTrue(ProductModel.objects.get(title="JSON Product").is_available)

    def test_create_and_exact_list_detail_contract(self):
        response = self.client.post(
            "/api/product/",
            {
                "title": "Denim Shirt",
                "description": "A quality denim shirt.",
                "category": self.category.pk,
                "variants": [{
                    "base_price": "450000",
                    "discounted_price": "380000",
                    "stock": 7,
                    "attributes": {"size": "L", "color": "blue", "material": "cotton"},
                }],
            },
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.data)
        product = ProductModel.objects.get(title="Denim Shirt")
        self.assertEqual(product.variants.count(), 1)

        detail = self.client.get(f"/api/product/{product.pk}/")
        self.assertEqual(detail.status_code, 200, detail.data)
        self.assertEqual(
            set(detail.data),
            {
                "id", "title", "category", "category_label", "description", "images",
                "is_available", "stock", "attribute_list", "variants",
            },
        )
        self.assertEqual(detail.data["id"], str(product.pk))
        self.assertEqual(detail.data["title"], "Denim Shirt")
        self.assertEqual(detail.data["category"], "clothing")
        self.assertEqual(detail.data["category_label"], "Clothing")
        self.assertEqual(detail.data["stock"], 7)
        self.assertTrue(detail.data["is_available"])
        self.assertEqual(
            detail.data["attribute_list"],
            [
                {
                    "key": "color",
                    "label": "Color",
                    "values": [{"label": "Blue", "value": "blue"}],
                },
                {
                    "key": "material",
                    "label": "Material",
                    "values": [{"label": "Cotton", "value": "cotton"}],
                },
                {
                    "key": "size",
                    "label": "Size",
                    "values": [{"label": "Large", "value": "L"}],
                },
            ],
        )
        self.assertEqual(
            detail.data["variants"][0]["attributes"],
            {"size": "L", "color": "blue", "material": "cotton"},
        )
        self.assertNotIn("min_price", detail.data)
        self.assertNotIn("max_price", detail.data)

        listing = self.client.get("/api/product/", {"search": "Denim Shirt"})
        self.assertEqual(listing.status_code, 200, listing.data)
        self.assertEqual(
            set(listing.data["results"][0]),
            {
                "id", "name", "category", "category_label", "description", "stock",
                "base_price", "discounted_price", "images", "attribute_list",
                "is_available",
            },
        )
        self.assertEqual(listing.data["results"][0]["base_price"], 450000)
        self.assertEqual(listing.data["results"][0]["discounted_price"], 380000)
        self.assertEqual(
            listing.data["results"][0]["attribute_list"],
            [
                {
                    "key": "color",
                    "label": "Color",
                    "values": [{"label": "Blue", "value": "blue"}],
                },
                {
                    "key": "material",
                    "label": "Material",
                    "values": [{"label": "Cotton", "value": "cotton"}],
                },
                {
                    "key": "size",
                    "label": "Size",
                    "values": [{"label": "Large", "value": "L"}],
                },
            ],
        )
        for forbidden in ("variants", "attributes", "min_price", "max_price"):
            self.assertNotIn(forbidden, listing.data["results"][0])

    def test_list_selects_cheapest_effective_price_and_keeps_prices_paired(self):
        product = self.create_product(
            "Price Pair",
            [
                {
                    "base_price": 500000,
                    "discounted_price": 400000,
                    "stock": 2,
                    "attributes": [self.small],
                },
                {
                    "base_price": 450000,
                    "discounted_price": None,
                    "stock": 3,
                    "attributes": [self.large],
                },
            ],
        )
        response = self.client.get("/api/product/", {"search": "Price Pair"})
        row = response.data["results"][0]
        self.assertEqual(row["base_price"], 500000)
        self.assertEqual(row["discounted_price"], 400000)
        self.assertEqual(row["stock"], 5)
        self.assertEqual(product.variants.count(), 2)

    def test_out_of_stock_cheapest_variant_is_not_selected(self):
        self.create_product(
            "Stock Selection",
            [
                {
                    "base_price": 400000,
                    "discounted_price": 300000,
                    "stock": 0,
                    "attributes": [self.small],
                },
                {
                    "base_price": 350000,
                    "discounted_price": None,
                    "stock": 4,
                    "attributes": [self.large],
                },
            ],
        )
        row = self.client.get(
            "/api/product/", {"search": "Stock Selection"}
        ).data["results"][0]
        self.assertEqual(row["base_price"], 350000)
        self.assertIsNone(row["discounted_price"])
        self.assertEqual(row["stock"], 4)
        self.assertTrue(row["is_available"])

    def test_equal_effective_prices_use_stable_variant_id_tiebreaker(self):
        product = self.create_product(
            "Stable Price",
            [
                {
                    "base_price": 500000,
                    "discounted_price": 400000,
                    "stock": 1,
                    "attributes": [self.small],
                },
                {
                    "base_price": 400000,
                    "discounted_price": None,
                    "stock": 1,
                    "attributes": [self.large],
                },
            ],
        )
        first = product.variants.order_by("pk").first()
        row = self.client.get("/api/product/", {"search": "Stable Price"}).data[
            "results"
        ][0]
        self.assertEqual(row["base_price"], int(first.base_price))
        self.assertEqual(row["discounted_price"], int(first.discounted_price))

    def test_no_in_stock_variants_has_null_list_prices_but_detail_keeps_variants(self):
        product = self.create_product(
            "Unavailable",
            [
                {
                    "base_price": 100000,
                    "discounted_price": 90000,
                    "stock": 0,
                    "attributes": [self.small],
                },
                {
                    "base_price": 80000,
                    "discounted_price": None,
                    "stock": 0,
                    "attributes": [self.large],
                },
            ],
        )
        listed = self.client.get("/api/product/", {"search": "Unavailable"}).data[
            "results"
        ][0]
        self.assertIsNone(listed["base_price"])
        self.assertIsNone(listed["discounted_price"])
        self.assertEqual(listed["stock"], 0)
        self.assertFalse(listed["is_available"])
        detail = self.client.get(f"/api/product/{product.pk}/").data
        self.assertEqual(len(detail["variants"]), 2)
        self.assertEqual(detail["stock"], 0)
        self.assertFalse(detail["is_available"])

    def test_images_return_url_and_alt_in_list_and_detail(self):
        product = self.create_product(
            "Image Product", [{"base_price": 10, "stock": 1}]
        )
        ProductImageModel.objects.create(
            product=product, image=self.make_png(), alt="Front"
        )
        ProductImageModel.objects.create(
            product=product, image=self.make_png("back.png"), alt="Back"
        )
        listing = self.client.get("/api/product/", {"search": "Image Product"}).data[
            "results"
        ][0]
        detail = self.client.get(f"/api/product/{product.pk}/").data
        self.assertEqual(len(listing["images"]), 1)
        self.assertEqual(listing["images"][0]["alt"], "Front")
        self.assertEqual(len(detail["images"]), 2)
        self.assertEqual(detail["images"][1]["alt"], "Back")
        self.assertTrue(detail["images"][0]["url"].endswith(".png"))

    def test_partial_update_preserves_variants_and_rejects_empty_replacement(self):
        product = self.create_product(
            "Patch Product", [{"base_price": 100, "stock": 2}]
        )
        variant_id = product.variants.get().pk
        updated = self.client.patch(
            f"/api/product/{product.pk}/",
            {"description": "Changed"},
            format="json",
        )
        self.assertEqual(updated.status_code, 200, updated.data)
        product.refresh_from_db()
        self.assertEqual(product.description, "Changed")
        self.assertTrue(product.variants.filter(pk=variant_id).exists())
        rejected = self.client.patch(
            f"/api/product/{product.pk}/", {"variants": []}, format="json"
        )
        self.assertEqual(rejected.status_code, 400)
        self.assertEqual(product.variants.count(), 1)

    def test_patch_variant_id_updates_existing_variant(self):
        product = self.create_product(
            "Update Variant", [{"base_price": 100, "stock": 2}]
        )
        variant = product.variants.get()
        response = self.client.patch(
            f"/api/product/{product.pk}/",
            {
                "variants": [{
                    "id": variant.pk,
                    "base_price": 150,
                    "discounted_price": None,
                    "stock": 5,
                    "attributes": {},
                }],
            },
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(product.variants.count(), 1)
        variant.refresh_from_db()
        self.assertEqual(variant.pk, response.data["variants"][0]["id"])
        self.assertEqual(variant.base_price, 150)
        self.assertEqual(variant.stock, 5)

    def test_remove_image_ids_are_patch_only(self):
        product = self.create_product(
            "Image Removal Product", [{"base_price": 100, "stock": 1}]
        )
        image = ProductImageModel.objects.create(
            product=product,
            image=self.make_png(),
            alt="Front",
        )
        post = self.client.post(
            "/api/product/",
            {
                "title": "Invalid Image Removal",
                "description": "POST cannot remove images",
                "category": self.category.pk,
                "remove_image_ids": [image.pk],
                "variants": [{"base_price": 100, "stock": 1}],
            },
            format="json",
        )
        self.assertEqual(post.status_code, 400)
        self.assertTrue(ProductImageModel.objects.filter(pk=image.pk).exists())
        self.assertFalse(
            ProductModel.objects.filter(title="Invalid Image Removal").exists()
        )

        patch = self.client.patch(
            f"/api/product/{product.pk}/",
            {"remove_image_ids": [image.pk]},
            format="json",
        )
        self.assertEqual(patch.status_code, 200, patch.data)
        self.assertFalse(ProductImageModel.objects.filter(pk=image.pk).exists())

    def test_filters_search_sort_and_pagination_are_preserved(self):
        self.create_product(
            "Low Price", [{"base_price": 100, "stock": 1}], self.category
        )
        self.create_product(
            "High Price", [{"base_price": 200, "stock": 1}], self.other_category
        )
        category = self.client.get("/api/product/", {"category": "clothing"})
        self.assertEqual(category.data["count"], 1)
        searched = self.client.get("/api/product/", {"search": "High Price"})
        self.assertEqual(searched.data["results"][0]["name"], "High Price")
        sorted_response = self.client.get("/api/product/", {"sort": "price"})
        self.assertEqual(sorted_response.data["results"][0]["name"], "Low Price")
        paginated = self.client.get("/api/product/", {"page_size": 1, "page": 2})
        self.assertEqual(paginated.data["page"], 2)
        self.assertEqual(paginated.data["page_size"], 1)
        self.assertEqual(paginated.data["total_pages"], 2)
        self.assertEqual(paginated.data["count"], 2)

    def test_attribute_filters_and_price_filters_use_variant_values(self):
        self.create_product(
            "Blue Small",
            [{
                "base_price": 100,
                "discounted_price": 80,
                "stock": 2,
                "attributes": [self.small, self.blue],
            }],
        )
        self.create_product(
            "Red Large",
            [{
                "base_price": 200,
                "stock": 2,
                "attributes": [self.large, self.red],
            }],
        )
        blue = self.client.get("/api/product/", {"color": "blue"})
        self.assertEqual(blue.data["count"], 1)
        min_price = self.client.get("/api/product/", {"min_price": 150})
        self.assertEqual(min_price.data["count"], 1)
        max_price = self.client.get("/api/product/", {"max_price": 100})
        self.assertEqual(max_price.data["count"], 1)

    def test_query_count_does_not_scale_with_product_or_variant_count(self):
        self.create_product("Query One", [{"base_price": 100, "stock": 1}])
        connection.queries_log.clear()
        self.client.get("/api/product/", {"page_size": 100})
        one_product_queries = len(connection.queries)

        self.create_product(
            "Query Many",
            [
                {"base_price": 100 + i, "stock": 1, "attributes": [v]}
                for i, v in enumerate([self.small, self.large])
            ],
        )
        self.create_product(
            "Query Three", [{"base_price": 500, "stock": 1}]
        )
        connection.queries_log.clear()
        self.client.get("/api/product/", {"page_size": 100})
        many_product_queries = len(connection.queries)
        self.assertEqual(one_product_queries, many_product_queries)

        first = ProductModel.objects.get(title="Query One")
        many = ProductModel.objects.get(title="Query Many")
        connection.queries_log.clear()
        self.client.get(f"/api/product/{first.pk}/")
        one_variant_detail_queries = len(connection.queries)
        connection.queries_log.clear()
        self.client.get(f"/api/product/{many.pk}/")
        many_variant_detail_queries = len(connection.queries)
        self.assertEqual(one_variant_detail_queries, many_variant_detail_queries)

    def test_attribute_key_endpoint_returns_keys_without_values(self):
        response = self.client.get("/api/attributes/keys/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.data,
            [
                {"key": "color", "label": "Color"},
                {"key": "material", "label": "Material"},
                {"key": "size", "label": "Size"},
            ],
        )
        self.assertTrue(all("values" not in row for row in response.data))
        obsolete = self.client.get("/api/product/types/")
        self.assertEqual(obsolete.status_code, 405)
        self.assertNotIn(
            "is_variant",
            {field.name for field in AttributeModel._meta.get_fields()},
        )

    def test_attribute_values_endpoint_filters_key_and_preserves_labels(self):
        AttributeValueModel.objects.create(
            attribute=self.color, value="black", label="Midnight"
        )
        other = AttributeModel.objects.create(key="processor", label="CPU")
        AttributeValueModel.objects.create(
            attribute=other, value="16-core", label="Sixteen cores"
        )

        response = self.client.get(
            "/api/attributes/values/", {"key": "color"}
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(
            response.data,
            {
                "key": "color",
                "label": "Color",
                "values": [
                    {"value": "black", "label": "Midnight"},
                    {"value": "blue", "label": "Blue"},
                    {"value": "red", "label": "Red"},
                ],
            },
        )
        missing_key = self.client.get("/api/attributes/values/")
        self.assertEqual(missing_key.status_code, 400)
        unknown_key = self.client.get(
            "/api/attributes/values/", {"key": "not-a-key"}
        )
        self.assertEqual(unknown_key.status_code, 404)

    def test_attribute_read_endpoints_have_constant_query_counts(self):
        self.client.get("/api/attributes/keys/")
        with self.assertNumQueries(1):
            self.client.get("/api/attributes/keys/")
        with self.assertNumQueries(2):
            self.client.get("/api/attributes/values/", {"key": "color"})

    def test_list_aggregates_distinct_variant_attributes_per_product(self):
        first = self.create_product(
            "List Attribute First",
            [
                {"base_price": 100, "stock": 1, "attributes": [self.small, self.blue]},
                {"base_price": 110, "stock": 1, "attributes": [self.large, self.blue]},
                {"base_price": 120, "stock": 1, "attributes": [self.large, self.red]},
            ],
            with_material=False,
        )
        second = self.create_product(
            "List Attribute Second",
            [{"base_price": 100, "stock": 1, "attributes": [self.small, self.blue]}],
            with_material=False,
        )
        empty = self.create_product(
            "List Attribute Empty",
            [{"base_price": 100, "stock": 1}],
            with_material=False,
        )

        response = self.client.get("/api/product/", {"page_size": 20})
        self.assertEqual(response.status_code, 200, response.data)
        results_by_title = {
            result["name"]: result for result in response.data["results"]
        }
        self.assertEqual(
            results_by_title[first.title]["attribute_list"],
            [
                {
                    "key": "color",
                    "label": "Color",
                    "values": [
                        {"label": "Blue", "value": "blue"},
                        {"label": "Red", "value": "red"},
                    ],
                },
                {
                    "key": "size",
                    "label": "Size",
                    "values": [
                        {"label": "Large", "value": "L"},
                        {"label": "Small", "value": "S"},
                    ],
                },
            ],
        )
        self.assertEqual(
            results_by_title[second.title]["attribute_list"],
            [
                {
                    "key": "color",
                    "label": "Color",
                    "values": [{"label": "Blue", "value": "blue"}],
                },
                {
                    "key": "size",
                    "label": "Size",
                    "values": [{"label": "Small", "value": "S"}],
                },
            ],
        )
        self.assertEqual(results_by_title[empty.title]["attribute_list"], [])

    def test_detail_aggregates_distinct_variant_attributes_without_leaking(self):
        unused = AttributeModel.objects.create(
            key="unused", label="Unused"
        )
        AttributeValueModel.objects.create(
            attribute=unused, value="never-assigned", label="Never assigned"
        )
        green = AttributeValueModel.objects.create(
            attribute=self.color, value="green", label="Green"
        )
        first = self.create_product(
            "Attribute First",
            [
                {"base_price": 100, "stock": 1, "attributes": [self.blue]},
                {"base_price": 110, "stock": 1, "attributes": [self.blue]},
                {"base_price": 120, "stock": 1, "attributes": [green]},
            ],
        )
        second = self.create_product(
            "Attribute Second",
            [{"base_price": 100, "stock": 1, "attributes": [self.red]}],
        )

        first_detail = self.client.get(f"/api/product/{first.pk}/").data
        second_detail = self.client.get(f"/api/product/{second.pk}/").data
        first_attributes = {item["key"]: item["values"] for item in first_detail["attribute_list"]}
        second_attributes = {item["key"]: item["values"] for item in second_detail["attribute_list"]}

        self.assertEqual(
            first_attributes["color"],
            [
                {"label": "Blue", "value": "blue"},
                {"label": "Green", "value": "green"},
            ],
        )
        self.assertEqual(
            second_attributes["color"],
            [{"label": "Red", "value": "red"}],
        )
        self.assertNotIn("unused", first_attributes)
        self.assertNotIn("size", first_attributes)
        self.assertIn("material", first_attributes)
        self.assertEqual(
            {field.name for field in ProductModel._meta.get_fields()}
            & {"attributes", "attribute_values", "product_attribute_values"},
            set(),
        )
