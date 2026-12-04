"""정보 수집 그래프의 입력·도구 결과·상태."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, TypedDict

from pydantic import BaseModel, Field

from trip_app.agents.graph.common.status import GraphStatus

Source = Literal["maps", "search"]


@dataclass(frozen=True, slots=True)
class RecommendationContext:
    purpose: str
    custom_purpose: str | None
    constraints: str | None
    latitude: float
    longitude: float


class SourceCandidate(BaseModel):
    title: str = Field(min_length=1, max_length=240)
    source_url: str = Field(min_length=1, max_length=2048)


class MapsGrounding(BaseModel):
    summary: str
    source_urls: list[str]


class Candidate(SourceCandidate):
    source: Source
    retrieved_at: datetime


Provider = Callable[[RecommendationContext], Awaitable[list[SourceCandidate]]]


MapsProvider = Callable[[RecommendationContext], Awaitable[MapsGrounding]]


class InformationState(TypedDict, total=False):
    context: RecommendationContext
    maps: MapsGrounding | None
    maps_failed: bool
    search: list[Candidate] | None
    search_failed: bool
    selected: set[str]
    selection_failed: bool
    candidates: list[Candidate]
    failed_sources: list[Source]
    status: GraphStatus
