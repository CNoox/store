from django.test import TestCase
from rest_framework.test import APIClient

from account.models import ProfileModel, UserModel
from order.models import AddressModel, OrderModel


class OrderEndpointTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.admin = UserModel.objects.create(
            email="admin@example.com", is_superuser=True, is_staff=True
        )
        self.client.force_authenticate(self.admin)
        ProfileModel.objects.create(
            user=self.admin, first_name="Ada", last_name="Lovelace"
        )
        self.order = OrderModel.objects.create(
            user=self.admin,
            status=OrderModel.Status.PROCESSING,
            total_price="100",
            items=[],
        )
        AddressModel.objects.create(
            order=self.order, address="1 Main Street", phone_number="09123456789"
        )

    def test_retrieve_selects_address_without_extra_query(self):
        with self.assertNumQueries(1):
            response = self.client.get(f"/api/order/{self.order.order_number}/")

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["name"], "Ada Lovelace")
        self.assertEqual(response.data["email"], self.admin.email)
        self.assertEqual(response.data["address"], "1 Main Street")
        self.assertEqual(response.data["phone_number"], "09123456789")
