"""공개 사용자·세션 계약."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

DisplayName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]


class GuestSessionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    display_name: DisplayName


class UserView(BaseModel):
    id: UUID
    display_name: str


class SessionIssued(BaseModel):
    access_token: str = Field(repr=False)
    token_type: Literal["bearer"] = "bearer"
    expires_at: datetime
    user: UserView
