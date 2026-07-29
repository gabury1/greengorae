"""domain/models/store — Store 엔티티의 상태 판정·전이 테스트.

기존에 `can_*` 판정만 있고 전이를 실행하는 메서드가 없어, 저장소가 `values(status="ACTIVE")`로
직접 상태를 바꾸고 있었다. 판정과 실행을 같은 자리에 둔다.
"""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest

from app.common.error import AppException, StoreErrorCode
from app.core.domain.models.store.enums.store_status import StoreStatus
from app.core.domain.models.store.store import Store


NOW = datetime(2026, 7, 30, 0, 0, tzinfo=timezone.utc)
LATER = NOW + timedelta(days=1)


def _store(status: StoreStatus = StoreStatus.ACTIVE) -> Store:
    return Store(
        id=uuid4(),
        name="본죽 안양성원점",
        address="경기도 안양시",
        region="안양",
        store_type="한식",
        status=status,
        floor_area_m2=Decimal("82.5"),
        created_at=NOW,
        updated_at=NOW,
    )


class TestIsConnectable:
    def test_운영중이면_참(self):
        assert _store(StoreStatus.ACTIVE).is_connectable() is True

    def test_준비중이면_참(self):
        # 연결 키는 ONBOARDING 매장에서 발급·소비된다 — 그래야 첫 점주가 합류할 수 있다.
        assert _store(StoreStatus.ONBOARDING).is_connectable() is True

    def test_중지되면_거짓(self):
        assert _store(StoreStatus.INACTIVE).is_connectable() is False

    def test_보관종료면_거짓(self):
        assert _store(StoreStatus.ARCHIVED).is_connectable() is False


class TestActivate:
    def test_준비중에서_운영으로_간다(self):
        s = _store(StoreStatus.ONBOARDING)
        s.activate(now=LATER)
        assert s.status is StoreStatus.ACTIVE
        assert s.updated_at == LATER

    def test_중지에서_되살릴_수_있다(self):
        s = _store(StoreStatus.INACTIVE)
        s.activate(now=LATER)
        assert s.status is StoreStatus.ACTIVE

    def test_보관종료는_되살리지_않는다(self):
        s = _store(StoreStatus.ARCHIVED)
        with pytest.raises(AppException) as exc:
            s.activate(now=LATER)
        assert exc.value.error_code is StoreErrorCode.STORE_STATUS_TRANSITION_FORBIDDEN

    def test_이미_운영중이면_거부한다(self):
        s = _store(StoreStatus.ACTIVE)
        with pytest.raises(AppException) as exc:
            s.activate(now=LATER)
        assert exc.value.error_code is StoreErrorCode.STORE_STATUS_TRANSITION_FORBIDDEN


class TestDeactivate:
    def test_운영중에서_중지로_간다(self):
        s = _store(StoreStatus.ACTIVE)
        s.deactivate(now=LATER)
        assert s.status is StoreStatus.INACTIVE
        assert s.is_controllable() is False

    def test_운영중이_아니면_거부한다(self):
        # 아직 열지 않은 매장이나 보관 종료된 매장을 "중지"하는 것은 뜻이 없다.
        for status in (StoreStatus.ONBOARDING, StoreStatus.INACTIVE, StoreStatus.ARCHIVED):
            with pytest.raises(AppException) as exc:
                _store(status).deactivate(now=LATER)
            assert exc.value.error_code is StoreErrorCode.STORE_STATUS_TRANSITION_FORBIDDEN


class TestArchive:
    def test_어느_상태에서든_보관할_수_있다(self):
        for status in (StoreStatus.ONBOARDING, StoreStatus.ACTIVE, StoreStatus.INACTIVE):
            s = _store(status)
            s.archive(now=LATER)
            assert s.status is StoreStatus.ARCHIVED

    def test_이미_보관됐으면_거부한다(self):
        s = _store(StoreStatus.ARCHIVED)
        with pytest.raises(AppException) as exc:
            s.archive(now=LATER)
        assert exc.value.error_code is StoreErrorCode.STORE_STATUS_TRANSITION_FORBIDDEN

    def test_되살리는_전이는_없다(self):
        # 보관 종료는 종착역이다 — activate 가 거부하는 것으로 그 사실을 표현한다.
        s = _store(StoreStatus.ACTIVE)
        s.archive(now=LATER)
        with pytest.raises(AppException):
            s.activate(now=LATER)


class TestIsControllable:
    def test_운영중만_제어대상이다(self):
        assert _store(StoreStatus.ACTIVE).is_controllable() is True
        for status in (StoreStatus.ONBOARDING, StoreStatus.INACTIVE, StoreStatus.ARCHIVED):
            assert _store(status).is_controllable() is False
