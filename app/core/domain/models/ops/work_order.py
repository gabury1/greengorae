"""domain · Entity — 작업서(설치 오더).

설치 SOP 2·3단계가 다루는 작업서 한 건. 식별자로 추적되고 예약(`SCHEDULED`)에서
완료·취소 중 하나로 전이한다. **되돌리는 전이는 없다** — 완료·취소는 둘 다 종착이고,
닫힌 것을 다시 예약으로 여는 메서드를 두지 않는다. 그래서 이 엔티티의 판정은 하나뿐이다:
"아직 예약 상태인가"(`can_complete`/`can_cancel` 이 같은 답을 내는 이유다).

**판정도 실행도 여기다(2026-08-02).** 저장소 정본 U(`PostgresWorkOrderRepository.update`)
가 `FOR UPDATE` 로 잠근 행에서 이 엔티티를 세우고 `complete()`/`cancel()` 을 콜백으로
태운다 — 상태 전이는 그 메서드 안에서 일어나고, 저장소는 그 결과를 통짜로 되쓴다.
잠금을 쥔 채 전이한다는 제약(`Store` 의 F-3 과 같은 자리)은 그대로다. 달라진 것은
그 잠금을 여는 자리가 저장소 메서드가 아니라 `UnitOfWork` 라는 것이고, 그래서 매장 승격
(ONBOARDING→ACTIVE)이 usecase 로 나가면서도 같은 트랜잭션 안에 남는다.

전 판본은 판정만 회수돼 있었다(2026-07-31, `row.status != "SCHEDULED"` 를 걷은 판).
그때 실행이 저장소에 남은 근거로 "usecase 로 빼면 TOCTOU 가 되살아난다" 를 적었는데,
그 근거가 겨냥한 것은 **트랜잭션이 갈리는 것**이지 실행의 위치가 아니었다.

NOTE 닫는 시각(`completed_at`/`canceled_at`)은 DB 시계(`func.now()`)이고 **그대로 둔다.**
`complete()`/`cancel()` 의 `now` 인자가 저장에 도달하지 않는 이유다 — 저장소
(`PostgresWorkOrderRepository.update`)는 이 엔티티가 **어느 시각 컬럼을 채웠는지**만
읽고(`_stamp`), 값은 `func.now()` 로 직접 찍는다. 즉 회수된 것은 "완료면 completed_at,
취소면 canceled_at" 이라는 **짝짓기**이지 시각 자체가 아니다.

시각 주입 규약은 P1-b 에서 확정됐고(`app/common/clock.py`), 그 §6 판정은 **이 자리도
DB 시계 유지**다 — "규약이 서면 앱 시계로 옮긴다"가 아니라 여기가 종착지다. 이 `now`
를 `.values()` 로 이으면 같은 UPDATE 안의 `updated_at` 과 같은 행의 `created_at`
(둘 다 DB 시계)이 닫는 시각 하나와 갈린다(판정 (c)). `created_at` 은 목록 정렬 키라
그쪽도 DB 시계로 못박혀 있다(판정 (b), 저장소 원자 `schedule` 주석).

NOTE **여는 시각도 같다(2026-08-01).** `schedule()` 은 `created_at`/`updated_at` 을
채워 엔티티를 세우지만, 저장소는 그 둘을 `.values()` 에 **안 넣고**
`server_default now()`(DB 시계)를 받는다. 즉 이 엔티티는 **시각을 들고 오되 저장을
지시하지 않는다** — 시각이 필드인 이유는 그것이 엔티티의 불변식이기 때문이다.
`schedule` 의 `now` 는 프로덕션에서 usecase 의 주입 시계(`CreateWorkOrderUsecase.
clock`)에서 오고, 저장된 행의 `created_at` 과는 **다른 값일 수 있다.**
그래서 이 엔티티가 저장을 지시하는 것은 `id`(uuid7) · `store_id` · `installer_name`(trim) ·
`installer_phone` · `scheduled_date` · `status`(SCHEDULED) · `note` 다.
`store_id` 가 이 목록에 있는 것이 중요하다 — 포트가 그것을 별도 인자로 두지 않는 근거이고
(두 개면 갈려서 작업서 행과 장치 스냅샷 경계 술어가 서로 다른 매장을 가리킬 수 있다),
어댑터 `.values()` 의 키가 정확히 이 집합이다. **개수를 세지 말고 `.values()` 와 대조하라.**

그 `.values()` 쪽은 이제 산문이 아니라 래칫이 스키마와 맞댄다 —
`tests/unit/test_orm_conventions.py` 의 `_ATOMIC_CREATE_SLOTS` 등록부와
`test_atomic_create_names_every_column_but_the_db_owned_ones`. NOTE **남은 창**: 그 래칫이
재는 것은 `.values()` 키 집합이지 **위 산문 목록이 아니다.** 둘이 갈리면 래칫은 초록이고
이 문단만 낡는다 — 컬럼을 더하거나 뺄 때 여기도 같이 고쳐라.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import ClassVar, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from uuid6 import uuid7

from app.common.error import AppException, OpsErrorCode
from app.core.domain.models.ops.enums.work_order_status import WorkOrderStatus


class WorkOrder(BaseModel):
    model_config = ConfigDict(validate_default=True, validate_assignment=True)

    # 저장 제약과 짝 — `ck_work_orders_installer_name`(공백 금지·100자) ·
    # `_installer_phone_len`(32자) · `_note_len`(500자).
    # 2026-08-01: 생성 경로가 `schedule` 을 타면서 **앱을 거치는 쓰기는 여기를 지난다.**
    # 다만 채널 DTO(`CreateWorkOrderRequest`)가 같은 세 상한을 먼저 걸고 있어, wire
    # 경로에서 이 세 상수가 실제로 거절을 내는 일은 오늘 없다 — 정본은 여기고 DTO 가
    # 사본이다. 앱 밖 쓰기(마이그레이션·psql)는 여전히 DB CHECK 만이 막는다.
    INSTALLER_NAME_MAX_LENGTH: ClassVar[int] = 100
    INSTALLER_PHONE_MAX_LENGTH: ClassVar[int] = 32
    NOTE_MAX_LENGTH: ClassVar[int] = 500

    id: UUID
    store_id: UUID
    installer_name: str
    installer_phone: Optional[str] = None
    scheduled_date: date
    status: WorkOrderStatus = WorkOrderStatus.SCHEDULED
    note: Optional[str] = None
    completed_at: Optional[datetime] = None
    canceled_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime

    # ── 생성 ────────────────────────────────────────────────────────────────

    @classmethod
    def schedule(
        cls,
        *,
        store_id: UUID,
        installer_name: str,
        installer_phone: str | None,
        scheduled_date: date,
        note: str | None,
        now: datetime,
    ) -> WorkOrder:
        """작업서를 예약한다. **예약 상태로 태어난다.** 식별자는 여기서 만든다.

        Args:
            store_id: 이 작업서가 딸린 매장.
            installer_name: 설치 기사 이름. 앞뒤 공백을 걷어내고 담으며, 걷어낸 뒤 비었거나
                `INSTALLER_NAME_MAX_LENGTH` 를 넘으면 거절한다.
            installer_phone: 설치 기사 연락처. 생략할 수 있고, 주면 `INSTALLER_PHONE_MAX_LENGTH`
                이하여야 한다. 표기 형식은 보지 않는다.
            scheduled_date: 설치 예정일. 과거·미래를 가리지 않는다.
            note: 메모. 생략할 수 있고, 주면 `NOTE_MAX_LENGTH` 이하여야 한다.
            now: 세우는 시각. `created_at`/`updated_at` 에 담기지만 **저장을 지시하지 않는다**
                (파일 주석 참조) — 저장된 행의 값과 다를 수 있다.
        Returns:
            SCHEDULED 상태의 새 작업서. 닫는 시각 둘(`completed_at`/`canceled_at`)은 비어 있다.
        Raises:
            AppException: installer_name 이 공백뿐이거나 상한을 넘으면, 또는
                installer_phone·note 가 상한을 넘으면
                OpsErrorCode.WORK_ORDER_FIELD_INVALID.
        """
        # 문자열이 아니면 `.strip()` 이 AttributeError(500) 를 낸다 — 업무 실패로 돌린다
        # (`Aircon._clean_required` 와 같은 방어). 시그니처가 `str` 이라 wire 경로에는
        # 안 오지만, DTO 를 안 거치는 호출자에게 답이 500 이면 원인을 못 가린다.
        cleaned_name = installer_name.strip() if isinstance(installer_name, str) else ""
        if not cleaned_name or len(cleaned_name) > cls.INSTALLER_NAME_MAX_LENGTH:
            raise AppException(OpsErrorCode.WORK_ORDER_FIELD_INVALID)
        if installer_phone is not None and len(installer_phone) > cls.INSTALLER_PHONE_MAX_LENGTH:
            raise AppException(OpsErrorCode.WORK_ORDER_FIELD_INVALID)
        if note is not None and len(note) > cls.NOTE_MAX_LENGTH:
            raise AppException(OpsErrorCode.WORK_ORDER_FIELD_INVALID)

        return cls(
            id=uuid7(),
            store_id=store_id,
            installer_name=cleaned_name,
            installer_phone=installer_phone,
            scheduled_date=scheduled_date,
            status=WorkOrderStatus.SCHEDULED,
            note=note,
            created_at=now,
            updated_at=now,
        )

    # ── 질문 ──────────────────────────────────────────────────────────────

    def can_complete(self) -> bool:
        """완료로 갈 수 있나. 예약 상태만 닫을 수 있다.

        Returns:
            예약(SCHEDULED)이면 참. 되살리는 전이가 없으므로 한 번 거짓이 되면 다시 참이
            되지 않는다.
        """
        return self.status is WorkOrderStatus.SCHEDULED

    def can_cancel(self) -> bool:
        """취소로 갈 수 있나(`can_complete` 와 같은 판정).

        Returns:
            `can_complete` 와 언제나 같은 값. 두 종착이 같은 문 하나를 나눠 쓴다.
        """
        return self.status is WorkOrderStatus.SCHEDULED

    # ── 상태 변경 ─────────────────────────────────────────────────────────

    def complete(self, *, now: datetime) -> None:
        """완료로 닫는다.

        `status`·`completed_at`·`updated_at` 을 제자리에서 바꾼다. **되돌릴 수 없다** —
        닫힌 것을 다시 예약으로 여는 전이는 없다.

        Args:
            now: 닫는 시각. `completed_at`/`updated_at` 에 담기지만 저장에는 도달하지
                않는다 — 저장소는 **어느 시각 컬럼을 채웠는지**만 읽고 값은 DB 시계로
                찍는다(파일 주석 참조).
        Raises:
            AppException: 이미 닫힌 작업서면 OpsErrorCode.WORK_ORDER_ALREADY_CLOSED.
        """
        if not self.can_complete():
            raise AppException(OpsErrorCode.WORK_ORDER_ALREADY_CLOSED)
        self.status = WorkOrderStatus.COMPLETED
        self.completed_at = now
        self.updated_at = now

    def cancel(self, *, now: datetime) -> None:
        """취소로 닫는다(`complete` 와 같은 근거).

        `status`·`canceled_at`·`updated_at` 을 제자리에서 바꾼다. **되돌릴 수 없다.**

        Args:
            now: 닫는 시각. `complete` 의 `now` 와 같은 대우다 — 채운 컬럼만 저장소가
                읽고 값은 DB 시계로 찍힌다.
        Raises:
            AppException: 이미 닫힌 작업서면 OpsErrorCode.WORK_ORDER_ALREADY_CLOSED.
        """
        if not self.can_cancel():
            raise AppException(OpsErrorCode.WORK_ORDER_ALREADY_CLOSED)
        self.status = WorkOrderStatus.CANCELED
        self.canceled_at = now
        self.updated_at = now
