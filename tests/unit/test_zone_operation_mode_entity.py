"""domain/models/zone — ZoneOperationMode 한 행의 불변식과 취소 전이 테스트.

모드 지시 **한 행만으로 답하는 것**을 재는 자리다. *"지금 어느 모드인가"* 는 행 하나로 못
답하므로 `tests/unit/test_zone_mode_service.py` 가 진다. 여기서 못박는 것은 셋이다.

1. **`effective_at` 과 `created_at` 이 갈려 있는가** — 둘을 한 칸으로 합치면 미래 예약이
   표현되지 않는다("8시간 뒤 자동" 이 지금 지시한 행이라 `created_at` 은 늘 과거다).
2. **취소가 멱등인가** — 사람이 화면에서 누르는 동작이라 더블클릭·새로고침으로 같은 요청이
   두 번 온다. 두 번째가 실패로 보이면 첫 번째가 안 먹은 줄 알고 또 누른다.
3. **naive datetime 이 도메인에 못 들어오는가** — 저장 CHECK 가 이 규칙을 안 막는다.
   naive 를 들이면 *"언제부터 효력"* 이 서버 로컬시간 가정에 따라 흔들려 복귀 예약이
   엉뚱한 시각에 발동한다(`ControlOverride` 가 같은 자리에 같은 방벽을 든다).
"""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.core.domain.models.zone.enums.operation_mode import OperationMode
from app.core.domain.models.zone.operation_mode import ZoneOperationMode


NOW = datetime(2026, 8, 21, 12, 0, tzinfo=timezone.utc)
LATER = NOW + timedelta(minutes=1)
ZONE_ID = uuid4()
MEMBER_ID = uuid4()


def _row(
    *,
    mode: OperationMode = OperationMode.MANUAL,
    effective_at: datetime = NOW,
    cancelled_at: datetime | None = None,
    created_at: datetime = NOW,
) -> ZoneOperationMode:
    return ZoneOperationMode(
        id=uuid4(),
        zone_id=ZONE_ID,
        mode=mode,
        effective_at=effective_at,
        cancelled_at=cancelled_at,
        actor_member_id=MEMBER_ID,
        created_at=created_at,
    )


class TestTwoTimeAxes:
    def test_효력_시각과_지시_시각이_따로_산다(self):
        # "8시간 뒤 자동" — 지금 지시했고(created_at) 효력은 미래다(effective_at).
        eight_hours_later = NOW + timedelta(hours=8)
        row = _row(mode=OperationMode.AUTO, effective_at=eight_hours_later, created_at=NOW)

        assert row.effective_at == eight_hours_later
        assert row.created_at == NOW

    def test_지시하지_않은_사람도_있다(self):
        # 이관·시스템이 만든 행은 누른 사람이 없다.
        row = ZoneOperationMode(
            id=uuid4(),
            zone_id=ZONE_ID,
            mode=OperationMode.AUTO,
            effective_at=NOW,
            cancelled_at=None,
            actor_member_id=None,
            created_at=NOW,
        )

        assert row.actor_member_id is None


class TestCancel:
    def test_취소하면_취소_시각이_남는다(self):
        row = _row()

        row.cancel(now=LATER)

        assert row.cancelled_at == LATER

    def test_이미_취소된_행은_취소_시각이_안_밀린다(self):
        # 멱등 — 두 번째 취소가 첫 취소의 시각을 덮으면 "언제 취소됐나"를 못 읽는다.
        row = _row()
        row.cancel(now=NOW)

        row.cancel(now=LATER)

        assert row.cancelled_at == NOW

    def test_취소는_모드를_안_바꾼다(self):
        # 취소는 그 지시를 무르는 것이지 반대 모드로 미는 것이 아니다.
        row = _row(mode=OperationMode.MANUAL)

        row.cancel(now=LATER)

        assert row.mode is OperationMode.MANUAL


class TestTimezoneAwareness:
    def test_naive_효력_시각을_거부한다(self):
        with pytest.raises(ValidationError):
            _row(effective_at=datetime(2026, 8, 21, 12, 0))

    def test_naive_지시_시각을_거부한다(self):
        with pytest.raises(ValidationError):
            _row(created_at=datetime(2026, 8, 21, 12, 0))

    def test_naive_취소_시각을_거부한다(self):
        with pytest.raises(ValidationError):
            _row(cancelled_at=datetime(2026, 8, 21, 12, 0))

    def test_naive_now_로_취소하면_거부한다(self):
        # validate_assignment 가 켜져 있어야 전이가 같은 방벽을 다시 탄다.
        row = _row()

        with pytest.raises(ValidationError):
            row.cancel(now=datetime(2026, 8, 21, 12, 1))
