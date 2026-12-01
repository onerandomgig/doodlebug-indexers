from celery import shared_task

from orders.models import Order


@shared_task
def send_receipt(order_id: int) -> None:
    """Mail the receipt for an order."""
    order = Order.objects.get(pk=order_id)
    print("receipt", order.pk)


@shared_task(name="orders.tasks.expire_carts")
def expire_carts() -> int:
    return Order.objects.filter(status="cart").delete()[0]
