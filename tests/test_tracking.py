import pytest
from django.urls import reverse

from operations.tracking import SESSION_KEY, current_context, parse_user_agent

pytestmark = pytest.mark.django_db

CHROME_WIN = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/120.0 Safari/537.36")
IPHONE = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 "
          "(KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1")


def test_user_agent_parsing():
    assert parse_user_agent(CHROME_WIN) == {"device": "desktop", "browser": "Chrome", "os": "Windows", "is_bot": False}
    phone = parse_user_agent(IPHONE)
    assert (phone["device"], phone["browser"], phone["os"]) == ("mobile", "Safari", "iOS")
    assert parse_user_agent("Googlebot/2.1")["is_bot"] is True


def test_session_id_is_stable_across_requests(client):
    client.get(reverse("storefront"))
    first = client.session[SESSION_KEY]
    client.get(reverse("storefront"))
    assert client.session[SESSION_KEY] == first


def test_session_id_survives_login(client, django_user_model):
    django_user_model.objects.create_user("u", password="pw12345!x")
    client.get(reverse("storefront"))
    before = client.session[SESSION_KEY]
    client.post(reverse("login"), {"username": "u", "password": "pw12345!x"})
    assert client.session[SESSION_KEY] == before


def test_context_is_cleared_after_the_request(client):
    client.get(reverse("storefront"))
    assert current_context() is None