"""domain · Entity — 작업서(설치 오더)."""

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
    # 생성 경로가 `schedule` 을 타므로 **앱을 거치는 쓰기는 여기를 지난다.**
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
