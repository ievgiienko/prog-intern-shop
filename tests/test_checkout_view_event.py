"""CHECKOUT_VIEWED marks the checkout form being opened: once per cart, before the order exists."""
from decimal import Decimal
from unittest import mock

import pytest
from django.urls import reverse

from catalog.models import ProductVariant
from operations.models import ProductEvent
from sales.models import Order

pytestmark = pytest.mark.django_db

SHIPPING = {"shipping_name": "Guest Buyer", "contact_email": "guest@example.test", "shipping_address": "Calle 1",
            "shipping_city": "Madrid", "shipping_postal_code": "28001", "shipping_country": "Spain"}


def _add(client, quantity=1):
    variant = ProductVariant.objects.get(sku="P1-STD")
    client.post(reverse("cart_add"), {"variant": variant.id, "quantity": quantity})


def _viewed():
    return list(ProductEvent.objects.filter(kind="CHECKOUT_VIEWED"))


def test_opening_checkout_records_a_view_with_the_cart_value(client, catalog):
    _add(client, 2)
    assert client.get(reverse("checkout")).status_code == 200
    (event,) = _viewed()
    assert event.value == Decimal("119.80")  # 2 x 59.90
    assert event.session_id == client.session["analytics_sid"]
    assert (event.is_test_data, event.test_batch) == (False, None)


def test_reloading_checkout_does_not_duplicate_the_view(client, catalog):
    _add(client)
    client.get(reverse("checkout"))
    client.get(reverse("checkout"))
    assert len(_viewed()) == 1


def test_empty_cart_records_no_view(client, catalog):
    assert client.get(reverse("checkout")).status_code == 302
    assert _viewed() == []


def test_invalid_submit_is_not_a_view(client, catalog):
    _add(client)
    client.post(reverse("checkout"), {})
    assert _viewed() == []


def test_a_new_cart_after_an_order_gets_its_own_view(client, catalog):
    _add(client)
    client.get(reverse("checkout"))
    client.post(reverse("checkout"), SHIPPING)
    _add(client)
    client.get(reverse("checkout"))
    assert len(_viewed()) == 2


def test_failed_write_is_retried_on_the_next_open(client, catalog):
    _add(client)
    with mock.patch("operations.events.ProductEvent.objects.create", side_effect=RuntimeError("db down")):
        assert client.get(reverse("checkout")).status_code == 200
    client.get(reverse("checkout"))
    assert len(_viewed()) == 1


def test_view_comes_before_checkout_started_in_the_same_session(client, catalog):
    _add(client)
    client.get(reverse("checkout"))
    client.post(reverse("checkout"), SHIPPING)
    sid = client.session["analytics_sid"]
    kinds = list(ProductEvent.objects.filter(session_id=sid).order_by("id").values_list("kind", flat=True))
    assert kinds.index("CHECKOUT_VIEWED") < kinds.index("CHECKOUT_STARTED")
    assert Order.objects.get().session_id == sid