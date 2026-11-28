"""Run every minute using hosting cron: python -m app.notifications.worker.

This is NOT an in-process FastAPI scheduler: reloads and API replica counts do not
multiply schedules. Database records coordinate repeated/overlapping cron runs.
"""

import logging
import uuid
from datetime import timedelta

from sqlalchemy import delete, select

from app.core.errors import ApiError
from app.core.security import now
from app.db.models import Delivery, LoginSession, OAuthAttempt, Subscription
from app.db.session import SessionLocal, lock_user
from app.drive.client import DriveClient
from app.drive.schemas import AppDocument
from app.drive.service import read_snapshot
from app.notifications.service import due_local_date, send_reminder, starred_titles

logger = logging.getLogger(__name__)


def process_subscription(subscription_id: str) -> str:
    with SessionLocal() as db:
        subscription = db.scalar(
            select(Subscription)
            .where(Subscription.id == subscription_id)
            .with_for_update(skip_locked=True)
        )
        if subscription is None:
            return "skipped"
        instant = now()
        local_date = due_local_date(subscription, instant)
        if local_date is None:
            return "skipped"
        session = db.get(LoginSession, subscription.session_hash)
        if session is None or session.expires_at <= instant:
            return "skipped"
        delivery = db.scalar(
            select(Delivery).where(
                Delivery.subscription_id == subscription.id, Delivery.local_date == local_date
            )
        )
        if delivery and (delivery.state != "pending" or delivery.retry_at > instant):
            return "skipped"
        if delivery is None:
            delivery = Delivery(
                id=str(uuid.uuid4()),
                subscription_id=subscription.id,
                local_date=local_date,
                state="pending",
                attempts=0,
                retry_at=instant,
            )
            db.add(delivery)
        delivery.attempts += 1
        user = lock_user(db, subscription.user_id)
        try:
            # The first PWA sync adopts all old/duplicate data. Don't remind before that.
            if not user.canonical_file_id or user.reauth_required:
                result = "retry"
            else:
                snapshot = read_snapshot(DriveClient(db, user), user)
                documents = snapshot["documents"]
                titles = (
                    starred_titles(AppDocument.model_validate(documents[0]["document"]))
                    if documents
                    else []
                )
                result = send_reminder(subscription, titles, local_date) if titles else "empty"
        except ApiError:
            result = "retry"
        if result == "expired":
            db.delete(subscription)
        elif result in ("sent", "empty"):
            delivery.state = result
        else:
            delivery.state = "failed" if delivery.attempts >= 6 else "pending"
            delivery.retry_at = instant + timedelta(minutes=min(30, 2**delivery.attempts))
        db.commit()
        return result


def run_once() -> dict[str, int]:
    counts: dict[str, int] = {}
    # Keyset pagination bounds memory as the number of registered devices grows.
    cursor = ""
    while True:
        with SessionLocal() as db:
            ids = list(
                db.scalars(
                    select(Subscription.id)
                    .where(Subscription.id > cursor)
                    .order_by(Subscription.id)
                    .limit(100)
                )
            )
        if not ids:
            break
        for subscription_id in ids:
            try:
                result = process_subscription(subscription_id)
            except Exception:
                # No traceback: provider exceptions can contain endpoint/token information.
                logger.error("Reminder processing failed; next scheduled run will retry")
                result = "error"
            counts[result] = counts.get(result, 0) + 1
        cursor = ids[-1]
    with SessionLocal() as db:
        db.execute(delete(OAuthAttempt).where(OAuthAttempt.expires_at < now()))
        db.execute(delete(LoginSession).where(LoginSession.expires_at < now()))
        db.execute(delete(Delivery).where(Delivery.retry_at < now() - timedelta(days=30)))
        db.commit()
    return counts


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    logger.info("Reminder run results: %s", run_once())
