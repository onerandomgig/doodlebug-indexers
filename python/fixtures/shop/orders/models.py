from django.db import models

from catalog.models import Product, TimeStamped


class Customer(TimeStamped):
    email = models.EmailField(unique=True)
    name = models.CharField(max_length=200, null=True)


class Order(TimeStamped):
    """An order a customer placed."""

    customer = models.ForeignKey(Customer, on_delete=models.CASCADE, related_name="orders")
    status = models.CharField(max_length=20, default="open")
    products = models.ManyToManyField(Product)

    class Meta:
        db_table = "shop_orders"

    def close(self) -> None:
        self.status = "closed"
        self.save()
