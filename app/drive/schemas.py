"""Validate the existing TypeScript document shape, retaining extra legacy fields."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class DocumentModel(BaseModel):
    model_config = ConfigDict(extra="allow", strict=True)


class TodoItem(DocumentModel):
    id: str = Field(min_length=1, max_length=255)
    title: str = Field(max_length=10000)
    # Current frontend supports markdown/link notes and description-only tasks.
    # Default older notebooks to an empty description; preserve whitespace as entered.
    # The existing total HTTP body limit also bounds long descriptions.
    description: str = ""
    completed: bool
    starred: bool = False


class Category(DocumentModel):
    id: str = Field(min_length=1, max_length=255)
    title: str = Field(max_length=10000)
    # The current frontend calls its saved default "collapsed": false means
    # "Keep open". Ordinary fold/unfold interactions use React's uiCollapsed
    # state and never change this field. Keep the existing wire contract intact.
    collapsed: bool = True
    showCheckboxes: bool = True
    sortCheckedToBottom: bool = False
    depth: int = Field(default=0, ge=0, le=20)
    items: list[TodoItem]
    subcategories: list["Category"]

    @model_validator(mode="before")
    @classmethod
    def migrate_keep_open_preference(cls, value):
        if not isinstance(value, dict):
            return value
        # An earlier backend guide used keepOpen. If a document was saved with
        # that shape, translate it once. An explicit current collapsed value wins.
        result = dict(value)
        if "collapsed" not in result and "keepOpen" in result:
            if not isinstance(result["keepOpen"], bool):
                raise ValueError("keepOpen must be a boolean")
            result["collapsed"] = not result["keepOpen"]
        result.pop("keepOpen", None)
        return result


class TodoList(DocumentModel):
    id: str = Field(min_length=1, max_length=255)
    title: str = Field(max_length=10000)
    categories: list[Category]


class SyncMetadata(DocumentModel):
    lastSyncedAt: str | None = None
    remoteRevision: str | None = None
    isDirty: bool = False
    documentVersion: int = Field(default=1, ge=0)


class AppDocument(DocumentModel):
    # Refuse a future document version rather than silently discarding new semantics.
    version: Literal[1] = 1
    documentId: str = Field(min_length=1, max_length=255)
    updatedAt: str
    lists: list[TodoList]
    activeListId: str = ""
    syncMetadata: SyncMetadata

    @field_validator("updatedAt")
    @classmethod
    def valid_timestamp(cls, value: str) -> str:
        if datetime.fromisoformat(value.replace("Z", "+00:00")).tzinfo is None:
            raise ValueError("Timestamp needs an explicit timezone")
        return value

    @model_validator(mode="after")
    def bounded_tree(self):
        seen: set[str] = set()

        def add(identifier: str):
            if identifier in seen:
                raise ValueError("Document IDs must be unique")
            seen.add(identifier)
            if len(seen) > 10000:
                raise ValueError("Document exceeds the 10000-entity limit")

        stack = []
        for todo_list in self.lists:
            add(todo_list.id)
            stack.extend((category, 0) for category in todo_list.categories)
        while stack:
            category, depth = stack.pop()
            if depth > 20:
                raise ValueError("Category nesting exceeds limit")
            add(category.id)
            for item in category.items:
                add(item.id)
            stack.extend((child, depth + 1) for child in category.subcategories)
        if self.activeListId and not any(item.id == self.activeListId for item in self.lists):
            raise ValueError("activeListId does not refer to an existing list")
        return self


class SnapshotWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expectedRevision: str = Field(pattern=r"^[a-f0-9]{64}$")
    document: AppDocument
