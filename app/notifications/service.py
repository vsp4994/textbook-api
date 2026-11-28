"""Pure reminder rules and a bounded Web Push transport."""

import json
from datetime import datetime
from zoneinfo import ZoneInfo

import requests
from pywebpush import WebPushException, webpush

from app.core.config import get_settings
from app.core.security import decrypt
from app.db.models import Subscription
from app.drive.schemas import AppDocument, Category


def due_local_date(subscription: Subscription, instant: datetime) -> str | None:
    local = instant.astimezone(ZoneInfo(subscription.timezone))
    scheduled_minute = subscription.hour * 60 + subscription.minute
    current_minute = local.hour * 60 + local.minute
    # A two-hour catch-up window tolerates short scheduler outages without evening reminders.
    if 0 <= current_minute - scheduled_minute < 120:
        return local.date().isoformat()
    return None


def starred_titles(document: AppDocument) -> list[str]:
    titles: list[str] = []

    def visit(categories: list[Category]):
        for category in categories:
            titles.extend(
                item.title for item in category.items if item.starred and not item.completed
            )
            visit(category.subcategories)

    for todo_list in document.lists:
        visit(todo_list.categories)
    return titles


class NoRedirectSession(requests.Session):
    def request(self, method, url, **kwargs):
        kwargs["allow_redirects"] = False
        return super().request(method, url, **kwargs)


def send_reminder(subscription: Subscription, titles: list[str], local_date: str) -> str:
    settings = get_settings()
    # Cap by characters so worst-case four-byte UTF-8 still fits a Web Push payload.
    preview = " · ".join(title[:70] for title in titles[:3])
    payload = {
        "title": f"Textbook: {len(titles)} starred task(s)",
        "body": preview,
        "tag": f"textbook-{local_date}",
        "url": settings.frontend_url,
    }
    try:
        with NoRedirectSession() as session:
            response = webpush(
                subscription_info=json.loads(decrypt(subscription.payload)),
                data=json.dumps(payload, ensure_ascii=False),
                vapid_private_key=settings.vapid_private_key.get_secret_value(),
                vapid_claims={"sub": settings.vapid_subject},
                ttl=3600,
                timeout=15,
                requests_session=session,
            )
        return "sent" if 200 <= response.status_code < 300 else "retry"
    except WebPushException as error:
        status = error.response.status_code if error.response is not None else None
        if status in (404, 410):
            return "expired"
        return "retry"
    except requests.RequestException:
        return "retry"
