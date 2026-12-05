import pytest
from django.urls import reverse

from catalog.models import ProductVariant
from operations.models import ProductEvent
from sales import services
from sales.models import Cart, CartItem

pytestmark = pytest.mark.django_db


def _variant(catalog):
    return ProductVariant.objects.get(sku="P1-STD")


def _events(kind):
    return list(ProductEvent.objects.filter(kind=kind).order_by("id"))


def _add(client, catalog, quantity):
    return client.post(reverse("cart_add"), {"variant": _variant(catalog).id, "quantity": quantity})


def test_add_to_cart_records_an_event(client, catalog):
    _add(client, catalog, 2)
    (event,) = _events("ADD_TO_CART")
    assert event.quantity == 2
    assert event.variant == _variant(catalog) and event.product == _variant(catalog).product
    assert event.session_id == client.session["analytics_sid"]
    assert (event.device, event.is_test_data, event.test_batch) == ("desktop", False, None)


def test_lowering_quantity_records_a_removal(client, catalog):
    _add(client, catalog, 3)
    item = CartItem.objects.get()
    client.post(reverse("cart_update"), {"item": item.id, "quantity": 1})
    assert [e.quantity for e in _events("ADD_TO_CART")] == [3]
    assert [e.quantity for e in _events("REMOVE_FROM_CART")] == [2]


def test_zero_quantity_removes_the_line_and_records_it(client, catalog):
    _add(client, catalog, 2)
    client.post(reverse("cart_update"), {"item": CartItem.objects.get().id, "quantity": 0})
    assert not CartItem.objects.exists()
    (event,) = _events("REMOVE_FROM_CART")
    assert event.quantity == 2


def test_remove_button_records_a_removal(client, catalog):
    _add(client, catalog, 1)
    client.post(reverse("cart_remove", args=[CartItem.objects.get().id]))
    assert len(_events("REMOVE_FROM_CART")) == 1


def test_login_merge_does_not_record_phantom_adds(client, catalog, customer):
    _add(client, catalog, 1)
    client.force_login(customer)
    assert Cart.objects.get(customer=customer, active=True).items.count() == 1  # the merge really ran
    assert len(_events("ADD_TO_CART")) == 1


def test_no_request_means_no_event(catalog, customer):
    services.add_to_cart(Cart.objects.create(customer=customer), _variant(catalog), 1)
    assert ProductEvent.objects.count() == 0


def test_api_remove_item_records_a_removal(client, catalog, customer):
    client.force_login(customer)
    cart = Cart.objects.create(customer=customer)
    services.add_to_cart(cart, _variant(catalog), 2)  # no request context, so no event here
    response = client.post(f"/api/sales/carts/{cart.id}/remove_item/", {"variant": _variant(catalog).id})
    assert response.status_code == 200 and not cart.items.exists()
    (event,) = _events("REMOVE_FROM_CART")
    assert event.quantity == 2