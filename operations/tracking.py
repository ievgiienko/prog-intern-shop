import contextvars
import logging
import uuid

logger = logging.getLogger(__name__)

SESSION_KEY = "analytics_sid"
_context = contextvars.ContextVar("analytics_context", default=None)


def current_context():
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
            return {"session_id": sid, "is_new_session": is_new,
                    **parse_user_agent(request.META.get("HTTP_USER_AGENT", ""))}
        except Exception:
            logger.exception("Could not build analytics context")
            return None