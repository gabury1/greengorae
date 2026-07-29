"""domain/models/store — Store 의 기본정보 수정 테스트.

전에는 `MUTABLE_FIELDS`·`NON_CLEARABLE_FIELDS` 라는 문자열 튜플이 "무엇을 바꿀 수 있나"를
들고 있었고, 저장소가 그 목록을 읽어 dict 를 걸렀다(엔티티를 세우지 않은 채로). 이제
**메서드 시그니처가 곧 화이트리스트**다 — 목록에 없는 필드는 파라미터가 없어서 못 바꾼다.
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


def _store(**overrides) -> Store:
    defaults = dict(
        id=uuid4(),
        name="본죽 안양성원점",
        address="경기도 안양시",
        region="안양",
        store_type="한식",
        status=StoreStatus.ACTIVE,
        floor_area_m2=Decimal("82.5"),
        created_at=NOW,
        updated_at=NOW,
    )
    defaults.update(overrides)
    return Store(**defaults)


class TestChangeProfile:
    def test_준_필드만_바뀐다(self):
        s = _store()
        s.change_profile(name="본죽 평촌점", now=LATER)
        assert s.name == "본죽 평촌점"
        assert s.address == "경기도 안양시"  # 안 준 것은 그대로
        assert s.updated_at == LATER

    def test_여러_필드를_한_번에_바꾼다(self):
        s = _store()
        s.change_profile(name="새이름", region="평촌", store_type="분식", now=LATER)
        assert (s.name, s.region, s.store_type) == ("새이름", "평촌", "분식")

    def test_바뀐_게_없으면_거부한다(self):
        # 같은 값으로 덮는 것은 수정이 아니다 — Member.change_profile 과 같은 기준.
        s = _store()
        with pytest.raises(AppException) as exc:
            s.change_profile(name="본죽 안양성원점", now=LATER)
        assert exc.value.error_code is StoreErrorCode.STORE_PROFILE_NOT_CHANGED

    def test_아무것도_안_주면_거부한다(self):
        s = _store()
        with pytest.raises(AppException):
            s.change_profile(now=LATER)

    def test_상태는_이_경로로_못_바꾼다(self):
        # 시그니처에 status 가 없다 — 그것이 곧 화이트리스트다.
        s = _store()
        with pytest.raises(TypeError):
            s.change_profile(status=StoreStatus.ARCHIVED, now=LATER)

    def test_비우기는_거부한다(self):
        # 매장을 식별하는 최소 정보라 빈 값으로 만들 수 없다.
        s = _store()
        for field in ("name", "address", "region", "store_type"):
            with pytest.raises(AppException) as exc:
                s.change_profile(**{field: "  "}, now=LATER)
            assert exc.value.error_code is StoreErrorCode.STORE_PROFILE_FIELD_EMPTY

    def test_앞뒤_공백은_다듬는다(self):
        s = _store()
        s.change_profile(name="  본죽 평촌점  ", now=LATER)
        assert s.name == "본죽 평촌점"


class TestChangeFloorArea:
    def test_면적을_바꾼다(self):
        s = _store()
        s.change_floor_area(Decimal("120.0"), now=LATER)
        assert s.floor_area_m2 == Decimal("120.0")
        assert s.updated_at == LATER

    def test_면적은_비울_수_있다(self):
        # nullable 필드다 — "아직 모름"이 정상 상태라 비우기가 수정의 일부다.
        # 그래서 change_profile 과 갈라 뒀다(거기서는 None 이 "안 바꿈"을 뜻한다).
        s = _store()
        s.change_floor_area(None, now=LATER)
        assert s.floor_area_m2 is None

    def test_같은_값이면_거부한다(self):
        s = _store(floor_area_m2=Decimal("82.5"))
        with pytest.raises(AppException) as exc:
            s.change_floor_area(Decimal("82.5"), now=LATER)
        assert exc.value.error_code is StoreErrorCode.STORE_PROFILE_NOT_CHANGED

    def test_음수는_거부한다(self):
        s = _store()
        with pytest.raises(AppException) as exc:
            s.change_floor_area(Decimal("-1"), now=LATER)
        assert exc.value.error_code is StoreErrorCode.STORE_PROFILE_FIELD_EMPTY


class TestWhitelistIsGone:
    def test_문자열_화이트리스트를_더_들지_않는다(self):
        # 목록을 따로 들면 저장소가 그것만 읽고 엔티티를 우회할 수 있다.
        assert not hasattr(Store, "MUTABLE_FIELDS")
        assert not hasattr(Store, "NON_CLEARABLE_FIELDS")


class TestRegister:
    def test_준비중_상태로_태어난다(self):
        s = Store.register(id=uuid4(), name="새 매장", address="서울시", store_type="한식", now=NOW)
        assert s.status is StoreStatus.ONBOARDING
        assert s.is_controllable() is False
        # 다만 연결 키는 받을 수 있다 — 첫 점주가 합류해야 하므로.
        assert s.is_connectable() is True

    def test_생성시각과_수정시각이_같다(self):
        s = Store.register(id=uuid4(), name="새 매장", address="서울시", store_type="한식", now=NOW)
        assert s.created_at == NOW and s.updated_at == NOW

    def test_지역은_생략할_수_있다(self):
        # 대시보드 생성 폼이 지역을 안 받는다 — 아직 안 채운 상태로 태어난다.
        s = Store.register(id=uuid4(), name="새 매장", address="서울시", store_type="한식", now=NOW)
        assert s.region == ""

    def test_지역을_주면_그대로_담는다(self):
        s = Store.register(
            id=uuid4(),
            name="새 매장",
            address="서울시",
            store_type="한식",
            region="강남",
            now=NOW,
        )
        assert s.region == "강남"

    def test_한번_채운_지역은_되돌릴_수_없다(self):
        # 생성 시 비어 있는 것과 채운 뒤 비우는 것은 다르다 — 후자만 막는다.
        s = Store.register(id=uuid4(), name="새 매장", address="서울시", store_type="한식", now=NOW)
        s.change_profile(region="강남", now=LATER)
        with pytest.raises(AppException) as exc:
            s.change_profile(region="  ", now=LATER)
        assert exc.value.error_code is StoreErrorCode.STORE_PROFILE_FIELD_EMPTY

    def test_상호_주소_업종은_비울_수_없다(self):
        for field in ("name", "address", "store_type"):
            kwargs = dict(id=uuid4(), name="새 매장", address="서울시", store_type="한식", now=NOW)
            kwargs[field] = "  "
            with pytest.raises(AppException) as exc:
                Store.register(**kwargs)
            assert exc.value.error_code is StoreErrorCode.STORE_PROFILE_FIELD_EMPTY

    def test_앞뒤_공백은_다듬는다(self):
        s = Store.register(id=uuid4(), name="  새 매장  ", address=" 서울시 ", store_type="한식", now=NOW)
        assert s.name == "새 매장" and s.address == "서울시"

    def test_면적을_함께_받을_수_있다(self):
        s = Store.register(
            id=uuid4(),
            name="새 매장",
            address="서울시",
            store_type="한식",
            floor_area_m2=Decimal("50"),
            now=NOW,
        )
        assert s.floor_area_m2 == Decimal("50")

    def test_면적이_0이하면_거부한다(self):
        with pytest.raises(AppException) as exc:
            Store.register(
                id=uuid4(),
                name="새 매장",
                address="서울시",
                store_type="한식",
                floor_area_m2=Decimal("0"),
                now=NOW,
            )
        assert exc.value.error_code is StoreErrorCode.STORE_PROFILE_FIELD_EMPTY


class TestLengthLimits:
    """사용자 입력 필드의 길이 상한.

    ⚠️ **검사를 필드가 아니라 메서드에 둔다.** 필드에 `max_length` 를 걸면 저장소 복원
    경로에도 걸려, 제한보다 긴 옛 행이 하나라도 있으면 그 매장 조회가 통째로 터진다.
    쓰기 경로에만 걸어 새로 들어오는 값을 막고, 옛 값은 읽히게 둔다.
    """

    def test_상호는_상한을_넘길_수_없다(self):
        with pytest.raises(AppException) as exc:
            _store().change_profile(name="가" * 41, now=LATER)
        assert exc.value.error_code is StoreErrorCode.STORE_PROFILE_FIELD_TOO_LONG

    def test_상한_정확히는_통과한다(self):
        s = _store()
        s.change_profile(name="가" * 40, now=LATER)
        assert len(s.name) == 40

    def test_필드마다_상한이_다르다(self):
        # 주소는 도로명+상세주소라 길고, 지역·업종은 짧은 라벨이다.
        s = _store()
        s.change_profile(address="가" * 200, now=LATER)
        with pytest.raises(AppException):
            s.change_profile(address="가" * 201, now=LATER)
        with pytest.raises(AppException):
            s.change_profile(region="가" * 31, now=LATER)
        with pytest.raises(AppException):
            s.change_profile(store_type="가" * 31, now=LATER)

    def test_생성에도_같은_상한이_걸린다(self):
        # 생성만 느슨하면 상한을 넘는 매장이 태어나고, 그 뒤 수정할 때마다 걸린다.
        with pytest.raises(AppException) as exc:
            Store.register(id=uuid4(), name="가" * 41, address="서울시", store_type="한식", now=NOW)
        assert exc.value.error_code is StoreErrorCode.STORE_PROFILE_FIELD_TOO_LONG

    def test_공백을_다듬은_뒤_길이를_잰다(self):
        # 앞뒤 공백 때문에 상한을 넘는 것은 사용자 잘못이 아니다.
        s = _store()
        s.change_profile(name="  " + "가" * 40 + "  ", now=LATER)
        assert len(s.name) == 40

    def test_복원_경로는_상한을_통과시킨다(self):
        # 제한보다 긴 옛 행이 있어도 조회가 터지지 않아야 한다 — 검사는 쓰기에만 있다.
        s = _store(name="가" * 500)
        assert len(s.name) == 500


class TestMinLengths:
    """너무 짧은 값도 막는다.

    빈 값은 이미 `STORE_PROFILE_FIELD_EMPTY` 가 막지만, 한 글자 상호처럼 **형식은 맞는데
    실질이 없는** 입력이 남는다. 최소는 최대보다 느슨하게 잡는다 — 조이면 정상 입력을 막고,
    그 손해가 긴 값을 허용하는 것보다 크다.
    """

    def test_한글자_상호는_거부한다(self):
        with pytest.raises(AppException) as exc:
            _store().change_profile(name="본", now=LATER)
        assert exc.value.error_code is StoreErrorCode.STORE_PROFILE_FIELD_TOO_SHORT

    def test_두글자부터_통과한다(self):
        s = _store()
        s.change_profile(name="본죽", now=LATER)
        assert s.name == "본죽"

    def test_주소는_더_긴_최소를_요구한다(self):
        # 시·구 정도는 있어야 주소다.
        with pytest.raises(AppException) as exc:
            _store().change_profile(address="서울", now=LATER)
        assert exc.value.error_code is StoreErrorCode.STORE_PROFILE_FIELD_TOO_SHORT

    def test_생성에도_같은_최소가_걸린다(self):
        with pytest.raises(AppException) as exc:
            Store.register(id=uuid4(), name="본", address="서울시 강남구", store_type="한식", now=NOW)
        assert exc.value.error_code is StoreErrorCode.STORE_PROFILE_FIELD_TOO_SHORT

    def test_공백을_다듬은_뒤_길이를_잰다(self):
        # "  본  " 은 다듬으면 한 글자다.
        with pytest.raises(AppException):
            _store().change_profile(name="  본  ", now=LATER)

    def test_복원_경로는_최소도_통과시킨다(self):
        # 옛 행에 한 글자 상호가 있어도 조회가 터지지 않아야 한다.
        s = _store(name="본", address="")
        assert s.name == "본" and s.address == ""
