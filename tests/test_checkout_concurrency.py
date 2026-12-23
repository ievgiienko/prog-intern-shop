"""Concurrent checkouts of the last units. Needs PostgreSQL: on SQLite select_for_update() does nothing."""
import threading
from unittest import mock

import pytest
from django.contrib.auth.models import User
from django.db import connection
from django.db.models import Sum
from rest_framework.exceptions import ValidationError

from catalog.models import Brand, Category, Product, ProductVariant
from operations.models import Inventory, Warehouse
from sales import services
from sales.models import Cart, Order, OrderItem

pytestmark = [
    pytest.mark.postgres,
    pytest.mark.django_db(transaction=True),  # threads use their own connections, so data must be committed
    pytest.mark.skipif(connection.vendor != "postgresql", reason="needs PostgreSQL row locks"),
]

SHIPPING = {"shipping_name": "Buyer", "shipping_address": "Calle 1", "shipping_city": "Madrid",
            "shipping_postal_code": "28001", "shipping_country": "Spain"}
WAIT = 3  # seconds a thread waits for the others at a rendezvous before going on alone


def _variant(sku, stock):
    """A coffee with the given units per warehouse code, e.g. {"MAD": 1, "VAL": 1}."""
    category, _ = Category.objects.get_or_create(slug="coffee", defaults={"name": "Coffee"})
    brand, _ = Brand.objects.get_or_create(slug="roastery", defaults={"name": "Roastery"})
    product = Product.objects.create(sku=sku, name=f"Coffee {sku}", slug=sku.lower(), category=category, brand=brand,
                                     purchase_cost=5, sale_price="12.00", status="ACTIVE", active=True, tax_rate=10)
    variant = ProductVariant.objects.create(product=product, sku=f"{sku}-250G", name="250 g")
    for code, units in stock.items():
        warehouse, _ = Warehouse.objects.get_or_create(code=code, defaults={"name": code, "city": code})
        Inventory.objects.create(variant=variant, warehouse=warehouse, physical=units)
    return variant


def _cart(n, *lines):
    user = User.objects.create_user(f"buyer{n}", f"buyer{n}@example.test", "S3cret-pass")
    cart = Cart.objects.create(customer=user)
    for variant, quantity in lines:
        cart.items.create(variant=variant, quantity=quantity)
    return cart


def _rendezvous(parties):
    """A meeting point for the threads. Gives up after WAIT seconds instead of hanging,
    because once checkout is fixed the other threads are (correctly) blocked on a lock and never arrive."""
    barrier = threading.Barrier(parties)

    def wait():
        try:
            barrier.wait(timeout=WAIT)
        except threading.BrokenBarrierError:
            pass
    return wait


def _checkout_all(carts):
    """Check out every cart in its own thread, all at once. Each result is "ok", "rejected" or the exception."""
    start = _rendezvous(len(carts))
    results = [None] * len(carts)

    def run(i, cart):
        try:
            start()
            services.checkout(cart, shipping=SHIPPING)
            results[i] = "ok"
        except ValidationError:
            results[i] = "rejected"
        except Exception as exc:  # deadlock, integrity error...: exactly what we are looking for
            results[i] = exc
        finally:
            connection.close()  # each thread opened its own connection

    threads = [threading.Thread(target=run, args=(i, cart)) for i, cart in enumerate(carts)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    return results


def _assert_stock_consistent():
    """Stock never negative, and every reserved unit belongs to an order that exists (no half-reserved orders)."""
    for row in Inventory.objects.all():
        assert 0 <= row.reserved <= row.physical, row
    reserved = Inventory.objects.aggregate(total=Sum("reserved"))["total"] or 0
    ordered = OrderItem.objects.aggregate(total=Sum("quantity"))["total"] or 0
    assert reserved == ordered


def test_last_units_go_to_exactly_as_many_buyers_as_there_are_units():
    variant = _variant("LAST", {"MAD": 2})
    carts = [_cart(n, (variant, 1)) for n in range(6)]

    results = _checkout_all(carts)

    assert results.count("ok") == 2 and results.count("rejected") == 4, results
    assert Order.objects.count() == 2
    _assert_stock_consistent()


def test_a_stale_plan_does_not_lose_a_sale_another_warehouse_can_fill():
    variant = _variant("SPLIT", {"MAD": 1, "VAL": 1})
    carts = [_cart(n, (variant, 1)) for n in range(2)]
    real_allocate = services.allocate
    meet = _rendezvous(2)

    def allocate_then_meet(items):
        plan = real_allocate(items)
        meet()  # both buyers hold a plan before either of them reserves
        return plan

    with mock.patch("sales.services.allocate", side_effect=allocate_then_meet):
        results = _checkout_all(carts)

    assert results == ["ok", "ok"], results
    _assert_stock_consistent()


def test_carts_with_the_same_items_in_opposite_order_do_not_deadlock():
    beans_x = _variant("BEANX", {"MAD": 5})
    beans_y = _variant("BEANY", {"MAD": 5})
    carts = [_cart(0, (beans_x, 1), (beans_y, 1)), _cart(1, (beans_y, 1), (beans_x, 1))]
    real_reserve = services.reserve
    meet = _rendezvous(2)
    seen = threading.local()

    def reserve_then_meet(*args, **kwargs):
        row = real_reserve(*args, **kwargs)
        if not getattr(seen, "first_done", False):
            seen.first_done = True
            meet()  # each buyer holds the lock on its first row before asking for the second
        return row

    with mock.patch("sales.services.reserve", side_effect=reserve_then_meet):
        results = _checkout_all(carts)

    assert results == ["ok", "ok"], results
    _assert_stock_consistent()