from django.urls import path
from .views import CartAPIView,UpdateCartAPIView

app_name = 'cart'

urlpatterns = [
    path('', CartAPIView.as_view(), name='cart'),
    path('items/<int:pk>/', UpdateCartAPIView.as_view(), name='update-cart'),
]
