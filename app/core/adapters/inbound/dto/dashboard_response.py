"""대시보드/관리자 HTTP API의 응답 body 계약(DTO) 모음.

목적: 유스케이스가 반환한 도메인/조회 결과를 클라이언트로 내보낼 JSON 형태로 고정한다.
핵심책임: 노출 필드·타입·선택성(Optional)·중첩 구조를 Pydantic 모델로 선언하는 것뿐 —
    변환/조율/직렬화 실행은 여기서 하지 않고 라우터 계층의 success()/jsonable_encoder가 담당.
주요 협력자: 이 DTO들을 SuccessResponse[...] 로 감싸 반환하는 inbound 라우터,
    그리고 이 형태로 매핑되는 원천인 도메인 엔티티(Aircon, Store, Membership 등).
    외부 계약이라 fixture(wire snapshot)로 형태가 고정된다.
"""

from datetime import datetime
from typing import Generic, Literal, Optional, TypeVar
from uuid import UUID

from pydantic import BaseModel

from app.core.application.device.result import CommandLogResult, SensorReadingLogResult


DataT = TypeVar("DataT")


# 성공 응답의 공통 봉투(envelope). Generic으로 어떤 data DTO든 감싸 status/message 형태를 통일.
class SuccessResponse(BaseModel, Generic[DataT]):
    status: Literal[200] = 200  # 리터럴 200으로 고정 — 성공 봉투임을 스키마 레벨에서 못박음
    data: DataT
    message: None = None


class StoreInvitationResponse(BaseModel):
    store_id: UUID
    connection_key: str
    invite_role: str
    expires_at: datetime


class StoreInvitationRevokedResponse(BaseModel):
    store_id: UUID
    invite_role: str
    revoked_count: int


class SensorReadingLogsResponse(BaseModel):
    # 항목은 응용이 조립한다(`SensorReadingLogResult`) — 이 봉투는 페이지 모양만 진다.
    items: list[SensorReadingLogResult]
    next_cursor: Optional[str] = None  # 커서 페이지네이션 — None이면 마지막 페이지


class CommandLogsResponse(BaseModel):
    # 항목은 응용이 조립한다(`CommandLogResult`) — 만료 표시 판정도 그쪽이 태운다.
    items: list[CommandLogResult]
    next_cursor: Optional[str] = None


class ManualControlResponse(BaseModel):
    control_request_id: str
    command_id: str
    status: str


# ── 스케줄 / 오버라이드 응답 DTO ──────────────────────────────────────────
