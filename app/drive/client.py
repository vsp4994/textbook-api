"""A fixed-purpose Drive client. It cannot proxy arbitrary URLs or file IDs."""

import json
import uuid

import httpx
from sqlalchemy.orm import Session

from app.auth.google import access_token
from app.core.errors import ApiError
from app.db.models import User

FILE_NAME = "textbook-data.json"
API = "https://www.googleapis.com/drive/v3/files"
UPLOAD = "https://www.googleapis.com/upload/drive/v3/files"
MAX_REMOTE_BYTES = 2_000_000


class DriveClient:
    def __init__(self, db: Session, user: User):
        self.db = db
        self.user = user

    def request(self, method: str, url: str, **kwargs) -> dict:
        token = access_token(self.db, self.user)
        request_headers = kwargs.pop("headers", {})
        for attempt in range(2):
            try:
                with httpx.Client(timeout=20, follow_redirects=False) as client:
                    with client.stream(
                        method,
                        url,
                        headers={**request_headers, "Authorization": f"Bearer {token}"},
                        **kwargs,
                    ) as response:
                        if response.status_code == 401 and attempt == 0:
                            token = access_token(self.db, self.user, force=True)
                            continue
                        if response.status_code in (429, 500, 502, 503, 504):
                            raise ApiError(503, "google_unavailable", "Drive is temporarily busy.")
                        if response.status_code == 403:
                            raise ApiError(
                                403, "drive_forbidden", "Google Drive denied this request."
                            )
                        if response.status_code == 404:
                            raise ApiError(
                                409, "remote_changed", "Drive changed; reload its snapshot."
                            )
                        if response.status_code == 401:
                            raise ApiError(401, "google_reauth_required", "Please sign in again.")
                        if not response.is_success:
                            raise ApiError(502, "drive_error", "The Drive operation failed.")
                        data = bytearray()
                        for chunk in response.iter_bytes():
                            data.extend(chunk)
                            if len(data) > MAX_REMOTE_BYTES:
                                raise ApiError(
                                    413, "document_too_large", "Drive file is too large."
                                )
                        value = json.loads(data)
                        if not isinstance(value, dict):
                            raise ValueError("Expected an object")
                        return value
            except (httpx.HTTPError, ValueError):
                # A timed-out write may have succeeded. The PWA must GET+merge again.
                raise ApiError(503, "google_unavailable", "Drive could not be reached.") from None
        raise ApiError(502, "drive_error", "The Drive operation failed.")

    def files(self) -> list[dict]:
        files: list[dict] = []
        page_token = None
        while True:
            params = {
                "q": f"name = '{FILE_NAME}' and trashed = false",
                "spaces": "appDataFolder",
                "pageSize": "100",
                "fields": "nextPageToken,files(id,version,modifiedTime)",
                "orderBy": "modifiedTime desc",
            }
            if page_token:
                params["pageToken"] = page_token
            page = self.request("GET", API, params=params)
            files.extend(page["files"])
            if len(files) > 100:
                raise ApiError(409, "too_many_files", "Drive has too many duplicate notebooks.")
            page_token = page.get("nextPageToken")
            if not page_token:
                return files

    def download(self, file_id: str) -> dict:
        # file_id comes exclusively from Google's appDataFolder listing.
        return self.request("GET", f"{API}/{file_id}", params={"alt": "media"})

    def upload(self, document: dict, file_id: str | None) -> dict:
        boundary = "textbook_" + uuid.uuid4().hex
        metadata = {"name": FILE_NAME}
        if file_id is None:
            metadata["parents"] = ["appDataFolder"]
        body = (
            f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n"
            + json.dumps(metadata)
            + f"\r\n--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n"
            + json.dumps(document, ensure_ascii=False)
            + f"\r\n--{boundary}--\r\n"
        ).encode()
        return self.request(
            "PATCH" if file_id else "POST",
            f"{UPLOAD}/{file_id}" if file_id else UPLOAD,
            params={"uploadType": "multipart", "fields": "id,version,modifiedTime"},
            headers={"Content-Type": f"multipart/related; boundary={boundary}"},
            content=body,
        )
