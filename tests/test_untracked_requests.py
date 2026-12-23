"""API, webhook and static calls without a session cookie must not open a session just for analytics."""
import base64

import pytest
from django.contrib.sessions.models import Session
from django.test import Client
from django.urls import reverse

from catalog.models import ProductVariant
from operations.models import ProductEvent
from sales.models import Order

pytestmark = pytest.mark.django_db

SHIPPING = {"shipping_name": "Guest Buyer", "contact_email": "guest@example.test", "shipping_address": "Calle 1",
            "shipping_city": "Madrid", "shipping_postal_code": "28001", "shipping_country": "Spain"}
PENDING_CARD = {"holder": "Guest Buyer", "number": "4000000000000077", "expiry": "12/39", "cvc": "123"}


def _basic(username, password):
    return "Basic " + base64.b64encode(f"{username}:{password}".encode()).decode()


def test_basic_auth_api_call_opens_no_session(client, catalog, customer):
    response = client.get("/api/sales/carts/", HTTP_AUTHORIZATION=_basic("alice", "S3cret-pass"))
    assert response.status_code == 200
    assert Session.objects.count() == 0
    assert "sessionid" not in response.cookies


def test_webhook_opens_no_session_but_still_completes_the_chain(client, catalog, settings):
    settings.PAYMENT_WEBHOOK_SECRET = "s3cret"
    variant = ProductVariant.objects.get(sku="P1-STD")
    client.post(reverse("cart_add"), {"variant": variant.id, "quantity": 1})
    client.post(reverse("checkout"), SHIPPING)
    order = Order.objects.get()
    client.post(reverse("order_pay", args=[order.id]), PENDING_CARD)
    payment = order.payments.get()
    assert payment.status == "PENDING"

    sessions_before = Session.objects.count()
    gateway = Client()  # the payment provider: no cookies
    response = gateway.post(reverse("payment_webhook", args=["simulated"]),
                            {"reference": payment.reference, "status": "SUCCEEDED"},
                            content_type="application/json", HTTP_X_WEBHOOK_SECRET="s3cret")
    assert response.status_code == 200
    assert Session.objects.count() == sessions_before
    (event,) = ProductEvent.objects.filter(kind="PURCHASE_COMPLETED")
    assert event.session_id == order.session_id != ""
