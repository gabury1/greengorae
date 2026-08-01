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
from app.core.domain.models.store.values.schedule import StoreSchedule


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


# ---------------------------------------------------------------------------
# 태어나는 규칙 — 2026-08-01 항목 7 이전에는 **아무 테스트도 이 자리를 안 쟀다**
# ---------------------------------------------------------------------------
#
# 그 시절 매장 생성은 엔티티를 아예 안 거쳤다: 어댑터가 `id=str(uuid7())` 를 직접
# 발급하고 `region=""` 을 SQL 리터럴로 박았다. "신규 매장의 지역은 빈 문자열로
# 시작한다"는 업무 규칙이 저장소 안에 있었고, 그걸 재는 것도 없었다 — 규칙을 지워도
# 초록이었다. 여기가 그 그물이다.


class TestRegisterAsSubmitted:
    """오늘의 생성 경로(`POST /dashboard/stores`)가 타는 팩토리."""

    def test_지역은_빈_문자열로_시작한다(self):
        s = Store.register_as_submitted(name="새 매장", address="주소", store_type="한식", now=NOW)
        # 대시보드 생성 폼이 지역을 안 받고 저장 컬럼이 NOT NULL 이다. 전에는 이 규칙이
        # 어댑터의 `region=""` SQL 리터럴에 있었다.
        assert s.region == ""

    def test_준비중_상태로_태어난다(self):
        s = Store.register_as_submitted(name="새 매장", address="주소", store_type="한식", now=NOW)
        assert s.status is StoreStatus.ONBOARDING
        # 태어난 직후는 제어 대상이 아니다 — 상태 판정과 초기 상태가 같은 자리에서 맞물린다.
        assert s.is_controllable() is False

    def test_식별자는_엔티티가_발급한다(self):
        first = Store.register_as_submitted(name="a", address="", store_type="한식", now=NOW)
        second = Store.register_as_submitted(name="a", address="", store_type="한식", now=NOW)
        assert first.id != second.id

    def test_시각은_주입받은_것을_쓴다(self):
        s = Store.register_as_submitted(name="새 매장", address="주소", store_type="한식", now=NOW)
        assert s.created_at == NOW
        assert s.updated_at == NOW

    def test_값_규칙을_걸지_않는다(self):
        """관대한 팩토리다 — 빈 주소·공백뿐인 상호가 **그대로** 통과한다.

        채널 DTO `CreateStoreRequest.address` 의 기본값이 `""` 라 주소 없는 생성이
        오늘의 계약이고, 리팩터가 그 계약을 조용히 좁히면 안 된다. 조이는 것은
        `register` 를 다시 태우는 별건이다(백로그 F-15).
        """
        s = Store.register_as_submitted(name="  ", address="", store_type=" ", now=NOW)
        assert s.address == ""
        assert s.name == "  "
        assert s.store_type == " "


class TestRegister:
    """엄격한 팩토리 — 오늘 프로덕션 호출부는 0이지만 규칙은 여기 산다."""

    def test_지역을_생략하면_빈_문자열이다(self):
        # `address` 하한이 3 이라 "주소"(2자)로는 못 부른다 — 값 규칙을 실제로 거는
        # 팩토리라는 사실이 여기서도 드러난다.
        s = Store.register(name="새 매장", address="경기도 안양시", store_type="한식", now=NOW)
        assert s.region == ""
        assert s.status is StoreStatus.ONBOARDING

    def test_빈_주소를_거부한다(self):
        # `register_as_submitted` 와 갈리는 지점이 여기다 — 이 차이가 없어지면
        # 오늘의 생성 요청이 201 에서 400 으로 좁아진다.
        with pytest.raises(AppException) as exc:
            Store.register(name="새 매장", address="", store_type="한식", now=NOW)
        assert exc.value.error_code is StoreErrorCode.STORE_PROFILE_FIELD_EMPTY


def _nonempty_schedule() -> StoreSchedule:
    """**기본값이 아닌** 스케줄.

    ⚠️ 여기서 `StoreSchedule()`(기본값)을 쓰면 아래 격리 검사가 공허해진다 — 덮어써도
    같은 값이라 통과한다. 실제로 그 구멍을 뮤테이션으로 확인했다: `change_business_hours`
    가 `schedule` 을 빈 값으로 덮게 만들어도 기본값 버전은 전건 초록이었다.
    """
    return StoreSchedule.model_validate(
        {
            "operating": {"hours": [{"days": [1, 2, 3, 4, 5], "open": "09:00", "close": "22:00"}]},
            "temperature": {"default_c": 23.0},
        }
    )


class TestChangeBusinessHoursAndSchedule:
    """U 슬롯의 mutate 자리 — 둘 다 전체 교체(PUT semantics)다."""

    def test_영업시간_교체는_schedule_을_안_건드린다(self):
        s = _store()
        s.schedule = _nonempty_schedule()
        before = s.schedule.model_copy(deep=True)
        s.change_business_hours({"weekly": {}, "overrides": []}, now=LATER)
        assert s.business_hours == {"weekly": {}, "overrides": []}
        # 두 필드는 같은 개념의 두 벌이고 잇는 코드가 없다 — 한쪽을 바꿔도 다른 쪽은
        # 안 움직인다는 사실을 여기서 고정한다. U 가 통짜 UPDATE 라, 여기서 새는 순간
        # 사장님의 영업시간 저장 한 번이 관리자의 제어 스케줄을 지운다.
        assert s.schedule == before
        assert s.schedule != StoreSchedule()
        assert s.updated_at == LATER

    def test_스케줄_교체는_business_hours_를_안_건드린다(self):
        s = _store()
        s.business_hours = {"weekly": {"mon": {"open": "09:00", "close": "22:00"}}, "overrides": []}
        before = dict(s.business_hours)
        replacement = _nonempty_schedule()
        s.change_schedule(replacement, now=LATER)
        assert s.schedule is replacement
        assert s.business_hours == before
        assert s.updated_at == LATER

    def test_같은_값으로_다시_저장해도_거부하지_않는다(self):
        # 오늘 이 경로는 무변경 저장이 200 이다(부분수정의 STORE_PROFILE_NOT_CHANGED 와
        # 다르다). 리팩터가 그 계약을 조이면 안 된다.
        s = _store()
        s.change_business_hours({"weekly": {}, "overrides": []}, now=LATER)
        s.change_business_hours({"weekly": {}, "overrides": []}, now=LATER)
        assert s.business_hours == {"weekly": {}, "overrides": []}
