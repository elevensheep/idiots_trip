"""위치와 모임의 공개 계약. 다른 참여자의 정밀 위치는 공개하지 않는다."""

from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator

Purpose = Literal["restaurant", "cafe", "activity", "sightseeing", "any", "custom"]
FiniteFloat = Annotated[float, Field(allow_inf_nan=False, strict=True)]


class Location(BaseModel):
    model_config = ConfigDict(extra="forbid")
    latitude: Annotated[FiniteFloat, Field(ge=-90, le=90)]
    longitude: Annotated[FiniteFloat, Field(ge=-180, le=180)]
    accuracy_meters: Annotated[FiniteFloat, Field(ge=0)]
    measured_at: AwareDatetime


class Context(BaseModel):
    model_config = ConfigDict(extra="forbid")
    purpose: Purpose = "any"
    constraints: str | None = Field(default=None, max_length=500)
    custom_purpose: str | None = Field(default=None, min_length=1, max_length=100)

    @model_validator(mode="after")
    def validate_custom_purpose(self) -> Self:
        if self.purpose == "custom":
            if self.custom_purpose is None or not self.custom_purpose.strip():
                raise ValueError("직접 입력 목적에는 설명이 필요합니다.")
        elif self.custom_purpose is not None:
            raise ValueError("직접 입력 목적에서만 설명을 사용하세요.")
        return self


class CreateMeeting(Context):
    location: Location


class UpdateContext(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: int = Field(gt=0, strict=True)
    purpose: Purpose | None = None
    constraints: str | None = Field(default=None, max_length=500)
    custom_purpose: str | None = Field(default=None, min_length=1, max_length=100)

    @field_validator("purpose")
    @classmethod
    def purpose_cannot_be_cleared(cls, value):
        if value is None:
            raise ValueError("목적을 null로 지울 수 없습니다.")
        return value


class JoinMeeting(BaseModel):
    model_config = ConfigDict(extra="forbid")
    invite_token: str = Field(min_length=16, max_length=256, repr=False)
    location: Location


class BaseLocation(BaseModel):
    latitude: float
    longitude: float


class MemberView(BaseModel):
    user_id: UUID
    display_name: str
    active: bool
    gps_ready: bool


class MeetingView(BaseModel):
    id: UUID
    trip_id: UUID
    owner_id: UUID
    purpose: Purpose
    constraints: str | None
    custom_purpose: str | None
    version: int
    base_location: BaseLocation
    members: list[MemberView]
    my_location: Location


class InviteView(BaseModel):
    invite_token: str = Field(repr=False)
    expires_at: datetime
