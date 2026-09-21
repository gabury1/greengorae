"""ports · View — 절감량 추정의 입력 투영."""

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
