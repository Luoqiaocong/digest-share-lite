from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator

type SourceType = Literal["book", "podcast", "article", "note"]


def _blank_to_none(v: object) -> object:
    if isinstance(v, str) and not v.strip():
        return None
    return v


class DigestPayload(BaseModel):
    summary: Annotated[str, Field(min_length=1)]
    key_points: list[str] = Field(default_factory=list)
    quotes: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)


class CreateCardRequest(BaseModel):
    title: Annotated[str, Field(min_length=1)]
    source_type: SourceType
    source_url: HttpUrl | None = None
    payload: DigestPayload


class CreateCardResponse(CreateCardRequest):
    id: int
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


# -----------------------------------------------------------------------------


class CreateShareRequest(BaseModel):
    password: Annotated[str | None, Field(min_length=4, max_length=32)] = None
    expires_at: datetime | None = None

    @field_validator("password", mode="before")
    @classmethod
    def normalize_password(cls, v: object) -> object:
        return _blank_to_none(v)


class CreateShareResponse(BaseModel):
    id: int
    card_id: int
    token: str
    url: HttpUrl
    has_password: bool
    expires_at: datetime | None = None
    view_count: int
    created_at: datetime


class ShareInspectResponse(BaseModel):
    available: bool
    requires_password: bool
    reason: str | None = None
    title: str | None = None
    source_type: SourceType | None = None


class UnlockShareRequest(BaseModel):
    password: str | None = None

    @field_validator("password", mode="before")
    @classmethod
    def normalize_password(cls, v: object) -> object:
        return _blank_to_none(v)
