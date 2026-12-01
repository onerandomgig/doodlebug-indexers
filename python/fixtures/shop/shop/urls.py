from django.urls import include, path

from catalog import views as catalog_views

urlpatterns = [
    path("orders/", include("orders.urls")),
    path("products/<slug:slug>/", catalog_views.product_detail, name="product-detail"),
]
