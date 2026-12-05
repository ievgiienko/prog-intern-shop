from unittest import mock

import pytest
from django.urls import reverse

from catalog.models import ProductVariant
from operations.models import ProductEvent
from sales import services
from sales.models import Cart, Order
from sales.payments import OutcomeGateway

pytestmark = pytest.mark.django_db

CARD = {"holder": "Guest Buyer", "number": "4242424242424242", "expiry": "12/39", "cvc": "123"}
SHIPPING = {"shipping_name": "Guest Buyer", "contact_email": "guest@example.test", "shipping_address": "Calle 1",
            "shipping_city": "Madrid", "shipping_postal_code": "28001", "shipping_country": "Spain"}
CHAIN = ["SESSION_STARTED", "ADD_TO_CART", "CHECKOUT_STARTED", "PAYMENT_SUBMITTED", "PURCHASE_COMPLETED"]
UNPAID_CHAIN = CHAIN[:-1]  # everything up to a payment attempt that did not succeed


def _variant():
    return ProductVariant.objects.get(sku="P1-STD")


def _kinds(session_id):
    return list(ProductEvent.objects.filter(session_id=session_id).order_by("id").values_list("kind", flat=True))


def _checkout(client, landing="/"):
    client.get(landing)
    client.post(reverse("cart_add"), {"variant": _variant().id, "quantity": 2})
    client.post(reverse("checkout"), SHIPPING)
    return Order.objects.get()


def _buy(client, landing="/"):
    order = _checkout(client, landing)
    client.post(reverse("order_pay", args=[order.id]), CARD)
    order.refresh_from_db()
    return order


def _offline_order(customer):
    cart = Cart.objects.create(customer=customer)
    services.add_to_cart(cart, _variant(), 1)
    return services.checkout(cart, shipping=SHIPPING)


def test_purchase_through_the_storefront_leaves_the_full_chain(client, catalog):
    order = _buy(client)
    assert order.status == "PAID"
    assert order.session_id == client.session["analytics_sid"]
    assert _kinds(order.session_id) == CHAIN
    events = ProductEvent.objects.filter(session_id=order.session_id)
    assert {e.is_test_data for e in events} == {False}
    assert Order.objects.filter(session_id__in=events.values("session_id")).get() == order  # the analytics join
    purchase = events.get(kind="PURCHASE_COMPLETED")
    assert purchase.value == order.total and purchase.customer_id == order.customer_id


def test_order_and_events_share_the_attribution(client, catalog):
    order = _buy(client, "/?utm_source=google&utm_medium=cpc&utm_campaign=spring")
    assert (order.utm_source, order.utm_medium, order.utm_campaign) == ("google", "cpc", "spring")
    assert order.channel_group == "Paid Search" and order.device == "desktop"
    for event in ProductEvent.objects.filter(session_id=order.session_id):
        assert (event.source, event.channel_group, event.device) == ("google", "Paid Search", "desktop")


def test_declined_payment_is_submitted_but_not_completed(client, catalog):
    order = _checkout(client)
    services.charge(order, card={}, gateway=OutcomeGateway(False))
    assert _kinds(order.session_id) == UNPAID_CHAIN


def test_settlement_without_a_request_still_joins_the_session(client, catalog):
    order = _checkout(client)
    services.pay(order, True)  # what a webhook or a job does: no request, no cookies
    assert _kinds(order.session_id) == CHAIN


def test_order_created_outside_a_request_leaves_no_events(catalog, customer):
    order = _offline_order(customer)
    services.pay(order, True)
    assert order.session_id == "" and ProductEvent.objects.count() == 0


def test_generated_orders_never_create_real_events(catalog, customer):
    order = _offline_order(customer)
    Order.objects.filter(pk=order.pk).update(is_test_data=True, session_id="generated-session")
    order.refresh_from_db()
    services.pay(order, True)
    assert ProductEvent.objects.count() == 0


def test_failing_event_write_does_not_break_the_purchase(client, catalog):
    with mock.patch("operations.events.ProductEvent.objects.create", side_effect=RuntimeError("db down")):
        assert client.post(reverse("cart_add"), {"variant": _variant().id, "quantity": 1}).status_code == 302
        assert client.post(reverse("checkout"), SHIPPING).status_code == 302
        order = Order.objects.get()
        client.post(reverse("order_pay", args=[order.id]), CARD)
    order.refresh_from_db()
    assert order.status == "PAID"
    assert ProductEvent.objects.count() == 0