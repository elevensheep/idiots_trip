from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from trip_app.agents.graph import MapsGrounding, Source


class CandidateView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    title: str
    source_url: str
    source: Source
    retrieved_at: datetime


class RecommendationView(BaseModel):
    id: UUID
    meeting_id: UUID
    meeting_version: int
    purpose: str
    status: Literal["running", "succeeded", "insufficient_candidates", "tool_failed", "stale"]
    failed_sources: list[Source]
    candidates: list[CandidateView]
    maps_preview: MapsGrounding | None = None
    started_at: datetime
    finished_at: datetime | None
