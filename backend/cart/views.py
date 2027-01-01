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
from .exceptions import CartItemUNAVAILABLE
from rest_framework import status


class CartAPIView(APIView):
    permission_classes = [IsAuthenticated]
    http_method_names = ['get']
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
    @extend_schema(
        responses={200:CartSerializer},
    )
    def get(self,request):
        queryset = self.get_queryset(request)
        serializer = CartSerializer(queryset,context={'request':request})
        return Response(serializer.data,status=status.HTTP_200_OK)

class UpdateCartAPIView(APIView):
    permission_classes = [IsAuthenticated]
    http_method_names = ['put','delete']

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

    @extend_schema(
        request=WriteCartSerializer,
        responses={200:CartSerializer},
    )
    def put(self,request,pk=None):
        queryset = self.get_queryset(request)
        serializer = WriteCartSerializer(data=request.data,context={'cart':queryset,'variant_id':pk})
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(CartSerializer(queryset,context={'request':request}).data,status=status.HTTP_200_OK)

    @extend_schema(
        responses={200:CartSerializer},
    )
    def delete(self,request,pk=None):
        queryset = self.get_queryset(request)
        item = queryset.items.filter(variant_id=pk)
        if not item.exists():
            raise CartItemUNAVAILABLE('The requested resource was not found.')
        item.delete()
        queryset.refresh_from_db()
        return Response(CartSerializer(queryset,context={'request':request}).data,status=status.HTTP_200_OK)
