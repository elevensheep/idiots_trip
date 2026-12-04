from typing import Literal

from pydantic import BaseModel


class Liveness(BaseModel):
    status: Literal["ok"] = "ok"


class Readiness(BaseModel):
    status: Literal["ready"] = "ready"
    llm: Literal["configured", "unconfigured"]
    database: Literal["connected", "unconfigured"]
