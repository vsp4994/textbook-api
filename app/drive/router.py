from fastapi import APIRouter, Header

from app.auth.dependencies import CurrentUser, Database
from app.core.errors import ApiError
from app.db.session import lock_user
from app.drive.client import DriveClient
from app.drive.schemas import SnapshotWrite
from app.drive.service import read_snapshot, write_snapshot

router = APIRouter(prefix="/drive", tags=["Drive sync"])


def check_owner(expected: str, actual: str):
    if expected != actual:
        raise ApiError(
            409, "account_changed", "The signed-in account changed. Reload this session."
        )


@router.get("/snapshot")
def get_snapshot(principal: CurrentUser, db: Database, x_textbook_user: str = Header()):
    check_owner(x_textbook_user, principal.user_id)
    user = lock_user(db, principal.user_id)
    snapshot = read_snapshot(DriveClient(db, user), user)
    db.commit()  # Also saves any renewed Google credentials.
    return {
        "revision": snapshot["revision"],
        "documents": snapshot["documents"],
        "needsWrite": snapshot["needsWrite"],
    }


@router.put("/snapshot")
def put_snapshot(
    body: SnapshotWrite, principal: CurrentUser, db: Database, x_textbook_user: str = Header()
):
    check_owner(x_textbook_user, principal.user_id)
    user = lock_user(db, principal.user_id)
    result = write_snapshot(DriveClient(db, user), user, body.expectedRevision, body.document)
    db.commit()
    return result
