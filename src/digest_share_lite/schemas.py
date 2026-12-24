from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator

type SourceType = Literal["book", "podcast", "article", "note"]
type ExtractionStrategy = Literal["tool_call", "prompt_fallback"]


def _blank_to_none(value: object) -> object:
    if isinstance(value, str) and not value.strip():
        return None
    return value


class DigestPayload(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    summary: Annotated[str, Field(min_length=1)]
    key_points: list[str] = Field(default_factory=list)
    quotes: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)


class CardRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    title: Annotated[str, Field(min_length=1, max_length=200)]
    source_type: SourceType
    source_url: HttpUrl | None = None
    payload: DigestPayload


class CardResponse(CardRequest):
    id: int
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


# -----------------------------------------------------------------------------


class ShareRequest(BaseModel):
    password: Annotated[str | None, Field(min_length=4, max_length=32)] = None
    expires_in_days: Annotated[int | None, Field(ge=1, le=365)] = None
    max_views: Annotated[int | None, Field(ge=1, le=1000)] = None

    @field_validator("password", mode="before")
    @classmethod
    def normalize_password(cls, value: object) -> object:
        return _blank_to_none(value)

class ShareResponseBase(BaseModel):
    id: int
    card_id: int
    token: str
    expires_at: datetime | None = None
    view_count: int
    created_at: datetime
    max_views: Annotated[int | None, Field(ge=1, le=1000)] = None
    
    model_config = ConfigDict(from_attributes=True)

class ShareResponse(ShareResponseBase):
    url: HttpUrl
    has_password: bool
    
    model_config = ConfigDict(from_attributes=True)


class ShareInspectResponse(BaseModel):
    available: bool
    requires_password: bool=False
    reason: str | None = None
    title: str | None = None
    source_type: SourceType | None = None


class UnlockShareRequest(BaseModel):
    password: str | None = None

    @field_validator("password", mode="before")
    @classmethod
    def normalize_password(cls, value: object) -> object:
        return _blank_to_none(value)


class SharedCardResponse(BaseModel):
    card: CardResponse
    view_count: int


# -----------------------------------------------------------------------------


class ExtractCardRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    raw_text: Annotated[str, Field(min_length=10, max_length=20000)]
    source_type: SourceType | None = None
    source_url: HttpUrl | None = None


class ExtractCardResponse(BaseModel):
    card: CardRequest
    strategy: ExtractionStrategy
    attempts: int
    warnings: list[str] = Field(default_factory=list)