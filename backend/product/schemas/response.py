from product.serializer import (
    AllProductSerializer,
    ProductImageSerializer,
    CategorySerializer,
    AttributeSerializer,
    AttributeKeyReadSerializer,
    AttributeValuesReadSerializer,
    AttributeKeySerializer,
    AttributeValueManagementSerializer,
    ProductPaginationSerializer,
    ColorSerializer,
)
from account.serializer import SCHErrorResponseSerializer, SCHMessageSerializer

GET_PRODUCTS_RESPONSE = {200: ProductPaginationSerializer}
GET_PRODUCT_RESPONSE = {200: AllProductSerializer, 404: SCHErrorResponseSerializer}
POST_PRODUCT_RESPONSE = {201: AllProductSerializer, 400: SCHErrorResponseSerializer, 404: SCHErrorResponseSerializer}
UPDATE_PRODUCT_RESPONSE = {200: AllProductSerializer, 400: SCHErrorResponseSerializer, 404: SCHErrorResponseSerializer}
DELETE_PRODUCT_RESPONSE = {204: SCHMessageSerializer, 404: SCHErrorResponseSerializer}

GET_PRODUCT_IMAGE_RESPONSE = {200: ProductImageSerializer, 404: SCHErrorResponseSerializer}
UPDATE_PRODUCT_IMAGE_RESPONSE = {200: ProductImageSerializer, 400: SCHErrorResponseSerializer, 404: SCHErrorResponseSerializer}
DELETE_IMAGE_RESPONSE = {204: SCHMessageSerializer, 404: SCHErrorResponseSerializer}

GET_CATEGORIES_RESPONSE = {200: CategorySerializer(many=True)}
GET_CATEGORY_RESPONSE = {200: CategorySerializer, 404: SCHErrorResponseSerializer}
POST_CATEGORY_RESPONSE = {201: CategorySerializer, 400: SCHErrorResponseSerializer}
UPDATE_CATEGORY_RESPONSE = {200: CategorySerializer, 400: SCHErrorResponseSerializer, 404: SCHErrorResponseSerializer}
DELETE_CATEGORY_RESPONSE = {204: SCHMessageSerializer, 404: SCHErrorResponseSerializer}

GET_ATTRIBUTE_KEYS_RESPONSE = {200: AttributeKeyReadSerializer(many=True)}
GET_ATTRIBUTE_VALUES_RESPONSE = {
    200: AttributeValuesReadSerializer,
    400: SCHErrorResponseSerializer,
    404: SCHErrorResponseSerializer,
}
POST_ATTRIBUTE_RESPONSE = {201: AttributeSerializer, 400: SCHErrorResponseSerializer}
UPDATE_ATTRIBUTE_RESPONSE = {200: AttributeSerializer, 400: SCHErrorResponseSerializer, 404: SCHErrorResponseSerializer}
DELETE_ATTRIBUTE_RESPONSE = {204: SCHMessageSerializer, 404: SCHErrorResponseSerializer}
POST_ATTRIBUTE_VALUE_RESPONSE = {201: AttributeValueManagementSerializer, 400: SCHErrorResponseSerializer}
UPDATE_ATTRIBUTE_VALUE_RESPONSE = {200: AttributeValueManagementSerializer, 400: SCHErrorResponseSerializer, 404: SCHErrorResponseSerializer}
DELETE_ATTRIBUTE_VALUE_RESPONSE = {204: SCHMessageSerializer, 404: SCHErrorResponseSerializer}
GET_COLOR_RESPONSE = {200: ColorSerializer(many=True)}