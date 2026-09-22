"""장비 설정 인바운드 REST 요청 DTO."""

from pydantic import BaseModel, Field

from app.core.domain.models.device.node import Node


_MIN_INTERVAL, _MAX_INTERVAL = Node.REPORT_INTERVAL_LIMITS


class SetProtocolRequest(BaseModel):
    # 지원 목록 판정은 도메인이 진다(`Aircon.ensure_protocol`) — 채널은 형식만 본다.
    protocol: str


class SetIntervalRequest(BaseModel):
    interval_sec: int = Field(ge=_MIN_INTERVAL, le=_MAX_INTERVAL)
