"""Instrumentation must never break the page: a corrupted tracking context only costs the events."""
import pytest
from django.urls import reverse

from catalog.models import ProductVariant
from operations.models import ProductEvent
from sales.models import Order

pytestmark = pytest.mark.django_db

SHIPPING = {"shipping_name": "Guest Buyer", "contact_email": "guest@example.test", "shipping_address": "Calle 1",
            "shipping_city": "Madrid", "shipping_postal_code": "28001", "shipping_country": "Spain"}


def _break_attribution(client):
    """Simulate a session written by an older/newer version of the tracking code."""
    session = client.session
    session["analytics_attr"] = {"unexpected": "format"}
    session.save()


def test_broken_attribution_does_not_break_browsing_cart_or_checkout(client, catalog, caplog):
    _break_attribution(client)
    variant = ProductVariant.objects.get(sku="P1-STD")

    assert client.get(reverse("product_detail", args=[variant.product.slug])).status_code == 200
    assert client.post(reverse("cart_add"), {"variant": variant.id, "quantity": 1}).status_code == 302
    assert client.post(reverse("checkout"), SHIPPING).status_code == 302

    order = Order.objects.get()
    assert order.session_id == ""  # no tracking columns, so no order events either
    assert ProductEvent.objects.count() == 0
    assert "Could not record" in caplog.text
    assert "Could not read tracking fields for the order" in caplog.text