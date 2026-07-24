"""제어 도메인 엔티티 — DeviceCommand.

목적: tempio 에어컨 제어의 상태·이력을 표현하는 순수 엔티티/값객체를 정의한다.
핵심 책임: 기기로 나가는 명령(DeviceCommand)의 데이터 형태와 기본값을 고정한다.
협력자: 이 모델들은 application 유스케이스와 outbound 어댑터(DB/MQTT)가 주고받는
    계약 데이터로 쓰인다 — 단, 이 파일 자신은 그들을 import하지 않는다(의존 역전).
"""

from pydantic import BaseModel
from datetime import datetime
from typing import Optional
from uuid import UUID


class DeviceCommand(BaseModel):
    id: UUID
    # 출처가 다양(제어 판단발/대시보드 수동/기타)해서 연결 FK들이 모두 Optional —
    # 어떤 명령은 decision에서, 어떤 명령은 특정 노드/허브/멤버에서만 유래한다.
    decision_id: Optional[UUID] = None
    aircon_id: Optional[UUID] = None
    node_id: Optional[UUID] = None
    hub_id: Optional[UUID] = None
    member_id: Optional[UUID] = None
    command_type: str
    payload: dict
    source: str
    status: str = "PENDING"  # 발행 직후 기본 상태 — 이후 SENT/ACKED 등으로 전이.
    # 발행·수신확인·만료 시각은 라이프사이클 진행에 따라 채워지므로 초기엔 비어 있음.
    sent_at: Optional[datetime] = None
    acked_at: Optional[datetime] = None
    expires_at: Optional[datetime] = None
    error_message: Optional[str] = None
    created_at: datetime
