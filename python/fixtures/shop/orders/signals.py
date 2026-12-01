from orders.models import Order


def log_order(order: Order) -> None:
    print("order", order.pk)
