from django.views import View
from django.views.generic import ListView

from orders.models import Order
from orders.payments import CardGateway
from orders.services import place_order


class OrderCheckout(View):
    def post(self, request):
        order = place_order(CardGateway(), request.user.pk, 1200)
        return order


class OrderList(ListView):
    def get_queryset(self):
        return Order.objects.filter(status="open")
