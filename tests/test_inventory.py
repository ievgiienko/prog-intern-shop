import pytest
from catalog.models import Brand,Category,Product,ProductVariant
from operations.models import Warehouse,Inventory,InventoryMovement
from operations.services import reserve,release,ship
from rest_framework.exceptions import ValidationError

@pytest.fixture
def stock(db):
    c=Category.objects.create(name="Electronics",slug="electronics"); b=Brand.objects.create(name="Acme",slug="acme"); p=Product.objects.create(sku="P1",name="Phone",slug="phone",category=c,brand=b,purchase_cost=100,sale_price=200); v=ProductVariant.objects.create(product=p,sku="P1-B",name="Black"); w=Warehouse.objects.create(name="Madrid",code="MAD",city="Madrid"); return Inventory.objects.create(variant=v,warehouse=w,physical=10)

def test_reserve_release_and_ship_are_traceable(stock):
    reserve(stock.variant_id,stock.warehouse_id,4,"TEST","1"); stock.refresh_from_db(); assert stock.available==6
    release(stock.variant_id,stock.warehouse_id,1,"TEST","1"); ship(stock.variant_id,stock.warehouse_id,3,"TEST","1"); stock.refresh_from_db(); assert (stock.physical,stock.reserved)==(7,0); assert InventoryMovement.objects.count()==3

def test_cannot_oversell(stock):
    with pytest.raises(ValidationError): reserve(stock.variant_id,stock.warehouse_id,11,"TEST","1")

def test_cancel_and_ship_touch_stock_in_checkout_lock_order(catalog, customer):
    from unittest import mock
    from sales import services
    from sales.models import Cart

    x = ProductVariant.objects.get(sku="P1-STD")
    y = ProductVariant.objects.get(sku="P3-STD")
    first, second = sorted([x, y], key=lambda v: v.id)

    def order_with_lines_reversed():
        cart = Cart.objects.create(customer=customer)
        cart.items.create(variant=second, quantity=1)  # added first, so it comes first in the order's lines
        cart.items.create(variant=first, quantity=1)
        return services.checkout(cart)

    def touched(name, *steps):
        order = order_with_lines_reversed()
        with mock.patch(f"sales.services.{name}", wraps=getattr(services, name)) as spy:
            for status in steps:
                services.transition(order, status)
        return [call.args[0] for call in spy.call_args_list]

    assert touched("release", "CANCELLED") == [first.id, second.id]
    assert touched("ship", "PAID", "PROCESSING", "PACKED", "SHIPPED") == [first.id, second.id]