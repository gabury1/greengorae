"""장비 설정 인바운드 REST 요청 DTO.

값 범위의 **정본은 도메인이다** — 여기서 리터럴로 다시 적으면 같은 위반이 채널에서는
422, 도메인에서는 AppException 으로 갈린다(격자 §4 가 세던 복제가 바로 이것이다).
채널이 먼저 걸러 주는 것은 좋지만, 그 기준은 도메인에서 가져온다.
"""

from pydantic import BaseModel, Field

from app.core.domain.models.device.node import Node


_MIN_INTERVAL, _MAX_INTERVAL = Node.REPORT_INTERVAL_LIMITS


class SetProtocolRequest(BaseModel):
    # 지원 목록 판정은 도메인이 진다(`Aircon.ensure_protocol`) — 채널은 형식만 본다.
    protocol: str


class SetIntervalRequest(BaseModel):
    interval_sec: int = Field(ge=_MIN_INTERVAL, le=_MAX_INTERVAL)
