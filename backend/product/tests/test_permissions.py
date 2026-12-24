from django.test import TestCase
from rest_framework.test import APIClient

from account.models import UserModel
from product.models import (
    AttributeModel,
    AttributeValueModel,
    CategoryModel,
    ColorModel,
    ProductModel,
    VariantAttributeModel,
)


class AttributePermissionTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.superuser = UserModel.objects.create(
            email="owner@example.com",
            is_superuser=True,
            is_staff=True,
        )
        self.website_admin = UserModel.objects.create(
            email="staff@example.com",
            is_superuser=False,
            is_staff=True,
        )
        self.regular = UserModel.objects.create(
            email="user@example.com",
            is_superuser=False,
            is_staff=False,
        )

    def test_superuser_can_create_and_update_attribute_key(self):
        self.client.force_authenticate(self.superuser)
        created = self.client.post(
            "/api/product/types/",
            {"key": "color", "label": "Color"},
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.data)
        attribute = AttributeModel.objects.get(key="color")
        updated = self.client.patch(
            f"/api/product/types/{attribute.pk}/",
            {"key": "shade"},
            format="json",
        )
        self.assertEqual(updated.status_code, 200, updated.data)
        invalid_flag = self.client.post(
            "/api/product/types/",
            {"key": "another-key", "is_variant": True},
            format="json",
        )
        self.assertEqual(invalid_flag.status_code, 400)

    def test_staff_cannot_create_attribute_key_but_can_add_value(self):
        attribute = AttributeModel.objects.create(
            key="color",
        )
        self.client.force_authenticate(self.website_admin)
        key_create = self.client.post(
            "/api/product/types/",
            {"key": "material"},
            format="json",
        )
        self.assertEqual(key_create.status_code, 403)

        value_create = self.client.post(
            "/api/product/types/values/",
            {"attribute": attribute.pk, "value": "black"},
            format="json",
        )
        self.assertEqual(value_create.status_code, 201, value_create.data)
        self.assertTrue(
            AttributeValueModel.objects.filter(
                attribute=attribute,
                value="black",
            ).exists()
        )

    def test_website_admin_can_create_product_using_existing_key_and_new_value(self):
        category = CategoryModel.objects.create(name="Admin Products")
        color = AttributeModel.objects.create(key="color")
        navy = ColorModel.objects.create(
            value="navy", label="Navy", hex="#000080"
        )
        self.client.force_authenticate(self.website_admin)
        response = self.client.post(
            "/api/product/",
            {
                "title": "Staff Product",
                "description": "Created by a website admin",
                "category": category.pk,
                "is_available": True,
                "variants": [{
                    "base_price": 100,
                    "stock": 2,
                    "attributes": {"color": "navy"},
                    "color": navy.pk,
                }],
            },
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertTrue(
            AttributeValueModel.objects.filter(
                attribute=color, value="navy"
            ).exists()
        )
        key_response = self.client.post(
            "/api/product/types/",
            {"key": "new-key"},
            format="json",
        )
        self.assertEqual(key_response.status_code, 403)

    def test_regular_user_cannot_modify_attribute_definitions(self):
        attribute = AttributeModel.objects.create(
            key="color",
        )
        self.client.force_authenticate(self.regular)
        key_create = self.client.post(
            "/api/product/types/",
            {"key": "material"},
            format="json",
        )
        value_create = self.client.post(
            "/api/product/types/values/",
            {"attribute": attribute.pk, "value": "black"},
            format="json",
        )
        self.assertEqual(key_create.status_code, 403)
        self.assertEqual(value_create.status_code, 403)

    def test_staff_cannot_edit_or_delete_attribute_values(self):
        attribute = AttributeModel.objects.create(
            key="color",
        )
        value = AttributeValueModel.objects.create(
            attribute=attribute,
            value="black",
        )
        self.client.force_authenticate(self.website_admin)
        updated = self.client.patch(
            f"/api/product/types/values/{value.pk}/",
            {"value": "blue"},
            format="json",
        )
        deleted = self.client.delete(
            f"/api/product/types/values/{value.pk}/"
        )
        self.assertEqual(updated.status_code, 403)
        self.assertEqual(deleted.status_code, 403)

    def test_assigned_attribute_and_value_cannot_be_deleted(self):
        fixed_attribute = AttributeModel.objects.create(key="material")
        value = AttributeValueModel.objects.create(
            attribute=fixed_attribute,
            value="metal",
        )
        category = CategoryModel.objects.create(name="Type Safety")
        color = ColorModel.objects.create(
            value="black", label="Black", hex="#000000"
        )
        product = ProductModel.objects.create_with_first_variant(
            title="Type Safety Product",
            description="Test",
            category=category,
            variant_data={"base_price": 10, "stock": 1},
            variant_attributes=[value],
            color=color,
        )
        self.client.force_authenticate(self.superuser)
        key_delete = self.client.delete(
            f"/api/product/types/{fixed_attribute.pk}/"
        )
        value_delete = self.client.delete(
            f"/api/product/types/values/{value.pk}/"
        )
        self.assertEqual(key_delete.status_code, 400)
        self.assertEqual(value_delete.status_code, 400)
        self.assertTrue(AttributeValueModel.objects.filter(pk=value.pk).exists())

    def test_superuser_can_manage_attribute_value_and_attribute_details(self):
        attribute = AttributeModel.objects.create(
            key="connection",
        )
        self.client.force_authenticate(self.superuser)
        created = self.client.post(
            "/api/product/types/values/",
            {"attribute": attribute.pk, "value": "USB-C"},
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.data)
        value_id = created.data["id"]
        key_list = self.client.get("/api/attributes/keys/")
        self.assertEqual(key_list.status_code, 200)
        self.assertEqual(
            key_list.data,
            [{"key": "connection", "label": "connection"}],
        )
        values = self.client.get(
            "/api/attributes/values/", {"key": "connection"}
        )
        self.assertEqual(values.status_code, 200)
        self.assertEqual(
            values.data["values"],
            [{"value": "USB-C", "label": "USB-C"}],
        )
        updated = self.client.patch(
            f"/api/product/types/values/{value_id}/",
            {"value": "Bluetooth"},
            format="json",
        )
        self.assertEqual(updated.status_code, 200, updated.data)
        deleted = self.client.delete(f"/api/product/types/values/{value_id}/")
        self.assertEqual(deleted.status_code, 204)
        key_deleted = self.client.delete(f"/api/product/types/{attribute.pk}/")
        self.assertEqual(key_deleted.status_code, 204)

    def test_attribute_read_endpoints_replace_legacy_get_routes(self):
        AttributeModel.objects.create(key="material")
        variable = AttributeModel.objects.create(key="color")
        self.client.force_authenticate(self.superuser)
        listed = self.client.get("/api/attributes/keys/")
        values = self.client.get(
            "/api/attributes/values/", {"key": variable.key}
        )
        obsolete_list = self.client.get("/api/product/types/")
        obsolete_detail = self.client.get(
            f"/api/product/types/{variable.pk}/"
        )
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(values.status_code, 200)
        self.assertTrue(all("values" not in item for item in listed.data))
        self.assertEqual(obsolete_list.status_code, 405)
        self.assertEqual(obsolete_detail.status_code, 405)
