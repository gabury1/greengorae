"""domain/models/ops — WorkOrder 엔티티가 흡수한 규칙 테스트.

작업서는 지금까지 **엔티티 자체가 없었다** — 어휘(`WorkOrderStatus`)만 있고 "닫을 수
있나"는 저장소가 `row.status != "SCHEDULED"` 로 직접 판정하고 있었다. DB CHECK
(`ck_work_orders_installer_name` 등)와 짝인 길이 제약도 채널(DTO)에만 있었다.

NOTE 완료·취소 실행은 오늘 배선하지 않는다 — 저장소가 `FOR UPDATE` 로 작업서 행을 잠근
채 매장 승격까지 한 트랜잭션에서 처리한다(Store 의 F-3 과 같은 제약). 엔티티는 "갈 수
있나"를 답하는 정본 자리만 먼저 잡아 둔다.
"""

from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.common.error import AppException, OpsErrorCode
from app.core.domain.models.ops.enums.work_order_status import WorkOrderStatus
from app.core.domain.models.ops.work_order import WorkOrder


NOW = datetime(2026, 7, 30, 12, 0, tzinfo=timezone.utc)
LATER = NOW + timedelta(minutes=1)
STORE_ID = uuid4()


def _order(**overrides) -> WorkOrder:
    order = WorkOrder.schedule(
        store_id=STORE_ID,
        installer_name="김설치",
        installer_phone="010-1234-5678",
        scheduled_date=date(2026, 8, 1),
        note=None,
        now=NOW,
    )
    return order.model_copy(update=overrides) if overrides else order


class TestSchedule:
    def test_예약_상태로_태어난다(self):
        order = _order()
        assert order.status is WorkOrderStatus.SCHEDULED
        assert order.completed_at is None
        assert order.canceled_at is None

    def test_식별자는_스스로_만든다(self):
        assert _order().id != _order().id

    def test_설치자_이름이_공백뿐이면_거부한다(self):
        with pytest.raises(AppException) as exc:
            WorkOrder.schedule(
                store_id=STORE_ID,
                installer_name="   ",
                installer_phone=None,
                scheduled_date=date(2026, 8, 1),
                note=None,
                now=NOW,
            )
        assert exc.value.error_code is OpsErrorCode.WORK_ORDER_FIELD_INVALID

    def test_설치자_이름_상한을_넘으면_거부한다(self):
        with pytest.raises(AppException) as exc:
            WorkOrder.schedule(
                store_id=STORE_ID,
                installer_name="가" * 101,
                installer_phone=None,
                scheduled_date=date(2026, 8, 1),
                note=None,
                now=NOW,
            )
        assert exc.value.error_code is OpsErrorCode.WORK_ORDER_FIELD_INVALID

    def test_전화번호와_메모는_생략할_수_있다(self):
        order = _order(installer_phone=None)
        assert order.installer_phone is None

    def test_전화번호_상한을_넘으면_거부한다(self):
        with pytest.raises(AppException):
            WorkOrder.schedule(
                store_id=STORE_ID,
                installer_name="김설치",
                installer_phone="0" * 33,
                scheduled_date=date(2026, 8, 1),
                note=None,
                now=NOW,
            )

    def test_메모_상한을_넘으면_거부한다(self):
        with pytest.raises(AppException):
            WorkOrder.schedule(
                store_id=STORE_ID,
                installer_name="김설치",
                installer_phone=None,
                scheduled_date=date(2026, 8, 1),
                note="가" * 501,
                now=NOW,
            )


class TestClosable:
    def test_예약_상태는_닫을_수_있다(self):
        order = _order()
        assert order.can_complete() is True
        assert order.can_cancel() is True

    def test_이미_완료된_것은_다시_못_닫는다(self):
        order = _order(status=WorkOrderStatus.COMPLETED)
        assert order.can_complete() is False
        assert order.can_cancel() is False

    def test_이미_취소된_것도_못_닫는다(self):
        order = _order(status=WorkOrderStatus.CANCELED)
        assert order.can_complete() is False
        assert order.can_cancel() is False


class TestComplete:
    def test_완료하면_시각이_찍힌다(self):
        order = _order()
        order.complete(now=LATER)
        assert order.status is WorkOrderStatus.COMPLETED
        assert order.completed_at == LATER

    def test_예약_상태가_아니면_거부한다(self):
        order = _order(status=WorkOrderStatus.CANCELED)
        with pytest.raises(AppException) as exc:
            order.complete(now=LATER)
        assert exc.value.error_code is OpsErrorCode.WORK_ORDER_ALREADY_CLOSED


class TestCancel:
    def test_취소하면_시각이_찍힌다(self):
        order = _order()
        order.cancel(now=LATER)
        assert order.status is WorkOrderStatus.CANCELED
        assert order.canceled_at == LATER

    def test_예약_상태가_아니면_거부한다(self):
        order = _order(status=WorkOrderStatus.COMPLETED)
        with pytest.raises(AppException) as exc:
            order.cancel(now=LATER)
        assert exc.value.error_code is OpsErrorCode.WORK_ORDER_ALREADY_CLOSED
