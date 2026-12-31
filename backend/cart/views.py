from django.shortcuts import render

# Create your views here.

from rest_framework.views import APIView
from rest_framework.response import Response
from django.db.models import Prefetch
from product.models import VariantAttributeModel,ColorVariantModel
from .models import CartModel,CartItemModel
from .serializer import CartSerializer, WriteCartSerializer
from rest_framework.permissions import IsAuthenticated
from rest_framework.parsers import JSONParser, FormParser, MultiPartParser
from drf_spectacular.utils import extend_schema


class CartAPIView(APIView):
    permission_classes = [IsAuthenticated]
    parser_classes = [FormParser, MultiPartParser, JSONParser]
    def get_queryset(self,request):
        cart,_ = CartModel.objects.prefetch_related(
            Prefetch(
                'items',
                queryset=CartItemModel.objects.select_related(
                    'variant__product',
                ).prefetch_related(
                    Prefetch(
                        'variant__product__images',
                    ),
                    Prefetch(
                        'variant__attributes',
                        queryset=VariantAttributeModel.objects.select_related(
                            'attribute_value__attribute',
                        ),
                    ),
                    Prefetch(
                        'variant__colors',
                        queryset=ColorVariantModel.objects.select_related(
                            'color',
                        ),
                    ),
                ),
            ),
        ).get_or_create(user=request.user)
        return cart

    def get(self,request):
        queryset = self.get_queryset(request)
        serializer = CartSerializer(queryset)
        return Response(serializer.data)

    @extend_schema(
        request=WriteCartSerializer,
        responses=[CartSerializer],
    )
    def post(self,request):
        queryset = self.get_queryset(request)
        serializer = WriteCartSerializer(data=request.data,context={'cart':queryset})
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)
