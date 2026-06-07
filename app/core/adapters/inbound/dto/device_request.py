from pydantic import BaseModel, Field


class SetProtocolRequest(BaseModel):
    protocol: str


class SetIntervalRequest(BaseModel):
    interval_sec: int = Field(ge=5, le=3600)
