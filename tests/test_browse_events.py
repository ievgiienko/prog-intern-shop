from unittest import mock

import pytest
from django.urls import reverse

from catalog.models import Product, ProductVariant
from operations.models import ProductEvent

pytestmark = pytest.mark.django_db


def _events(kind):
    return list(ProductEvent.objects.filter(kind=kind).order_by("id"))


def _product():
    return ProductVariant.objects.get(sku="P1-STD").product


def test_first_page_view_starts_a_session(client, catalog):
    client.get(reverse("storefront"))
    (event,) = _events("SESSION_STARTED")
    assert event.session_id == client.session["analytics_sid"]
    assert event.landing_page == "/" and event.is_test_data is False


def test_session_started_once_per_session(client, catalog):
    client.get(reverse("storefront"))
    client.get(reverse("product_list"))
    assert len(_events("SESSION_STARTED")) == 1


def test_untracked_paths_do_not_use_up_the_session_start(client, catalog):
    client.get("/api/schema/")
    assert not _events("SESSION_STARTED")
    client.get(reverse("storefront"))
    assert len(_events("SESSION_STARTED")) == 1


def test_product_view_records_event(client, catalog):
    product = _product()
    client.get(product.get_absolute_url())
    (event,) = _events("PRODUCT_VIEWED")
    assert event.product == product and event.session_id == client.session["analytics_sid"]


def test_staff_preview_of_hidden_product_is_not_a_view(client, catalog, django_user_model):
    product = _product()
    Product.objects.filter(pk=product.pk).update(active=False)
    client.force_login(django_user_model.objects.create_user("staff", password="pw12345!x", is_staff=True))
    assert client.get(product.get_absolute_url()).status_code == 200
    assert not _events("PRODUCT_VIEWED")


def test_search_records_term_and_result_count(client, catalog):
    response = client.get(reverse("product_list"), {"q": "coffee"})
    (event,) = _events("SEARCH_PERFORMED")
    assert event.search_term == "coffee" and event.results_count == response.context["total"]


def test_search_without_results_records_zero(client, catalog):
    client.get(reverse("product_list"), {"q": "zzzqqq"})
    (event,) = _events("SEARCH_PERFORMED")
    assert event.results_count == 0


def test_paging_and_plain_listing_are_not_searches(client, catalog):
    client.get(reverse("product_list"))
    client.get(reverse("product_list"), {"q": "coffee", "page": 2})
    assert not _events("SEARCH_PERFORMED")


def test_failing_event_write_does_not_break_browsing(client, catalog):
    product = _product()
    with mock.patch("operations.events.ProductEvent.objects.create", side_effect=RuntimeError("db down")):
        assert client.get(reverse("storefront")).status_code == 200
        assert client.get(product.get_absolute_url()).status_code == 200
        assert client.get(reverse("product_list"), {"q": "coffee"}).status_code == 200
    assert ProductEvent.objects.count() == 0