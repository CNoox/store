from django.db import models
from product.models import VariantModel
from account.models import UserModel

# Create your models here.

class CartItemModel(models.Model):
    variant = models.ForeignKey(VariantModel, on_delete=models.CASCADE, related_name='cart_item')
    cart = models.ForeignKey("CartModel", on_delete=models.CASCADE, related_name='items')
    quantity = models.PositiveIntegerField(default=1)

    def __str__(self):
        return str(self.quantity)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['variant', 'cart'],
                name='unique_variant_per_cart'
            )
        ]


class CartModel(models.Model):
    user = models.OneToOneField(UserModel, on_delete=models.CASCADE, related_name='cart')

    def __str__(self):
        return str(self.user)

