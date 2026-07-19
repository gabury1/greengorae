#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Domain · Model   [폴더: domain/models]
# 왜 이 레이어인가: 에어컨 제어 사업의 핵심 개념(제어 판단·기기 명령·쾌적도 피드백·
#   대시보드 제어요청)을 순수 값객체로 '정의'만 한다. DB 저장/MQTT 발행/HTTP 같은
#   I/O도, 판정 로직도 없다 — 그래서 어댑터를 갈아끼워도 안 바뀌는 사업 개념의 핵이며
#   Domain·Model에 해당한다.
# 의존 규칙: domain은 안쪽 끝 — 바깥(application/adapters/ports) 어느 것도 import 금지.
# 경계 점검: ✅ import는 pydantic·datetime·decimal·typing·uuid뿐. adapters/application/
#   ports/sqlalchemy/fastapi 등 인프라·상위레이어 참조 0. (pydantic BaseModel은
#   프레임워크지만 순수 검증/직렬화 도구일 뿐 I/O 부작용이 없어 도메인 순수성은 유지됨.)
#═══════════════════════════════════════════════════════
"""제어 도메인 값객체 모음.

목적: tempio 에어컨 제어의 상태·이력을 표현하는 순수 엔티티/값객체를 정의한다.
핵심 책임: 제어 판단(ControlDecision), 기기로 나가는 명령(DeviceCommand),
    손님 쾌적도 피드백(ComfortFeedback), 대시보드발 수동 제어요청
    (DashboardAcControlRequest)의 데이터 형태와 기본값을 고정한다.
협력자: 이 모델들은 application 유스케이스와 outbound 어댑터(DB/MQTT)가 주고받는
    계약 데이터로 쓰인다 — 단, 이 파일 자신은 그들을 import하지 않는다(의존 역전).
"""

from pydantic import BaseModel
from datetime import datetime
from decimal import Decimal
from typing import Optional
from uuid import UUID


class ControlDecision(BaseModel):
    id: UUID
    store_id: UUID
    aircon_id: UUID
    policy_id: UUID
    cycle_at: datetime
    input_indoor_temp: Decimal
    # 실외/습도는 센서 미가용 매장이 있어 Optional — 판단은 실내온도만으로도 성립.
    input_outdoor_temp: Optional[Decimal] = None
    input_humidity: Optional[Decimal] = None
    target_temp: Decimal
    decided_action: str
    # 송풍/정지처럼 온도가 무의미한 액션이 있어 결정온도는 Optional.
    decided_temp: Optional[Decimal] = None
    reasoning: dict  # 판단 근거 스냅샷(자유형 dict) — 사후 감사/디버깅용.
    command_issued: bool = False  # 판단이 실제 명령 발행으로 이어졌는지 표시.
    created_at: datetime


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


class ComfortFeedback(BaseModel):
    id: UUID
    store_id: UUID
    member_id: UUID
    feedback_type: str  # 손님 반응("추워요"/"더워요" 등)의 종류.
    created_at: datetime


class DashboardAcControlRequest(BaseModel):
    id: UUID
    store_id: UUID
    aircon_id: UUID
    member_id: UUID
    payload: dict
    created_at: datetime
