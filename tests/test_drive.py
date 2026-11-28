from copy import deepcopy

import pytest
from pydantic import ValidationError

from app.core.errors import ApiError
from app.db.session import lock_user
from app.drive.schemas import AppDocument
from app.drive.service import read_snapshot, write_snapshot


class FakeDrive:
    def __init__(self, document):
        self.documents = {"file-a": deepcopy(document)}
        self.versions = {"file-a": 1}
        self.uploads = 0

    def files(self):
        return [
            {"id": key, "version": str(value), "modifiedTime": "2026-09-15T06:00:00Z"}
            for key, value in self.versions.items()
        ]

    def download(self, file_id):
        return deepcopy(self.documents[file_id])

    def upload(self, document, file_id):
        self.uploads += 1
        file_id = file_id or "file-a"
        self.documents[file_id] = deepcopy(document)
        self.versions[file_id] = self.versions.get(file_id, 0) + 1
        return next(file for file in self.files() if file["id"] == file_id)


def test_stale_snapshot_cannot_overwrite_newer_data(database, document):
    with database() as db:
        user = lock_user(db, "drive-user")
        drive = FakeDrive(document)
        snapshot = read_snapshot(drive, user)
        drive.versions["file-a"] += 1
        with pytest.raises(ApiError) as caught:
            write_snapshot(drive, user, snapshot["revision"], AppDocument.model_validate(document))
        assert caught.value.code == "revision_conflict"
        assert drive.uploads == 0


def test_absorbed_duplicates_do_not_resurrect_deletions(database, document):
    with database() as db:
        user = lock_user(db, "drive-user")
        drive = FakeDrive(document)
        drive.documents["old-copy"] = deepcopy(document)
        drive.versions["old-copy"] = 1
        snapshot = read_snapshot(drive, user)
        assert len(snapshot["documents"]) == 2
        write_snapshot(drive, user, snapshot["revision"], AppDocument.model_validate(document))
        assert len(read_snapshot(drive, user)["documents"]) == 1
        drive.versions["old-copy"] += 1
        assert len(read_snapshot(drive, user)["documents"]) == 2


def test_old_starred_field_is_defaulted_and_invalid_docs_rejected(document):
    del document["lists"][0]["categories"][0]["items"][0]["starred"]
    assert AppDocument.model_validate(document).lists[0].categories[0].items[0].starred is False
    document["version"] = 2
    with pytest.raises(ValidationError):
        AppDocument.model_validate(document)


def test_api_blocks_account_switch_and_large_body(client):
    response = client.get("/api/v1/drive/snapshot", headers={"X-Textbook-User": "other-user"})
    assert response.json()["code"] == "account_changed"
    response = client.put("/api/v1/drive/snapshot", content=b"x" * 2_000_001)
    assert response.status_code == 413


def test_invalid_remote_never_uploads(database, document):
    with database() as db:
        drive = FakeDrive(document)
        drive.documents["file-a"]["lists"] = "invalid"
        with pytest.raises(ApiError) as caught:
            read_snapshot(drive, lock_user(db, "drive-user"))
        assert caught.value.code == "remote_invalid"
        assert drive.uploads == 0


def test_fold_state_is_not_a_synced_field(document):
    category = document["lists"][0]["categories"][0]
    category["collapsed"] = False
    result = AppDocument.model_validate(document).model_dump()
    saved_category = result["lists"][0]["categories"][0]
    assert "collapsed" not in saved_category
    assert saved_category["keepOpen"] is False
    category["keepOpen"] = True
    assert AppDocument.model_validate(document).lists[0].categories[0].keepOpen is True
