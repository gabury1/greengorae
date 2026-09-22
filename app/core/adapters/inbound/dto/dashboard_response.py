"""대시보드/관리자 HTTP API의 응답 body 계약(DTO) 모음."""

from typing import Generic, Literal, TypeVar

from pydantic import BaseModel


DataT = TypeVar("DataT")


# 성공 응답의 공통 봉투(envelope). Generic으로 어떤 data DTO든 감싸 status/message 형태를 통일.
class SuccessResponse(BaseModel, Generic[DataT]):
    status: Literal[200] = 200  # 리터럴 200으로 고정 — 성공 봉투임을 스키마 레벨에서 못박음
    data: DataT
    message: None = None


class ManualControlResponse(BaseModel):
    control_request_id: str
    command_id: str
    status: str


# ── 스케줄 / 오버라이드 응답 DTO ──────────────────────────────────────────
