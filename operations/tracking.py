import contextvars
import logging
import uuid

from .events import record_event

logger = logging.getLogger(__name__)

SESSION_KEY = "analytics_sid"
_context = contextvars.ContextVar("analytics_context", default=None)


def current_context() -> dict | None:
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


class AnalyticsMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        token = _context.set(self._build(request))
        try:
            return self.get_response(request)
        finally:
            _context.reset(token)

    def _build(self, request):
        try:
            sid = request.session.get(SESSION_KEY)
            is_new = sid is None
            if is_new:
                sid = request.session[SESSION_KEY] = uuid.uuid4().hex
            user = getattr(request, "user", None)
            customer_id = user.pk if user is not None and user.is_authenticated else None
            return {"session_id": sid, "is_new_session": is_new, "customer_id": customer_id,
                    **parse_user_agent(request.META.get("HTTP_USER_AGENT", ""))}
        except Exception:
            logger.exception("Could not build analytics context")
            return None


def track(kind, **fields):
    ctx = current_context()
    if not ctx:
        return None
    return record_event(
        kind, session_id=ctx["session_id"], customer_id=ctx.get("customer_id"),
        device=ctx["device"], browser=ctx["browser"], os=ctx["os"], is_bot=ctx["is_bot"], **fields)