from django.urls import path
from .views import CartAPIView

app_name = 'cart'

urlpatterns = [
    path('', CartAPIView.as_view(), name='cart'),
]
