from rest_framework import viewsets
from rest_framework.decorators import action

from orders.models import Order


class OrderViewSet(viewsets.ModelViewSet):
    def get_queryset(self):
        return Order.objects.all()

    @action(detail=True, methods=["post"])
    def close(self, request, pk=None):
        order = Order.objects.get(pk=pk)
        order.close()
        return order


class CustomerViewSet(viewsets.ReadOnlyModelViewSet):
    lookup_field = "email"
