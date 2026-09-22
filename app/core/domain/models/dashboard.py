"""대시보드 도메인 모델 — 계산 결과와 명령 결과 값객체."""

from typing import Optional

from pydantic import BaseModel


class DashboardSavingsEstimate(BaseModel):
    period: str
    estimated_kwh: Optional[float] = None
    avoided_runtime_min: Optional[int] = None
    assumed_power_kw: Optional[float] = None
    ac_count: int
    confidence: str
    method: str
    basis: str
    # 실계량 여부: True면 실측 전력, False면 정격기반 추정 — 신뢰도 해석의 분기점.
    is_metered: bool
