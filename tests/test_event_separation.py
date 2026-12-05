"""Real and generated product events share one table; these tests pin down how they stay apart."""
import datetime as dt

import pytest
from django.urls import reverse

from analytics.generation import GeneratorConfig, TestDataGeneratorService, count_test_data, delete_test_data
from catalog.models import ProductVariant
from operations.events import record_event
from operations.models import ProductEvent

pytestmark = pytest.mark.django_db

PERIOD = {"date_from": dt.date(2025, 1, 1), "date_to": dt.date(2025, 12, 31)}


def generate(**overrides):
    settings = {"users": 12, "min_orders_per_user": 0, "max_orders_per_user": 4, "seed": 2024,
                "generate_events": True, "generate_subscriptions": True, **PERIOD, **overrides}
    return TestDataGeneratorService(GeneratorConfig(**settings)).run()


def _real_event():
    return record_event("PRODUCT_VIEWED", session_id="real-session")


def test_every_generated_event_is_flagged_and_batched(catalog):
    batch = generate()
    events = ProductEvent.objects.all()
    assert events.exists()
    assert not events.filter(is_test_data=False).exists()
    assert not events.exclude(test_batch=batch).exists()


def test_real_events_are_never_flagged_as_test_data(catalog):
    event = _real_event()
    assert event.is_test_data is False and event.test_batch is None


def test_count_ignores_real_events(catalog):
    _real_event()
    assert count_test_data()["product_events"] == 0


def test_cleanup_deletes_generated_events_and_keeps_real_ones(catalog):
    real = _real_event()
    generate()
    assert ProductEvent.objects.filter(is_test_data=True).exists()
    delete_test_data()
    assert list(ProductEvent.objects.all()) == [real]


def test_deleting_one_batch_keeps_real_events_and_other_batches(catalog):
    real = _real_event()
    first = generate(seed=1)
    second = generate(seed=2)
    first_id, second_id = first.pk, second.pk  # delete() clears pk on the instance
    assert ProductEvent.objects.filter(test_batch_id=first_id).exists()
    delete_test_data(first)
    assert not ProductEvent.objects.filter(test_batch_id=first_id).exists()
    assert ProductEvent.objects.filter(test_batch_id=second_id).exists()
    assert ProductEvent.objects.filter(pk=real.pk).exists()


def test_events_from_a_real_visit_survive_cleanup(client, catalog):
    client.get(reverse("storefront"))
    variant = ProductVariant.objects.get(sku="P1-STD")
    client.post(reverse("cart_add"), {"variant": variant.id, "quantity": 1})
    assert list(ProductEvent.objects.values_list("kind", flat=True).order_by("id")) == [
        "SESSION_STARTED", "ADD_TO_CART"]
    generate()
    delete_test_data()
    assert list(ProductEvent.objects.values_list("kind", flat=True).order_by("id")) == [
        "SESSION_STARTED", "ADD_TO_CART"]