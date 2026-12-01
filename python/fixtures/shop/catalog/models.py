from django.db import models


class TimeStamped(models.Model):
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        abstract = True


class Product(TimeStamped):
    slug = models.SlugField(unique=True)
    price_cents = models.IntegerField()
