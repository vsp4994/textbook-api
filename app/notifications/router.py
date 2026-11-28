"""Subscriptions belong to a user AND a login session (device logout removes them)."""

import uuid

from fastapi import APIRouter, Response
from sqlalchemy import delete, func, select

from app.auth.dependencies import CurrentUser, Database
from app.core.config import get_settings
from app.core.errors import ApiError
from app.core.security import digest, encrypt_json
from app.db.models import Subscription
from app.db.session import lock_user
from app.notifications.schemas import SubscriptionWrite

router = APIRouter(prefix="/notifications", tags=["Notifications"])


@router.get("/public-key")
def public_key(principal: CurrentUser):
    return {"publicKey": get_settings().vapid_public_key}


@router.put("/subscription")
def subscribe(body: SubscriptionWrite, principal: CurrentUser, db: Database):
    lock_user(db, principal.user_id)
    endpoint_hash = digest(body.subscription.endpoint)
    subscription = db.scalar(
        select(Subscription).where(Subscription.endpoint_hash == endpoint_hash).with_for_update()
    )
    if subscription is not None and subscription.user_id != principal.user_id:
        # Do not move another account's endpoint merely because a caller knows it.
        raise ApiError(409, "subscription_owner_conflict", "Recreate this device subscription.")
    if subscription is None:
        count = db.scalar(
            select(func.count())
            .select_from(Subscription)
            .where(Subscription.user_id == principal.user_id)
        )
        if count >= 20:
            raise ApiError(409, "subscription_limit", "Remove an old notification device first.")
        subscription = Subscription(
            id=str(uuid.uuid4()), user_id=principal.user_id, endpoint_hash=endpoint_hash
        )
        db.add(subscription)
    subscription.session_hash = principal.session_hash
    subscription.payload = encrypt_json(body.subscription.model_dump(exclude={"expirationTime"}))
    subscription.timezone, subscription.hour, subscription.minute = (
        body.timezone,
        body.hour,
        body.minute,
    )
    db.commit()
    return {"id": subscription.id}


@router.delete("/subscription/{subscription_id}", status_code=204)
def unsubscribe(subscription_id: str, principal: CurrentUser, db: Database, response: Response):
    # Ownership restriction makes deletion safe even when an ID is guessed.
    db.execute(
        delete(Subscription).where(
            Subscription.id == subscription_id,
            Subscription.user_id == principal.user_id,
            Subscription.session_hash == principal.session_hash,
        )
    )
    db.commit()
