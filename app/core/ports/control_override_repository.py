# ══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Ports · 계약   [폴더: ports]
# 왜 이 레이어인가: control_overrides 저장소의 인터페이스(ABC + @abstractmethod)를
#   '정의'만 하고 구현은 전혀 없다. 도메인/애플리케이션이 오버라이드를 어떻게 저장·조회·
#   상태전이할지 계약으로 선언해, 실제 Postgres 구현(driven 어댑터)에 대한 의존을 역전시킨다.
# 의존 규칙: ports는 순수 계약 — domain만 참조하고, 어댑터/인프라(sqlalchemy 등)는 몰라야 한다.
# 경계 점검: ✅ import는 abc·datetime·typing(표준) + app.core.domain.models.schedule.ControlOverride뿐.
#   구체 인프라(DB 세션·SQLAlchemy)나 어댑터 참조 없음 — 의존 역전의 축으로서 규칙 준수.
# ═══════════════════════════════════════════════════════
"""ControlOverrideRepository 포트 — control_overrides 테이블 CRUD + 상태전이 계약.

목적: 매장별 제어 오버라이드(수동 개입/예약)의 영속화·조회·수명주기 상태전이를
      추상 계약으로 규정하는 driven 포트.
핵심 책임: 단건/목록 조회, cancel·done 전이, 축 유니크를 보장하는 원자적 생성,
          tick마다의 만기 상태전이(scheduled→active, active→done).
주요 협력자:
  · 도메인 모델 ControlOverride (값을 주고받는 유일한 타입).
  · 구현체 PostgresControlOverrideRepository (outbound 어댑터, 이 계약을 실제 DB로 채움).
  · 애플리케이션 유스케이스가 이 포트에 의존해 오버라이드 흐름을 조율.
"""

from abc import ABC, abstractmethod
from datetime import datetime
from typing import Optional

from app.core.domain.models.schedule import ControlOverride


class ControlOverrideRepository(ABC):
    """매장별 오버라이드 CRUD 및 축 유니크 불변식 유지 계약.

    구현체: PostgresControlOverrideRepository.
    """

    @abstractmethod
    def get_by_id(self, override_id: str) -> Optional[ControlOverride]:
        """ID로 단건 조회. 없으면 None."""
        ...

    @abstractmethod
    def list_by_store_and_statuses(
        self,
        store_id: str,
        statuses: list[str],
    ) -> list[ControlOverride]:
        """store_id + status 목록 필터 조회. statuses=[] → 전체."""
        # WHY 빈 리스트를 '전체'로 규정: 호출부가 필터 없음을 별도 플래그 없이
        # 표현하도록 한 계약. 구현체는 이 관례를 반드시 따라야 한다.
        ...

    @abstractmethod
    def list_active_by_kinds(
        self,
        store_id: str,
        kinds: list[str],
    ) -> list[ControlOverride]:
        """store_id의 status='active' 오버라이드 중 kind가 kinds 안에 있는 것만 반환."""
        ...

    @abstractmethod
    def cancel(self, override_id: str) -> Optional[ControlOverride]:
        """단건을 status='cancelled'로 전이. 없으면 None."""
        ...

    @abstractmethod
    def mark_done(self, override_id: str) -> Optional[ControlOverride]:
        """단건을 status='done'으로 전이 (졸업 등 정상 완료). 없으면 None."""
        # WHY cancel과 done을 분리: 같은 종료라도 '취소(사용자 개입 철회)'와
        # '정상 완료(만료·졸업)'는 의미가 달라 이력·판정에서 구분돼야 한다.
        ...

    @abstractmethod
    def create_cancelling_axis(
        self,
        override: ControlOverride,
        axis_kinds: list[str],
    ) -> ControlOverride:
        """원자적 생성:
        1. axis_kinds 중 status='active'인 오버라이드를 'cancelled'로 전이 (축 유니크 보장).
        2. override를 INSERT.
        3. effective_from <= now(UTC)이면 즉시 status='active'로 전이.
        """
        # WHY 원자적(단일 트랜잭션) 요구: 한 축(axis)에 active 오버라이드가 둘 이상
        # 공존하면 제어 판정이 모순된다. 기존 active 취소 + 신규 삽입이 쪼개지면
        # 그 틈에 유니크 불변식이 깨질 수 있어, 계약 수준에서 원자성을 명시한다.
        ...

    @abstractmethod
    def transition_due_overrides(
        self,
        store_id: str,
        now: datetime,
    ) -> tuple[list[ControlOverride], list[ControlOverride]]:
        """tick마다 호출 — 만기된 상태전이를 단일 트랜잭션에서 원자적으로 실행.

        전이 규칙:
          · scheduled & effective_from <= now → active  (예약 발화)
          · active & effective_until is not None & effective_until <= now → done  (만료)

        Returns:
          (effective_active, newly_activated)
          effective_active: 전이 후 status='active'인 전체 목록
          newly_activated:  이 tick에 scheduled→active로 새로 전이된 것들만 (진입엣지 판정용)
        """
        # WHY now를 인자로 받나: 도메인/포트는 부작용 없는 순수 계약이라 시계를 직접
        # 읽지 않는다. 시간을 주입받아야 테스트로 전이 시점을 고정·재현할 수 있다.
        # WHY 반환을 둘로 쪼개나: 현재 active 전체(효과 적용용)와 '이번 tick 새 진입분'
        # (진입엣지 1회성 액션 트리거용)은 소비 목적이 달라 호출부가 둘을 필요로 한다.
        ...
