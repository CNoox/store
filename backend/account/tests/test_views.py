from rest_framework.test import APITestCase
from ..models import UserModel
from django.urls import reverse
from rest_framework import status

class UserAPITest(APITestCase):
    def setUp(self):
        self.url = reverse('account:show-user-list')
        self.user = UserModel.objects.create_user_with_phone_number(
            phone_number="0912345678",
            is_staff=True,
            is_superuser=True,
        )
    def test_phone_number(self):
        self.assertEqual(self.user.phone_number, "0912345678")
        print("create account with phone_number is tested.\n"+"-"*10, flush=True)

    def test_user_detail(self):
        self.assertEqual(self.user.is_staff, True)
        print("is_staff is tested.\n"+"-"*10, flush=True)

    def test_user_detail_2(self):
        self.assertEqual(self.user.is_superuser, True)
        print("is_superuser is tested.\n"+"-"*10, flush=True)

    def test_get(self):
        self.client.force_authenticate(user=self.user)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(UserModel.objects.count(), 1)
        print("-"*10+"\nget method is tested.\n"+"-"*10, flush=True)