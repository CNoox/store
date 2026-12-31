from rest_framework import serializers
from cart.models import CartItemModel,CartModel
from product.models import VariantModel


class ImageSerializer(serializers.Serializer):
    id = serializers.IntegerField(read_only=True)
    url = serializers.URLField(read_only=True)
    alt = serializers.CharField(read_only=True)

class ColorSerializer(serializers.Serializer):
    value = serializers.CharField(read_only=True)
    label = serializers.CharField(read_only=True)
    hex = serializers.CharField(read_only=True)

class CartItemSerializer(serializers.ModelSerializer):
    variant_id = serializers.IntegerField(source='variant.id',read_only=True)
    product_id = serializers.IntegerField(source='variant.product.id',read_only=True)
    title = serializers.CharField(source='variant.product.title',read_only=True)
    image = ImageSerializer(read_only=True)
    color = ColorSerializer(source='variant.colors.color',read_only=True)
    attributes = serializers.SerializerMethodField(read_only=True)
    quantity = serializers.IntegerField(read_only=True)
    base_price = serializers.IntegerField(source='variant.base_price',read_only=True)
    discounted_price = serializers.IntegerField(source='variant.discounted_price',read_only=True)
    line_base_total = serializers.SerializerMethodField(read_only=True)
    line_payable_total = serializers.SerializerMethodField(read_only=True)
    stock = serializers.IntegerField(source='variant.stock',read_only=True)
    availability_status = serializers.SerializerMethodField(read_only=True)
    warning_code = serializers.SerializerMethodField(read_only=True)


    class Meta:
        model = CartItemModel
        fields = ['variant_id','product_id',
                  'title','image','color',
                  'attributes','quantity',
                  'base_price','discounted_price',
                  'line_base_total','line_payable_total',
                  'stock','availability_status','warning_code']

    def get_image(self,obj):
        images = obj.variant.product.images.all()
        return ImageSerializer(images[0]).data if images else None


    def get_attributes(self, obj):
        assignment = obj.variant.attributes.all()
        return {
            item.attribute_value.attribute.key: item.attribute_value.value
            for item in assignment
        }

    def get_line_base_total(self,obj):
        return obj.variant.base_price * obj.quantity

    def get_line_payable_total(self,obj):
        price = obj.variant.discounted_price if obj.variant.discounted_price is not None else obj.variant.base_price
        return price * obj.quantity

    def get_availability_status(self,obj):
            return 'AVAILABLE' if obj.variant.stock >= obj.quantity and obj.variant.product.is_available else 'UNAVAILABLE'

    def get_warning_code(self, obj):
        if obj.quantity > obj.variant.stock and obj.variant.stock > 0:
            return 'CART_ITEM_STOCK_CLAMPED'
        elif obj.variant.stock <= 0 or not obj.variant.product.is_available:
            return 'CART_ITEM_UNAVAILABLE'
        return None


class SummarySerializer(serializers.Serializer):
    distinct_items_count = serializers.SerializerMethodField(read_only=True)
    total_quantity = serializers.SerializerMethodField(read_only=True)
    subtotal_price = serializers.SerializerMethodField(read_only=True)
    total_discount = serializers.SerializerMethodField(read_only=True)
    payable_total = serializers.SerializerMethodField(read_only=True)
    has_unavailable_items = serializers.SerializerMethodField(read_only=True)
    can_checkout = serializers.SerializerMethodField(read_only=True)
    warnings = serializers.SerializerMethodField(read_only=True)

    def get_distinct_items_count(self,obj):
        return obj.items.count()

    def get_total_quantity(self,obj):
        return sum(item.quantity for item in obj.items.all())

    def get_subtotal_price(self,obj):
        return sum(item.variant.base_price * item.quantity for item in obj.items.all())

    def get_payable_total(self,obj):
        return sum((item.variant.discounted_price if item.variant.discounted_price is not None else item.variant.base_price) * item.quantity for item in obj.items.all())

    def get_total_discount(self,obj):
        return self.get_subtotal_price(obj) - self.get_payable_total(obj)

    def get_has_unavailable_items(self,obj):
        return any(
            item.variant.stock <= 0 or not item.variant.product.is_available
            for item in obj.items.all()
        )

    def get_can_checkout(self,obj):
        return bool(obj.items.all()) and all(
            item.variant.stock > 0 and item.variant.product.is_available and item
            for item in obj.items.all()
        )

    def get_warnings(self,obj):
        warnings = []
        if any(item.quantity > item.variant.stock and item.variant.stock > 0 for item in obj.items.all()):
            warnings.append('CART_ITEM_STOCK_CLAMPED')
        elif any(item.variant.stock <= 0 or not item.variant.product.is_available for item in obj.items.all()):
            warnings.append('CART_ITEM_UNAVAILABLE')
        return warnings or None



class CartSerializer(serializers.ModelSerializer):
    items = CartItemSerializer(many=True)
    summary = SummarySerializer(source='*',read_only=True)
    class Meta:
        model = CartModel
        fields = ['items','summary']

class WriteItemCartSerializer(serializers.ModelSerializer):
    variant = serializers.PrimaryKeyRelatedField(
        queryset=VariantModel.objects.all()
    )
    quantity = serializers.IntegerField(min_value=1)

    class Meta:
        model = CartItemModel
        fields = ['variant', 'quantity']


class WriteCartSerializer(serializers.Serializer):
    items = WriteItemCartSerializer(many=True)

    def create(self, validated_data):
        cart = self.context['cart']
        items_data = validated_data.pop('items')
        if len(items_data) > 30:
            raise serializers.ValidationError({'Error for count of items'})
        for item in items_data:
            variant = cart.items.filter(variant=item['variant']).exists()
            if variant:
                variant = cart.items.filter(variant=item['variant']).first()
                variant.quantity =+ item['quantity']
                variant.save()
                return cart
            CartItemModel.objects.update_or_create(
                cart=cart,
                variant=item['variant'],
                quantity=item['quantity']
            )

        return cart

