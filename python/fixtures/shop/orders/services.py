from django.db import connection, transaction

from orders.models import Customer, Order
from orders.payments import PaymentGateway
from orders.tasks import send_receipt


def place_order(gateway: PaymentGateway, customer_id: int, cents: int) -> Order:
    """Place an order and charge for it."""
    customer = Customer.objects.get(pk=customer_id)
    order = Order.objects.create(customer=customer)
    gateway.charge(order.pk, cents)
    transaction.on_commit(lambda: send_receipt.delay(order.pk))
    return order


def rename_customer(customer_id, name):
    with connection.cursor() as cursor:
        cursor.execute("UPDATE orders_customer SET name = %s WHERE id = %s", [name, customer_id])


def open_orders(customer):
    # `customer` has no type: the call on it stays a named external.
    return customer.orders_waiting()
