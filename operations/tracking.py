import contextvars
import logging
import uuid
from urllib.parse import urlparse

from .events import record_event
from .models import Campaign

logger = logging.getLogger(__name__)

SESSION_KEY = "analytics_sid"
ATTRIBUTION_KEY = "analytics_attr"
UTM_LIMITS = {"utm_source": 40, "utm_medium": 40, "utm_campaign": 100, "utm_content": 100}
SEARCH_ENGINES = ("google.", "bing.", "duckduckgo.", "yahoo.", "ecosia.")
_context = contextvars.ContextVar("analytics_context", default=None)
STARTED_KEY = "analytics_started"
UNTRACKED_PREFIXES = ("/admin/", "/api/", "/static/", "/media/", "/payments/webhook/")


def current_context() -> dict | None:
    """Tracking context of the request being served, or None outside a request."""
    return _context.get()


def parse_user_agent(ua):
    low = (ua or "").lower()
    if "ipad" in low or "tablet" in low:
        device = "tablet"
    elif "mobi" in low or "iphone" in low or "android" in low:
        device = "mobile"
    else:
        device = "desktop"
    browsers = (("edg", "Edge"), ("opr", "Opera"), ("firefox", "Firefox"), ("chrome", "Chrome"), ("safari", "Safari"))
    systems = (("windows", "Windows"), ("iphone", "iOS"), ("ipad", "iOS"), ("android", "Android"),
               ("mac os", "macOS"), ("linux", "Linux"))
    return {
        "device": device,
        "browser": next((n for k, n in browsers if k in low), "Other"),
        "os": next((n for k, n in systems if k in low), "Other"),
        "is_bot": any(w in low for w in ("bot", "crawler", "spider", "headless")),
    }


def classify_channel(medium, referrer_domain):
    medium = (medium or "").lower()
    if medium in ("cpc", "ppc", "paid_search"):
        return "Paid Search"
    if medium in ("paid_social", "paidsocial", "social_paid"):
        return "Paid Social"
    if medium == "email":
        return "Email"
    if referrer_domain:
        return "Organic" if any(engine in referrer_domain for engine in SEARCH_ENGINES) else "Referral"
    return "Direct"


def _referrer_domain(request):
    host = urlparse(request.META.get("HTTP_REFERER", "")).hostname or ""
    own_host = request.get_host().split(":")[0]
    return host[:120] if host and host != own_host else ""


def _attribution(request):
    """Last-touch attribution kept in the session: new UTM parameters replace it, otherwise the first visit decides."""
    stored = request.session.get(ATTRIBUTION_KEY)
    utm = {name: request.GET.get(name, "").strip()[:limit] for name, limit in UTM_LIMITS.items()}
    if stored and not any(utm.values()):
        return stored
    referrer = _referrer_domain(request)
    campaign_id = None
    if utm["utm_campaign"]:
        campaign_id = Campaign.objects.filter(utm_campaign=utm["utm_campaign"]).values_list("id", flat=True).first()
    attribution = {**utm, "referrer_domain": referrer, "landing_page": request.path[:200],
                   "channel_group": classify_channel(utm["utm_medium"], referrer), "campaign_id": campaign_id}
    request.session[ATTRIBUTION_KEY] = attribution
    return attribution


class AnalyticsMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        ctx = self._build(request)
        token = _context.set(ctx)
        try:
            if ctx:
                self._record_session_start(request)
            return self.get_response(request)
        finally:
            _context.reset(token)

    def _record_session_start(self, request):
        """One SESSION_STARTED per visitor, on the first page they actually see (not API, admin or media)."""
        try:
            if (request.method == "GET" and not request.path.startswith(UNTRACKED_PREFIXES)
                    and not request.session.get(STARTED_KEY)):
                request.session[STARTED_KEY] = True
                track("SESSION_STARTED")
        except Exception:
            logger.exception("Could not record session start")

    def _build(self, request):
        try:
            if request.path.startswith(UNTRACKED_PREFIXES) and request.session.session_key is None:
                return None # cookieless API/webhook/static call: don't open a session just for analytics
            sid = request.session.get(SESSION_KEY)
            is_new = sid is None
            if is_new:
                sid = request.session[SESSION_KEY] = uuid.uuid4().hex
            user = getattr(request, "user", None)
            customer_id = user.pk if user is not None and user.is_authenticated else None
            return {"session_id": sid, "is_new_session": is_new, "customer_id": customer_id,
                    "attribution": _attribution(request),
                    **parse_user_agent(request.META.get("HTTP_USER_AGENT", ""))}
        except Exception:
            logger.exception("Could not build analytics context")
            return None


def track(kind, **fields):
    """Record a real event for the request being served; no request context means no event."""
    try:
        ctx = current_context()
        if not ctx:
            return None
        attr = ctx["attribution"]
        return record_event(
            kind, session_id=ctx["session_id"], customer_id=ctx.get("customer_id"),
            device=ctx["device"], browser=ctx["browser"], os=ctx["os"], is_bot=ctx["is_bot"],
            source=(attr["utm_source"] or attr["referrer_domain"] or "direct")[:40], medium=attr["utm_medium"],
            utm_campaign=attr["utm_campaign"], channel_group=attr["channel_group"],
            referrer_domain=attr["referrer_domain"], landing_page=attr["landing_page"],
            campaign_id=attr.get("campaign_id"), **fields)
    except Exception:
        logger.exception("Could not record %s event", kind)
        return None


def order_fields():
    """Tracking columns for a new Order, taken from the request being served (empty outside a request)."""
    try:
        ctx = current_context()
        if not ctx:
            return {}
        attr = ctx["attribution"]
        return {
            "session_id": ctx["session_id"], "device": ctx["device"], "browser": ctx["browser"], "os": ctx["os"],
            "utm_source": attr["utm_source"], "utm_medium": attr["utm_medium"],
            "utm_campaign": attr["utm_campaign"], "utm_content": attr["utm_content"],
            "referrer_domain": attr["referrer_domain"], "landing_page": attr["landing_page"],
            "channel_group": attr["channel_group"], "campaign_id": attr.get("campaign_id"),
        }
    except Exception:
        logger.exception("Could not read tracking fields for the order")
        return {}


def track_order(kind, order, **fields):
    """Event about an order. Reads the session from the order itself, so it also works without a request
    (payment webhooks, jobs). Generated orders and orders without a session never produce real events."""
    try:
        if not order.session_id or order.is_test_data:
            return None
        return record_event(
            kind, session_id=order.session_id, customer_id=order.customer_id,
            device=order.device, browser=order.browser, os=order.os, value=order.total,
            source=(order.utm_source or order.referrer_domain or "direct")[:40], medium=order.utm_medium,
            utm_campaign=order.utm_campaign, channel_group=order.channel_group,
            referrer_domain=order.referrer_domain, landing_page=order.landing_page,
            campaign_id=order.campaign_id, **fields)
    except Exception:
        logger.exception("Could not record %s event for order %s", kind, getattr(order, "pk", None))
        return None
