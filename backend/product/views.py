from django.db import transaction
from rest_framework import status, viewsets
from rest_framework import permissions
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.exceptions import NotFound, ValidationError
from drf_spectacular.utils import extend_schema, OpenApiParameter

from django.conf import settings

from django.db.models import (
    Case,
    DecimalField,
    F,
    IntegerField,
    OuterRef,
    Prefetch,
    Q,
    Sum,
    Subquery,
    Value,
    When,
    Exists,
)
from django.db.models.functions import Coalesce
from django.db.models.deletion import ProtectedError
from permission import IsOwnerorReadonly

from paginator import paginate

from django.core.cache import cache
import hashlib

from .models import (
    ProductModel,
    ProductImageModel,
    CategoryModel,
    AttributeModel,
    AttributeValueModel,
    VariantModel,
    VariantAttributeModel,
    ColorVariantModel, ColorModel,
)
from .serializer import (
    AllProductSerializer,
    ProductListSerializer,
    ProductSerializer,
    ProductCreateSerializer,
    ProductImageSerializer,
    CategorySerializer,
    AttributeSerializer,
    AttributeKeyReadSerializer,
    AttributeValuesReadSerializer,
    AttributeKeySerializer,
    AttributeValueManagementSerializer, ColorSerializer,
)
from .schemas.response import (
    GET_PRODUCTS_RESPONSE,
    GET_PRODUCT_RESPONSE,
    POST_PRODUCT_RESPONSE,
    UPDATE_PRODUCT_RESPONSE,
    DELETE_PRODUCT_RESPONSE,
    GET_PRODUCT_IMAGE_RESPONSE,
    UPDATE_PRODUCT_IMAGE_RESPONSE,
    DELETE_IMAGE_RESPONSE,
    GET_CATEGORIES_RESPONSE,
    GET_CATEGORY_RESPONSE,
    POST_CATEGORY_RESPONSE,
    UPDATE_CATEGORY_RESPONSE,
    DELETE_CATEGORY_RESPONSE,
    GET_ATTRIBUTE_KEYS_RESPONSE,
    GET_ATTRIBUTE_VALUES_RESPONSE,
    POST_ATTRIBUTE_RESPONSE,
    UPDATE_ATTRIBUTE_RESPONSE,
    DELETE_ATTRIBUTE_RESPONSE,
    POST_ATTRIBUTE_VALUE_RESPONSE,
    UPDATE_ATTRIBUTE_VALUE_RESPONSE,
    DELETE_ATTRIBUTE_VALUE_RESPONSE,
    GET_COLOR_RESPONSE
)
from rest_framework.parsers import FormParser, JSONParser
from django.http import JsonResponse
from .parsers import ProductMultipartParser


class AttributeKeyPermission(permissions.BasePermission):
    def has_permission(self, request, view):
        if request.method in permissions.SAFE_METHODS:
            return True
        return bool(
            request.user
            and request.user.is_authenticated
            and request.user.is_superuser
        )


class AttributeValuePermission(permissions.BasePermission):
    def has_permission(self, request, view):
        if not request.user or not request.user.is_authenticated:
            return False
        if request.method == 'POST':
            return bool(request.user.is_superuser or request.user.is_staff)
        return bool(request.user.is_superuser)


class ProductWritePermission(permissions.BasePermission):
    def has_permission(self, request, view):
        if request.method in permissions.SAFE_METHODS:
            return True
        user = request.user
        return bool(
            user
            and user.is_authenticated
            and (user.is_superuser or user.is_staff)
        )


class ProductView(viewsets.ViewSet):
    permission_classes = [ProductWritePermission]
    http_method_names = ['get', 'post', 'patch', 'delete']
    parser_classes = [ProductMultipartParser, FormParser, JSONParser]

    def _annotate_product_sales(
        self,
        queryset,
        *,
        include_list_prices=False,
        include_effective_price=False,
        include_max_price=False,
    ):
        available = VariantModel.objects.filter(
            product_id=OuterRef("pk"), stock__gt=0
        ).annotate(
            effective_price=Case(
                When(discounted_price__isnull=False, then=F("discounted_price")),
                default=F("base_price"),
                output_field=DecimalField(max_digits=15, decimal_places=2),
            )
        )
        total_stock = (
            VariantModel.objects.filter(product_id=OuterRef("pk"))
            .order_by()
            .values("product_id")
            .annotate(total=Sum("stock"))
            .values("total")[:1]
        )
        queryset = queryset.annotate(
            total_stock=Coalesce(
                Subquery(total_stock, output_field=IntegerField()),
                Value(0),
                output_field=IntegerField(),
            ),
        )
        if include_list_prices:
            queryset = queryset.annotate(
                list_base_price=Subquery(
                    available.order_by("effective_price", "pk").values("base_price")[:1],
                    output_field=DecimalField(max_digits=15, decimal_places=2),
                ),
                list_discounted_price=Subquery(
                    available.order_by("effective_price", "pk")
                    .values("discounted_price")[:1],
                    output_field=DecimalField(max_digits=15, decimal_places=2),
                ),
            )

        aliases = {}
        if include_effective_price:
            aliases["list_effective_price"] = Subquery(
                available.order_by("effective_price", "pk")
                .values("effective_price")[:1],
                output_field=DecimalField(max_digits=15, decimal_places=2),
            )
        if include_max_price:
            aliases["max_available_effective_price"] = Subquery(
                available.order_by("-effective_price", "pk")
                .values("effective_price")[:1],
                output_field=DecimalField(max_digits=15, decimal_places=2),
            )
        if aliases:
            queryset = queryset.alias(**aliases)
        return queryset

    def get_list_queryset(
        self, *, include_effective_price=False, include_max_price=False
    ):
        queryset = self._annotate_product_sales(
            ProductModel.objects.select_related("category"),
            include_list_prices=True,
            include_effective_price=include_effective_price,
            include_max_price=include_max_price,
        )
        variants = VariantModel.objects.order_by("pk").prefetch_related(
            Prefetch(
                "attributes",
                queryset=VariantAttributeModel.objects.select_related(
                    "attribute_value__attribute"
                ).order_by("pk"),
            ),
            Prefetch(
                "colors",
                queryset=ColorVariantModel.objects.select_related(
                    "color"
                ).order_by("pk"),
            )
        )
        return queryset.prefetch_related(
            Prefetch(
                "images",
                queryset=ProductImageModel.objects.select_related("product").only(
                    "id", "image", "alt", "product_id", "product__title"
                ).order_by("pk"),
            ),
            Prefetch("variants", queryset=variants),
        ).order_by(
            Case(
                When(
                    is_available=False,
                    then=Value(1)),
                default=Value(0),
                output_field=IntegerField()),
            "-id")

    def get_queryset(self):
        variants = VariantModel.objects.order_by("pk").prefetch_related(
            Prefetch(
                "attributes",
                queryset=VariantAttributeModel.objects.select_related(
                    "attribute_value__attribute"
                ).order_by("pk"),
            ),
            Prefetch(
                "colors",
                queryset=ColorVariantModel.objects.select_related(
                    "color"
                ).order_by("pk"),
            ),
        )
        queryset = self._annotate_product_sales(
            ProductModel.objects.select_related("category")
        )
        return queryset.prefetch_related(
            Prefetch(
                "images",
                queryset=ProductImageModel.objects.select_related("product").only(
                    "id", "image", "alt", "product_id", "product__title"
                ),
            ),
            Prefetch("variants", queryset=variants),
        ).order_by("-id")

    @extend_schema(
        responses=GET_PRODUCTS_RESPONSE,
        description='**برای فیلتر داینامیک**\n\n'
                    ' - **/?key=value&key=value**\n'
                    ' - **/?رنگ=blue&جنس=nakh**\n\n'
                    '**برای مرتب سازی از این عبارات استفاده شده**\n\n'
                    ' - **/?sort=price_asc**\n'
                    ' - **/?sort=price_desc**\n\n'
                    '**نکته! جدیدترین محصول به صورت پیشفرض دیده میشود و نیاز به مرتب سازی ندارد**',
        parameters=[
            OpenApiParameter('search', str, description='**جستجو در نام**'),
            OpenApiParameter('category', str, description='**فیلتر بر اساس دسته‌بندی**'),
            OpenApiParameter('page', str, description='**رفتن به شماره صفحه**'),
            OpenApiParameter('page_size', str, description='**تنظیم کردن سایز صفحه**'),
            OpenApiParameter('min_price', int, description='**حداقل قیمت**'),
            OpenApiParameter('max_price', int, description='**حداکثر قیمت**'),
            OpenApiParameter('sort', str, description='**مرتب سازی بر اساس آپشن ها**'),
        ],
    )
    def list(self, request):
        params = request.query_params

        raw_key = repr((
            request.build_absolute_uri(request.path),
            sorted(params.lists()),
        ))
        cache_key = "product_list:" + hashlib.sha256(raw_key.encode()).hexdigest()

        cache_data = cache.get(cache_key)
        if cache_data is not None:
            return Response(cache_data)

        search = params.get("search")
        category = params.get("category")
        sort = params.get("sort")

        prices = {}
        for name in ("min_price", "max_price"):
            value = params.get(name)
            if not value:
                continue
            try:
                prices[name] = int(value)
            except ValueError:
                raise ValidationError({name: "Must be a non-negative integer."})
            if prices[name] < 0:
                raise ValidationError({name: "Must be a non-negative integer."})

        queryset = self.get_list_queryset(
            include_effective_price="min_price" in prices
                                    or sort in ("price_asc", "price_desc"),
            include_max_price="max_price" in prices,
        )

        # if not request.user.is_superuser:
        #     queryset = queryset.filter(is_available=True)

        if search:
            queryset = queryset.filter(title__icontains=search)

        if category:
            queryset = queryset.filter(
                Q(category__name__iexact=category)
                | Q(category__slug__iexact=category)
            )

        if "min_price" in prices:
            queryset = queryset.filter(list_effective_price__gte=prices["min_price"])

        if "max_price" in prices:
            queryset = queryset.filter(
                max_available_effective_price__lte=prices["max_price"]
            )

        for key, values in params.lists():
            if key in ("page", "page_size", "sort", "search",
                       "min_price", "max_price", "category"):
                continue
            matches = queryset.model._default_manager.filter(
                pk=OuterRef("pk"),
                variants__attributes__attribute_value__attribute__key__iexact=key,
                variants__attributes__attribute_value__value__in=values,
            )
            queryset = queryset.filter(Exists(matches))

        if sort == "price_asc":
            queryset = queryset.order_by(
                F("list_effective_price").asc(nulls_last=True), "id"
            )
        elif sort == "price_desc":
            queryset = queryset.order_by(
                F("list_effective_price").desc(nulls_last=True), "-id"
            )
        elif not queryset.ordered:
            queryset = queryset.order_by("id")

        paginator = paginate()
        page = paginator.paginate_queryset(queryset, request)
        serializer = ProductListSerializer(
            page, many=True, context={"request": request}
        )
        result = paginator.get_paginated_response(serializer.data)

        cache.set(cache_key, result.data, timeout=settings.CACHE_FOR_USERS)
        return result

    @extend_schema(responses=GET_PRODUCT_RESPONSE)
    def retrieve(self, request, pk=None):
        instance = self.get_queryset().filter(pk=pk).first()

        if not instance:
            raise NotFound('Product Not Found.')

        return Response(
            AllProductSerializer(instance, context={'request': request}).data,
            status=status.HTTP_200_OK,
        )

    @extend_schema(request=ProductCreateSerializer, responses=POST_PRODUCT_RESPONSE)
    def create(self, request):
        serializer = ProductCreateSerializer(
            data=request.data, context={'request': request}
        )
        serializer.is_valid(raise_exception=True)
        product = serializer.save()
        product = self.get_queryset().get(pk=product.pk)

        return Response(
            AllProductSerializer(product, context={'request': request}).data,
            status=status.HTTP_201_CREATED,
        )

    @extend_schema(request=ProductSerializer, responses=UPDATE_PRODUCT_RESPONSE)
    def partial_update(self, request, pk=None):
        product = self.get_queryset().filter(pk=pk).first()

        if not product:
            raise NotFound('Product Not Found.')

        serializer = ProductSerializer(
            product,
            data=request.data,
            partial=True,
            context={'request': request},
        )
        serializer.is_valid(raise_exception=True)
        product = serializer.save()
        product = self.get_queryset().get(pk=product.pk)

        return Response(
            AllProductSerializer(product, context={'request': request}).data,
            status=status.HTTP_200_OK,
        )

    @extend_schema(responses=DELETE_PRODUCT_RESPONSE)
    def destroy(self, request, pk=None):
        product = self.get_queryset().filter(pk=pk).first()

        if not product:
            raise NotFound('Product Not Found.')

        product.delete()
        return Response({'message': 'Product was deleted.'}, status=status.HTTP_204_NO_CONTENT)


class ProductImageView(viewsets.ViewSet):
    permission_classes = [IsOwnerorReadonly]
    http_method_names = ['get', 'patch', 'delete']

    def get_queryset(self):
        return ProductImageModel.objects.select_related('product').all()

    @extend_schema(responses=GET_PRODUCT_IMAGE_RESPONSE)
    def retrieve(self, request, pk=None):
        image = self.get_queryset().filter(pk=pk).first()

        if not image:
            raise NotFound('Image Not Found.')

        return Response(
            ProductImageSerializer(image, context={'request': request}).data,
            status=status.HTTP_200_OK,
        )

    @extend_schema(request=ProductImageSerializer, responses=UPDATE_PRODUCT_IMAGE_RESPONSE)
    def partial_update(self, request, pk=None):
        image = self.get_queryset().filter(pk=pk).first()

        if not image:
            raise NotFound('Image Not Found.')

        serializer = ProductImageSerializer(
            image,
            data=request.data,
            partial=True,
            context={'request': request},
        )
        serializer.is_valid(raise_exception=True)
        image = serializer.save()

        return Response(
            ProductImageSerializer(image, context={'request': request}).data,
            status=status.HTTP_200_OK,
        )

    @extend_schema(responses=DELETE_IMAGE_RESPONSE)
    def destroy(self, request, pk=None):
        image = self.get_queryset().filter(pk=pk).first()

        if not image:
            raise NotFound('Image Not Found.')

        image.delete()
        return Response({'message': 'Image was deleted.'}, status=status.HTTP_204_NO_CONTENT)


class CategoryView(viewsets.ViewSet):
    permission_classes = [IsOwnerorReadonly]
    http_method_names = ['get', 'post', 'patch', 'delete']

    def get_queryset(self):
        return CategoryModel.objects.all().order_by('-id')

    @extend_schema(responses=GET_CATEGORIES_RESPONSE)
    def list(self, request):
        paginator = paginate()
        page = paginator.paginate_queryset(self.get_queryset(), request)
        serializer = CategorySerializer(page, many=True)
        return paginator.get_paginated_response(serializer.data)

    @extend_schema(responses=GET_CATEGORY_RESPONSE)
    def retrieve(self, request, pk=None):
        category = self.get_queryset().filter(pk=pk).first()

        if not category:
            raise NotFound('Category Not Found.')

        return Response(CategorySerializer(category).data, status=status.HTTP_200_OK)

    @extend_schema(request=CategorySerializer, responses=POST_CATEGORY_RESPONSE)
    def create(self, request):
        serializer = CategorySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        category = serializer.save()

        return Response(CategorySerializer(category).data, status=status.HTTP_201_CREATED)

    @extend_schema(request=CategorySerializer, responses=UPDATE_CATEGORY_RESPONSE)
    def partial_update(self, request, pk=None):
        category = self.get_queryset().filter(pk=pk).first()

        if not category:
            raise NotFound('Category Not Found.')

        serializer = CategorySerializer(category, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        category = serializer.save()

        return Response(CategorySerializer(category).data, status=status.HTTP_200_OK)

    @extend_schema(responses=DELETE_CATEGORY_RESPONSE)
    def destroy(self, request, pk=None):
        category = self.get_queryset().filter(pk=pk).first()

        if not category:
            raise NotFound('Category Not Found.')

        try:
            category.delete()
        except ProtectedError:
            raise ValidationError(
                {'category': 'Cannot delete a category that contains products.'}
            )
        return Response({'message': 'Category was deleted.'}, status=status.HTTP_204_NO_CONTENT)


class AttributeKeyListView(APIView):
    permission_classes = [IsOwnerorReadonly]

    @extend_schema(responses=GET_ATTRIBUTE_KEYS_RESPONSE)
    def get(self, request):
        attributes = AttributeModel.objects.order_by("key", "pk")
        return Response(
            AttributeKeyReadSerializer(attributes, many=True).data,
            status=status.HTTP_200_OK,
        )


class AttributeValuesView(APIView):
    permission_classes = [IsOwnerorReadonly]

    @extend_schema(
        tags=["attributes"],
        parameters=[OpenApiParameter("page",int,description="رفتن به شماره صفحه"),
                    OpenApiParameter("page_size",int,description="تنظیم کردن سایز صفحه"),],
        responses={
            200: AttributeValuesReadSerializer,
            400: GET_ATTRIBUTE_VALUES_RESPONSE[400],
            404: GET_ATTRIBUTE_VALUES_RESPONSE[404],
        },
    )
    def get(self, request):
        attributes = AttributeModel.objects.all().prefetch_related(
            Prefetch(
                "values",
                queryset=AttributeValueModel.objects.order_by("value", "pk").only(
                    "value", "label", "attribute_id"
                ),
            )
        )
        file = [
            {
                "key": attribute.key,
                "label": attribute.label or attribute.key,
                "values": [
                    {
                        "value": value.value,
                        "label": value.label or value.value,

                    }
                    for value in attribute.values.all()
                ]
            }
            for attribute in attributes
        ]
        paginator = paginate()
        paginated_file = paginator.paginate_queryset(file, request)
        return paginator.get_paginated_response(paginated_file)


class AttributeKeyView(viewsets.ViewSet):
    permission_classes = [AttributeKeyPermission]
    http_method_names = ['post', 'patch', 'delete']

    def get_queryset(self):
        return AttributeModel.objects.all()

    @extend_schema(request=AttributeKeySerializer, responses=POST_ATTRIBUTE_RESPONSE)
    def create(self, request):
        serializer = AttributeKeySerializer(
            data=request.data,
            context={'request': request},
        )
        serializer.is_valid(raise_exception=True)
        attribute = serializer.save()
        return Response(
            AttributeSerializer(attribute).data,
            status=status.HTTP_201_CREATED,
        )

    @extend_schema(request=AttributeKeySerializer, responses=UPDATE_ATTRIBUTE_RESPONSE)
    def partial_update(self, request, pk=None):
        attribute = self.get_queryset().filter(pk=pk).first()
        if not attribute:
            raise NotFound('Attribute Not Found.')
        serializer = AttributeKeySerializer(
            attribute,
            data=request.data,
            partial=True,
            context={'request': request},
        )
        serializer.is_valid(raise_exception=True)
        attribute = serializer.save()
        return Response(
            AttributeSerializer(attribute).data,
            status=status.HTTP_200_OK,
        )

    @extend_schema(responses=DELETE_ATTRIBUTE_RESPONSE)
    def destroy(self, request, pk=None):
        attribute = self.get_queryset().filter(pk=pk).first()
        if not attribute:
            raise NotFound('Attribute Not Found.')
        try:
            attribute.delete()
        except ProtectedError:
            raise ValidationError(
                {'attribute': 'Cannot delete an attribute that is assigned to products or variants.'}
            )
        return Response(
            {'message': 'Attribute was deleted.'},
            status=status.HTTP_204_NO_CONTENT,
        )

class AttributeValueView(viewsets.ViewSet):
    permission_classes = [AttributeValuePermission]
    http_method_names = ['post', 'patch', 'delete']

    @extend_schema(request=AttributeValueManagementSerializer, responses=POST_ATTRIBUTE_VALUE_RESPONSE)
    def create(self, request):
        serializer = AttributeValueManagementSerializer(
            data=request.data,
            context={'request': request},
        )
        serializer.is_valid(raise_exception=True)
        value = serializer.save()
        return Response(
            AttributeValueManagementSerializer(value).data,
            status=status.HTTP_201_CREATED,
        )

    @extend_schema(request=AttributeValueManagementSerializer, responses=UPDATE_ATTRIBUTE_VALUE_RESPONSE)
    def partial_update(self, request, pk=None):
        value = AttributeValueModel.objects.select_related('attribute').filter(pk=pk).first()
        if not value:
            raise NotFound('Attribute value Not Found.')
        serializer = AttributeValueManagementSerializer(
            value,
            data=request.data,
            partial=True,
            context={'request': request},
        )
        serializer.is_valid(raise_exception=True)
        value = serializer.save()
        return Response(
            AttributeValueManagementSerializer(value).data,
            status=status.HTTP_200_OK,
        )

    @extend_schema(responses=DELETE_ATTRIBUTE_VALUE_RESPONSE)
    def destroy(self, request, pk=None):
        value = AttributeValueModel.objects.filter(pk=pk).first()
        if not value:
            raise NotFound('Attribute value Not Found.')
        try:
            value.delete()
        except ProtectedError:
            raise ValidationError(
                {'value': 'Cannot delete an attribute value that is assigned to a product or variant.'}
            )
        return Response(
            {'message': 'Attribute value was deleted.'},
            status=status.HTTP_204_NO_CONTENT,
        )

class ColorView(viewsets.ViewSet):
    http_method_names = ['get']
    def get_queryset(self):
        return ColorModel.objects.all()
    @extend_schema(tags=["color"],responses=GET_COLOR_RESPONSE)
    def list(self, request):
        queryset = self.get_queryset()
        serializer = ColorSerializer(queryset, many=True)
        return Response(serializer.data)
