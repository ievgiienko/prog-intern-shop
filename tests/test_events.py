from unittest import mock

import pytest

from operations.events import record_event
from operations.models import ProductEvent

pytestmark = pytest.mark.django_db


def test_record_event_writes_a_real_row():
    event = record_event("PRODUCT_VIEWED", session_id="abc")
    assert event.is_test_data is False and event.test_batch is None
    assert event.created_at is not None


def test_no_session_means_no_event():
    assert record_event("PRODUCT_VIEWED", session_id="") is None
    assert ProductEvent.objects.count() == 0


def test_failing_write_does_not_raise():
    with mock.patch("operations.events.ProductEvent.objects.create", side_effect=RuntimeError("db down")):
        assert record_event("ADD_TO_CART", session_id="abc") is None