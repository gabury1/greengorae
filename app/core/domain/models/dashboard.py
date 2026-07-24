"""대시보드 도메인 모델 — 계산 결과와 명령 결과 값객체.

목적: 조회 투영이 아닌 것만 남긴다 — 도메인 서비스가 계산해 내는 절감량 추정
      (DashboardSavingsEstimate)과 수동제어 usecase가 조립하는 명령 결과
      (DashboardManualControlResult).
핵심책임: 필드·타입·기본값만 규정. 계산·판정·I/O는 전혀 하지 않는다(순수 데이터).
주요 협력자: 없음(도메인 최심부). 조회 전용 read model(StoreDetailView 등)은
      ports/read_models/dashboard.py에 있다.
"""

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


class DashboardManualControlResult(BaseModel):
    control_request_id: str
    command_id: str
    status: str
