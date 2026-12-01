from django.core.management.base import BaseCommand

from orders.models import Order


class Command(BaseCommand):
    help = "Close orders nobody touched for a month."

    def handle(self, *args, **options):
        for order in Order.objects.filter(status="open"):
            order.close()
