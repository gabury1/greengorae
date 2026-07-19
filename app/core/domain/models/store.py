#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Domain · Model   [폴더: domain/models]
# 왜 이 레이어인가: 매장(Store)과 매장 초대(StoreInvitation)라는 사업의 핵심 엔티티를
#   순수 데이터 구조로 정의만 한다. DB 조회·MQTT·HTTP 같은 부작용이나 유스케이스 조율이
#   전혀 없고, 프레임워크를 갈아끼워도 안 바뀔 "매장이란 무엇인가"의 개념을 담는다.
# 의존 규칙: domain은 아무것도 import하지 않는다(안쪽 최핵심). ports·application·adapters를
#   절대 참조하면 안 되고, 바깥 레이어들이 이 모델에 의존한다(화살표는 항상 안쪽으로).
# 경계 점검: ⚠️ ports/application/adapters 등 상위 레이어 참조는 0 — 그 축은 지켜짐.
#   다만 store.py:1 `from pydantic import BaseModel` 로 검증 프레임워크에 결합돼 있어
#   "프레임워크 의존 0"라는 순수 도메인 기준에는 어긋난다. 실무상 이 레포는 pydantic을
#   도메인 값객체 표현 도구로 허용하는 관례로 보이며(I/O가 아니라 형상 정의용), 진짜
#   순수를 원하면 @dataclass로 바꿔 BaseModel 의존을 끊는 방향이 정석이다.
#═══════════════════════════════════════════════════════
"""매장 도메인 모델.

목적: 그린고래 매장 제어 서버가 다루는 '매장' 및 '매장 초대' 개념을 값 구조로 고정한다.
핵심 책임:
  - Store: 매장의 식별·위치·유형·상태·면적·에어컨 수·영업시간 등 정적 속성 보유.
  - StoreInvitation: 매장 가입 초대 코드의 수명주기(만료·회수·사용) 상태 보유.
주요 협력자: 상위(application 유스케이스, adapters 저장소)가 이 모델을 조립/영속화하지만,
  이 파일 자체는 어떤 포트·인프라도 알지 못한다(단방향 의존의 종착점).
"""

from pydantic import BaseModel
from datetime import datetime
from decimal import Decimal
from typing import Optional
from uuid import UUID


class Store(BaseModel):
    id: UUID
    name: str
    address: str
    region: str
    store_type: str
    # 기본 상태: 매장 생성 직후엔 아직 셋업 전이라 ONBOARDING으로 시작(운영 전환은 상위 흐름 소관)
    status: str = "ONBOARDING"
    # 면적/영업시간은 온보딩 초기엔 미상일 수 있어 Optional — 없어도 매장은 성립
    floor_area_m2: Optional[Decimal] = None
    aircon_count: int = 0
    business_hours: Optional[dict] = None
    created_at: datetime
    updated_at: datetime


class StoreInvitation(BaseModel):
    id: UUID
    store_id: UUID
    # 초대 코드 원문이 아닌 해시만 보관 — 유출 시에도 코드 역산 불가(민감정보 보호)
    code_hash: str
    invite_role: str
    expires_at: datetime
    # revoked/used 는 아직 안 일어난 상태를 None으로 표현: 셋 다 초대의 서로 다른 종료 사유
    revoked_at: Optional[datetime] = None
    used_at: Optional[datetime] = None
    created_by_member_id: Optional[UUID] = None
    created_at: datetime
