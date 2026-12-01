from django.urls import include, path, re_path
from rest_framework.routers import DefaultRouter

from orders.api import CustomerViewSet, OrderViewSet
from orders.views import OrderCheckout, OrderList

router = DefaultRouter()
router.register("api/orders", OrderViewSet, basename="order")
router.register("api/customers", CustomerViewSet)

urlpatterns = [
    path("checkout/", OrderCheckout.as_view()),
    re_path(r"^list/(?P<page>\d+)/$", OrderList.as_view()),
    path("", include(router.urls)),
]
