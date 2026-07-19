#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Domain · Model   [폴더: domain/models]
# 왜 이 레이어인가: 매장 냉방 제어의 물리 자산(에어컨·허브·노드)을 표현하는 순수 엔티티/값객체를
#   정의만 한다. I/O·DB·MQTT·유스케이스 조율 로직이 전혀 없고, 필드와 기본값·불변 개념만 담는다.
#   프레임워크(FastAPI/SQLAlchemy)를 갈아끼워도 바뀌지 않는 '장비'라는 사업 개념의 핵이라 도메인 모델.
# 의존 규칙: domain은 안쪽 끝 — 바깥(ports/application/adapters)을 절대 import하지 않는다. 화살표는 모두 이 레이어로 들어온다.
# 경계 점검: ✅ 인프라·어댑터·포트 import 0. stdlib(datetime/decimal/typing/uuid) + pydantic(직렬화/검증용 데이터 모델링
#   라이브러리, I/O 아님)만 사용 — DB세션·HTTP클라이언트·MQTT 등 구체 인프라를 참조하지 않아 도메인 순수성 유지.
#═══════════════════════════════════════════════════════
"""냉방 제어 대상 물리 자산의 도메인 모델.

핵심 책임:
  - Aircon: 매장에 설치된 에어컨 유닛(브랜드/프로토콜/정격출력 등 제어에 필요한 식별·사양 정보).
  - Hub:    현장 게이트웨이. 소속 노드들을 물고 서버와 통신하는 물리 허브.
  - Node:   센서/액추에이터 단위. 특정 에어컨·허브에 매여 존별 온도 제어의 말단이 된다.

협력자: 그 자체로는 협력자 없음(순수 데이터). Application 유스케이스와 Outbound 어댑터(리포지토리)가
        이 타입을 생성·조회·전달하는 공용 계약으로 소비한다. 이 파일은 누구도 호출하지 않는다.
"""
from pydantic import BaseModel
from datetime import datetime
from decimal import Decimal
from typing import Optional
from uuid import UUID


class Aircon(BaseModel):
    id: UUID
    store_id: UUID
    name: str
    brand: str
    protocol: str
    model: Optional[str] = None
    rated_kw: Optional[Decimal] = None  # 정격 냉방출력(kW). 금전 정밀도가 아니라도 반올림 오차 회피 위해 Decimal
    install_location: Optional[str] = None
    status: str = "ACTIVE"  # 신규 에어컨은 바로 가동 대상 — 기본 ACTIVE
    created_at: datetime
    updated_at: datetime


class Hub(BaseModel):
    id: UUID
    store_id: Optional[UUID] = None  # 프로비저닝 단계엔 매장 미배정 가능 → Optional
    name: str
    mac_address: str
    firmware_version: Optional[str] = None
    ip_address: Optional[str] = None
    status: str = "PROVISIONING"  # 등록 직후엔 아직 매장/노드 미확정 상태로 출발
    node_count: int = 0  # 소속 노드 수 — 목록 조회 시 채워진다 (BE6)
    last_seen_at: Optional[datetime] = None  # 미접속 허브는 None으로 온라인 판정 기준이 됨
    created_at: datetime
    updated_at: datetime


class Node(BaseModel):
    id: UUID
    aircon_id: Optional[UUID] = None  # 아직 에어컨에 매핑 안 된 노드 허용 → Optional
    hub_id: UUID
    name: Optional[str] = None
    mac_address: str
    node_type: str
    firmware_version: str
    install_location: Optional[str] = None
    install_note: Optional[str] = None
    setpoint_offset: float = 0.0  # TG-159: 존(센서)별 목표온도 오프셋(℃). base setpoint에 가산. 기본 0=무회귀
    status: str = "PROVISIONING"  # Hub와 동일하게 등록 초기 상태
    last_seen_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime
