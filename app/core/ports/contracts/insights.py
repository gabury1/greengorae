"""ports · View — 절감량 추정의 입력 투영.

경계: `저장소 → 도메인`. `InsightsQueries.get_savings_estimate_inputs` 가 만들고
`savings_estimate_service.estimate` 가 받아 kWh 를 낸다 — **응용이 아니라 도메인 서비스가
소비하는 드문 자리다.** 산식이 후보별 `rated_kw` 편차를 반영해야 해서, 합산된 숫자가 아니라
후보 목록 자체를 받아야 하기 때문이다.

- 순수 투영이다. 검증기를 두지 않는다.
- **결측이 정상이다.** `avoided_runtime_min`·`rated_kw` 는 자동제어 판단이 아직 ACK 되지
  않았거나 에어컨 정격이 등록되지 않았으면 빈다. 그 경우 산식이 확신도를
  `insufficient_data` 로 낮춘다 — 여기서 기본값을 채워 넣으면 그 판정이 사라진다.
"""

from typing import Optional

from pydantic import BaseModel


class SavingsCandidateView(BaseModel):
    aircon_id: str
    decided_action: str
    avoided_runtime_min: Optional[int] = None
    rated_kw: Optional[float] = None


class SavingsEstimateInputsView(BaseModel):
    active_ac_count: int
    candidates: list[SavingsCandidateView] = []
