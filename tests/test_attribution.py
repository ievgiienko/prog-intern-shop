import datetime

import pytest
from django.urls import reverse

from catalog.models import ProductVariant
from operations.models import Campaign, ProductEvent
from operations.tracking import classify_channel

pytestmark = pytest.mark.django_db


def _add_and_get_event(client, catalog, url="/", **extra):
    client.get(url, **extra)
    variant = ProductVariant.objects.get(sku="P1-STD")
    client.post(reverse("cart_add"), {"variant": variant.id, "quantity": 1})
    return ProductEvent.objects.filter(kind="ADD_TO_CART").latest("id")


@pytest.mark.parametrize("medium,referrer,expected", [
    ("cpc", "", "Paid Search"), ("paid_social", "", "Paid Social"), ("email", "", "Email"),
    ("", "www.google.com", "Organic"), ("", "blog.example.org", "Referral"), ("", "", "Direct")])
def test_classify_channel(medium, referrer, expected):
    assert classify_channel(medium, referrer) == expected


def test_utm_parameters_reach_the_event(client, catalog):
    event = _add_and_get_event(client, catalog, "/?utm_source=google&utm_medium=cpc&utm_campaign=spring")
    assert (event.source, event.medium, event.utm_campaign) == ("google", "cpc", "spring")
    assert event.channel_group == "Paid Search" and event.landing_page == "/"


def test_attribution_is_last_touch(client, catalog):
    client.get("/?utm_source=google&utm_medium=cpc")
    client.get("/?utm_source=newsletter&utm_medium=email")
    event = _add_and_get_event(client, catalog)  # a visit without UTM keeps the stored touch
    assert (event.source, event.channel_group) == ("newsletter", "Email")


def test_search_engine_referrer_is_organic(client, catalog):
    event = _add_and_get_event(client, catalog, HTTP_REFERER="https://www.google.com/search?q=coffee")
    assert event.channel_group == "Organic" and event.referrer_domain == "www.google.com"


def test_own_site_referrer_is_not_a_channel(client, catalog):
    event = _add_and_get_event(client, catalog, HTTP_REFERER="http://testserver/products/")
    assert event.channel_group == "Direct" and event.referrer_domain == ""


def test_utm_campaign_links_the_campaign(client, catalog):
    campaign = Campaign.objects.create(
        name="Spring", source="google", medium="cpc", utm_campaign="spring-test-2026",
        start_date=datetime.date(2026, 3, 1), end_date=datetime.date(2026, 5, 31), spend=100)
    event = _add_and_get_event(client, catalog, "/?utm_source=google&utm_medium=cpc&utm_campaign=spring-test-2026")
    assert event.campaign == campaign