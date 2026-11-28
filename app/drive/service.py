"""Optimistic snapshot writes, serialized per user across all backend workers."""

import json

from pydantic import ValidationError

from app.core.errors import ApiError
from app.core.security import digest
from app.db.models import User
from app.drive.client import DriveClient
from app.drive.schemas import AppDocument


def revision(files: list[dict], user: User) -> str:
    # Versions are opaque strings. Never compare them numerically or use timestamps as locks.
    return digest(
        json.dumps(
            {
                "files": sorted((file["id"], file["version"]) for file in files),
                "canonical": user.canonical_file_id,
                "absorbed": user.absorbed_duplicates,
            },
            sort_keys=True,
        )
    )


def read_snapshot(client: DriveClient, user: User) -> dict:
    for _ in range(3):
        files = client.files()
        canonical = next((file for file in files if file["id"] == user.canonical_file_id), None)
        if canonical is None and files:
            canonical = files[0]
        selected = ([canonical] if canonical else []) + [
            file
            for file in files
            if file != canonical and user.absorbed_duplicates.get(file["id"]) != file["version"]
        ]
        documents = []
        needs_migration = False
        try:
            for file in selected:
                raw_document = client.download(file["id"])
                document = AppDocument.model_validate(raw_document)
                needs_migration |= raw_document != document.model_dump()
                documents.append({"fileId": file["id"], "document": document.model_dump()})
        except ValidationError:
            raise ApiError(
                422, "remote_invalid", "Drive data is invalid; local data was kept."
            ) from None
        # Protect metadata/content pairing if a legacy client wrote during the download.
        if revision(files, user) == revision(client.files(), user):
            return {
                "revision": revision(files, user),
                "documents": documents,
                "files": files,
                "canonical": canonical,
                "needsWrite": needs_migration
                or len(selected) > 1
                or (canonical is not None and canonical["id"] != user.canonical_file_id),
            }
    raise ApiError(409, "remote_changed", "Drive changed repeatedly; retry the merge.")


def write_snapshot(client: DriveClient, user: User, expected: str, document: AppDocument) -> dict:
    current = read_snapshot(client, user)
    if current["revision"] != expected:
        raise ApiError(409, "revision_conflict", "Another device synced first; merge again.")
    canonical = current["canonical"]
    saved_document = document.model_dump()
    uploaded = client.upload(saved_document, canonical["id"] if canonical else None)
    user.canonical_file_id = uploaded["id"]
    # Retain duplicate files as recovery copies, but don't repeatedly union old versions.
    # A changed duplicate re-enters the next snapshot, avoiding silent data omission.
    user.absorbed_duplicates = {
        file["id"]: file["version"] for file in current["files"] if file["id"] != uploaded["id"]
    }
    after_files = [file for file in current["files"] if file["id"] != uploaded["id"]] + [uploaded]
    return {"revision": revision(after_files, user), "document": saved_document}
