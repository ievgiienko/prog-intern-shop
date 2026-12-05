import logging

from django.db import transaction
from django.utils import timezone

from .models import ProductEvent

logger = logging.getLogger(__name__)


def record_event(kind, *, session_id, **fields):
    if not session_id:
        return None
    try:
        with transaction.atomic():
            return ProductEvent.objects.create(
                kind=kind, session_id=session_id, created_at=timezone.now(), **fields)
    except Exception:
        logger.exception("Could not record %s event", kind)
        return None