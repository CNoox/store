from rest_framework.exceptions import APIException
from rest_framework import status

class CartItemUNAVAILABLE(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = 'Cart item has UNAVAILABLE.'
    default_code = 'CART_ITEM_UNAVAILABLE'

class CartDistinctLimitExceeded(APIException):
    status_code = status.HTTP_400_BAD_REQUEST
    default_detail = 'Cart\'s distinct limit exceeded.'
    default_code = 'CART_DISTINCT_LIMIT_EXCEEDED'

class CartItemStockClamped(APIException):
    status_code = status.HTTP_200_OK
    default_detail = 'Cart\'s stock clamp exceeded.'
    default_code = 'CART_STOCK_CLAMP_EXCEEDED'
