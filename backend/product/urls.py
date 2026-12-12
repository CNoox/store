from django.urls import path
from .views import (
    ProductView,
    ProductImageView,
    CategoryView,
    AttributeKeyView,
    AttributeValueView,
    AttributeValuesView,
    ColorView,
)

app_name = 'product'
urlpatterns = [
    path('', ProductView.as_view({'get': 'list','post': 'create'}), name='test'),
    path('<int:pk>/', ProductView.as_view({'patch': 'partial_update','get': 'retrieve','delete': 'destroy'})),
    path('image/<int:pk>/', ProductImageView.as_view({'delete': 'destroy','get': 'retrieve','patch':'partial_update'})),
    path('category/', CategoryView.as_view({'get': 'list','post': 'create'})),
    path('category/<int:pk>/', CategoryView.as_view({'delete': 'destroy','get': 'retrieve','patch':'partial_update'})),
    # path('types/', AttributeKeyView.as_view({'post': 'create'}),),
    path('types/<int:pk>/', AttributeKeyView.as_view({
        'patch': 'partial_update',
        'delete': 'destroy',
    })),
    path('types/', AttributeValuesView.as_view(),name='attribute-values'),
    path('types/values/', AttributeValueView.as_view({'post': 'create'})),
    path('types/values/<int:pk>/', AttributeValueView.as_view({
        'patch': 'partial_update',
        'delete': 'destroy',
    })),
    path('color/', ColorView.as_view({'get': 'list'})),
]