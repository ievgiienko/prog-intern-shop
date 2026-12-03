import pytest
import datetime as dt
from catalog.models import ProductVariant
from operations.models import Inventory, Warehouse
from sales import services
from sales.models import Cart, Order, Shipment
from django.urls import reverse
from analytics.generation import GeneratorConfig, TestDataGeneratorService, delete_test_data
from django.test import Client
from rest_framework.test import APIClient


pytestmark = pytest.mark.django_db


# Create a paid and packed order ready for shipment.
def _packed_order(customer, variant, quantity=1):
    cart = Cart.objects.create(customer=customer)
    cart.items.create(variant=variant, quantity=quantity)

    order = services.checkout(cart)
    services.pay(order)
    services.transition(order, "PROCESSING")
    services.transition(order, "PACKED")

    return order


# Verify shipment creation for a single warehouse.
def test_single_warehouse_shipment(catalog, customer):
    variant = ProductVariant.objects.get(sku="P1-STD")
    warehouse = catalog["warehouse"]

    order = _packed_order(customer, variant)

    assert not order.shipments.exists()

    services.transition(
        order,
        "SHIPPED",
        shipments=[
            {
                "warehouse_id": warehouse.id,
                "carrier": "DHL",
                "tracking_number": "DHL123456",
            }
        ],
    )

    order.refresh_from_db()
    shipment = Shipment.objects.get(order=order)

    assert order.status == Order.Status.SHIPPED
    assert order.shipments.count() == 1
    assert shipment.warehouse_id == warehouse.id
    assert shipment.carrier == "DHL"
    assert shipment.tracking_number == "DHL123456"
    assert shipment.status == Shipment.Status.IN_TRANSIT
    assert shipment.shipped_at is not None


# Verify shipment creation for multiple warehouses.
def test_split_order_creates_multiple_shipments(catalog, customer):
    madrid = catalog["warehouse"]

    # Create a second warehouse.
    valencia = Warehouse.objects.create(
        name="Valencia",
        code="VAL",
        city="Valencia",
    )

    variant = ProductVariant.objects.get(sku="P3-STD")

    # Add stock to the second warehouse.
    Inventory.objects.create(
        variant=variant,
        warehouse=valencia,
        physical=3,
    )

    # Create an order that requires both warehouses.
    order = _packed_order(customer, variant, quantity=6)

    assert not order.shipments.exists()

    services.transition(
        order,
        "SHIPPED",
        shipments=[
            {
                "warehouse_id": madrid.id,
                "carrier": "DHL",
                "tracking_number": "DHL123456",
            },
            {
                "warehouse_id": valencia.id,
                "carrier": "UPS",
                "tracking_number": "UPS654321",
            },
        ],
    )

    order.refresh_from_db()

    assert order.status == Order.Status.SHIPPED
    assert order.shipments.count() == 2

    # Verify shipment details for each warehouse.
    first = order.shipments.get(warehouse=madrid)
    second = order.shipments.get(warehouse=valencia)

    assert first.carrier == "DHL"
    assert first.tracking_number == "DHL123456"
    assert first.status == Shipment.Status.IN_TRANSIT

    assert second.carrier == "UPS"
    assert second.tracking_number == "UPS654321"
    assert second.status == Shipment.Status.IN_TRANSIT


# Verify that an order can be shipped without a tracking number.
def test_shipment_without_tracking_number(catalog, customer):
    variant = ProductVariant.objects.get(sku="P1-STD")
    warehouse = catalog["warehouse"]

    order = _packed_order(customer, variant)

    # Ship the order without providing a tracking number.
    services.transition(
        order,
        "SHIPPED",
        shipments=[
            {
                "warehouse_id": warehouse.id,
                "carrier": "DHL",
            }
        ],
    )

    order.refresh_from_db()
    shipment = Shipment.objects.get(order=order)

    assert order.status == Order.Status.SHIPPED
    assert order.shipments.count() == 1
    assert shipment.carrier == "DHL"
    assert shipment.tracking_number == ""
    assert shipment.status == Shipment.Status.IN_TRANSIT
    assert shipment.shipped_at is not None


# Verify that all shipments are marked as delivered.
def test_delivered_order_updates_shipments(catalog, customer):
    madrid = catalog["warehouse"]

    # Create a second warehouse.
    valencia = Warehouse.objects.create(
        name="Valencia",
        code="VAL",
        city="Valencia",
    )

    variant = ProductVariant.objects.get(sku="P3-STD")

    Inventory.objects.create(
        variant=variant,
        warehouse=valencia,
        physical=3,
    )

    # Create a split order.
    order = _packed_order(customer, variant, quantity=6)

    services.transition(
        order,
        "SHIPPED",
        shipments=[
            {
                "warehouse_id": madrid.id,
                "carrier": "DHL",
                "tracking_number": "DHL123456",
            },
            {
                "warehouse_id": valencia.id,
                "carrier": "UPS",
                "tracking_number": "UPS654321",
            },
        ],
    )

    assert order.shipments.count() == 2

    # Verify shipment status before delivery.
    for shipment in order.shipments.all():
        assert shipment.status == Shipment.Status.IN_TRANSIT
        assert shipment.delivered_at is None

    # Complete the order delivery.
    services.transition(order, "DELIVERED")

    order.refresh_from_db()

    assert order.status == Order.Status.DELIVERED
    assert order.delivered_at is not None
    assert order.shipments.count() == 2

    # Verify that all shipments were delivered.
    for shipment in order.shipments.all():
        assert shipment.status == Shipment.Status.DELIVERED
        assert shipment.delivered_at is not None


# Verify that cleanup removes generated shipments but keeps real ones.
def test_cleanup_preserves_real_shipments(catalog, customer):
    variant = ProductVariant.objects.get(sku="P1-STD")
    warehouse = catalog["warehouse"]

    # Create a real order and shipment.
    order = _packed_order(customer, variant)

    services.transition(
        order,
        "SHIPPED",
        shipments=[
            {
                "warehouse_id": warehouse.id,
                "carrier": "DHL",
                "tracking_number": "REAL123456",
            }
        ],
    )

    real_shipment = Shipment.objects.get(order=order)

    assert order.is_test_data is False
    assert order.test_batch_id is None

    # Generate synthetic orders and shipments.
    batch = TestDataGeneratorService(
        GeneratorConfig(
            users=18,
            min_orders_per_user=1,
            max_orders_per_user=4,
            seed=2024,
            date_from=dt.date(2025, 1, 1),
            date_to=dt.date(2025, 12, 31),
        )
    ).run()

    generated_ids = list(
        Shipment.objects.filter(
            order__test_batch=batch
        ).values_list("id", flat=True)
    )

    assert generated_ids

    # Delete generated data.
    removed = delete_test_data(batch)

    # Verify that generated shipments were removed.
    assert removed["shipments"] == len(generated_ids)
    assert not Shipment.objects.filter(
        id__in=generated_ids
    ).exists()

    # Verify that the real order and shipment survived.
    assert Order.objects.filter(pk=order.pk).exists()

    real_shipment.refresh_from_db()

    assert real_shipment.carrier == "DHL"
    assert real_shipment.tracking_number == "REAL123456"
    assert real_shipment.status == Shipment.Status.IN_TRANSIT


# Verify shipment details on the customer order page.
def test_customer_can_see_shipment_details(client, catalog, customer):
    variant = ProductVariant.objects.get(sku="P1-STD")
    warehouse = catalog["warehouse"]

    order = _packed_order(customer, variant)

    # Ship the customer's order.
    services.transition(
        order,
        "SHIPPED",
        shipments=[
            {
                "warehouse_id": warehouse.id,
                "carrier": "DHL",
                "tracking_number": "DHL123456",
            }
        ],
    )

    shipment = Shipment.objects.get(order=order)

    # Log in as the order owner.
    client.force_login(customer)

    # Open the order detail page.
    response = client.get(
        reverse("order_detail", args=[order.id])
    )

    assert response.status_code == 200

    # Verify that shipment details are displayed.
    content = response.content.decode()

    assert "Shipments" in content
    assert shipment.carrier in content
    assert shipment.tracking_number in content
    assert shipment.get_status_display() in content


# Verify shipment details on the guest order page.
def test_guest_can_see_shipment_details(client, catalog):
    variant = ProductVariant.objects.get(sku="P1-STD")
    warehouse = catalog["warehouse"]

    # Add a product to the guest cart.
    client.post(
        reverse("cart_add"),
        {"variant": variant.id, "quantity": 1},
    )

    # Place an order as a guest.
    client.post(
        reverse("checkout"),
        {
            "shipping_name": "Guest Buyer",
            "contact_email": "guest@example.test",
            "shipping_address": "Calle 1",
            "shipping_city": "Madrid",
            "shipping_postal_code": "28001",
            "shipping_country": "Spain",
        },
    )

    order = Order.objects.get()

    assert not order.customer.has_usable_password()

    # Prepare and ship the guest order.
    services.pay(order)
    services.transition(order, "PROCESSING")
    services.transition(order, "PACKED")

    services.transition(
        order,
        "SHIPPED",
        shipments=[
            {
                "warehouse_id": warehouse.id,
                "carrier": "DHL",
                "tracking_number": "GUEST123456",
            }
        ],
    )

    shipment = Shipment.objects.get(order=order)

    # Open the order page from a new browser session.
    guest_client = Client()
    url = reverse("order_detail", args=[order.id])

    # Access without a token must be denied.
    response = guest_client.get(url)

    assert response.status_code == 404

    # Access with a valid token must be allowed.
    response = guest_client.get(
        url,
        {"token": order.access_token},
    )

    assert response.status_code == 200

    # Verify shipment details.
    content = response.content.decode()

    assert "Shipments" in content
    assert shipment.carrier in content
    assert shipment.tracking_number in content
    assert shipment.get_status_display() in content


# Verify shipment creation through the API.
def test_api_creates_shipment(catalog, customer, staff):
    variant = ProductVariant.objects.get(sku="P1-STD")
    warehouse = catalog["warehouse"]

    order = _packed_order(customer, variant)

    assert not order.shipments.exists()

    # Authenticate as a staff member.
    api = APIClient()
    api.force_authenticate(user=staff)

    # Ship the order through the API.
    response = api.post(
        f"/api/sales/orders/{order.id}/transition/",
        {
            "status": "SHIPPED",
            "shipments": [
                {
                    "warehouse_id": warehouse.id,
                    "carrier": "DHL",
                    "tracking_number": "API123456",
                }
            ],
        },
        format="json",
    )

    assert response.status_code == 200

    order.refresh_from_db()

    assert order.status == Order.Status.SHIPPED
    assert order.shipments.count() == 1

    # Verify the created shipment.
    shipment = Shipment.objects.get(order=order)

    assert shipment.warehouse_id == warehouse.id
    assert shipment.carrier == "DHL"
    assert shipment.tracking_number == "API123456"
    assert shipment.status == Shipment.Status.IN_TRANSIT
    assert shipment.shipped_at is not None
