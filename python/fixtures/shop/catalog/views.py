from django.shortcuts import get_object_or_404
from django.views.decorators.http import require_http_methods

from catalog.models import Product


@require_http_methods(["GET"])
def product_detail(request, slug):
    """One product, by its slug."""
    return get_object_or_404(Product, slug=slug)
