"""`Aircon.change` — PATCH 한 건에서 **어느 키가 어느 행위인가**를 엔티티가 가른다.

전에는 그 갈래가 응용 층(`UpdateAirconUsecase._mutate`)에 있었고, 거기서 세 규칙이 같은
모양으로 보였다 — `change_profile` 은 `None` 이 "안 바꿈" 인데 `change_model` 은 "비우기"라
정반대인데도 호출부는 둘 다 `if "x" in fields:` 였다. 어느 `if` 가 잉여이고 어느 것이
안전장치인지 코드만 봐서는 구별할 수 없었다(2026-08-05 은수 지적).
"""

from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

import pytest

from app.common.error import AppException, DeviceErrorCode
from app.common.partial_update import NOT_SENT
from app.core.domain.models.device.aircon import Aircon

NOW = datetime(2026, 8, 5, 12, 0, tzinfo=timezone.utc)
LATER = datetime(2026, 8, 5, 13, 0, tzinfo=timezone.utc)


def _aircon(**overrides) -> Aircon:
    aircon = Aircon.register_as_submitted(
        store_id=uuid4(),
        name="홀 에어컨",
        brand="WINIA",
        protocol="TCL112AC",
        rated_kw=Decimal("2.5"),
        model="AC-1",
        install_location="홀 남측",
        now=NOW,
    )
    return aircon.model_copy(update=overrides) if overrides else aircon


class TestNotSent:
    def test_아무것도_안_보내면_아무것도_안_바뀐다(self):
        aircon = _aircon()
        aircon.change(now=LATER)
        assert (aircon.name, aircon.model, aircon.updated_at) == ("홀 에어컨", "AC-1", NOW)

    def test_안_보낸_키는_건드리지_않는다(self):
        aircon = _aircon()
        aircon.change(name="홀 A", now=LATER)
        assert aircon.name == "홀 A"
        assert aircon.brand == "WINIA"  # 안 보냈다
        assert aircon.model == "AC-1"  # 안 보냈다


class TestNonClearablePair:
    """`name`·`brand` 는 한 메서드로 함께 가므로, **하나만 보낸 경우**가 위험하다."""

    def test_brand_만_보내면_name_은_안_바뀐다(self):
        # 표식을 그대로 `change_profile` 에 넘기면 그것이 값으로 읽혀 터진다.
        # 2026-08-05 뮤테이션이 이 구멍을 드러냈다 — 표식을 넘기게 망가뜨려도 초록이었다.
        aircon = _aircon()
        aircon.change(brand="LG", now=LATER)
        assert (aircon.name, aircon.brand) == ("홀 에어컨", "LG")

    def test_name_만_보내면_brand_는_안_바뀐다(self):
        aircon = _aircon()
        aircon.change(name="홀 A", now=LATER)
        assert (aircon.name, aircon.brand) == ("홀 A", "WINIA")


class TestClearable:
    """`model`·`install_location` 은 비울 수 있다 — `None` 이 "모름으로 되돌림" 이다."""

    def test_None_을_보내면_비운다(self):
        aircon = _aircon()
        aircon.change(model=None, now=LATER)
        assert aircon.model is None
        assert aircon.updated_at == LATER

    def test_안_보낸_것과_None_을_보낸_것이_다르다(self):
        # 이 구분이 표식의 존재 이유다. 기본값이 `None` 이면 둘이 같은 모양이 된다.
        untouched, cleared = _aircon(), _aircon()
        untouched.change(now=LATER)
        cleared.change(model=None, now=LATER)
        assert untouched.model == "AC-1"
        assert cleared.model is None


class TestNonClearable:
    """`name`·`brand` 는 비울 수 없다 — 공백은 거부한다."""

    def test_공백은_거부한다(self):
        with pytest.raises(AppException) as caught:
            _aircon().change(name="   ", now=LATER)
        assert caught.value.error_code is DeviceErrorCode.AIRCON_PROFILE_FIELD_EMPTY

    def test_상한을_넘으면_거부한다(self):
        with pytest.raises(AppException) as caught:
            _aircon().change(name="A" * 101, now=LATER)
        assert caught.value.error_code is DeviceErrorCode.AIRCON_PROFILE_FIELD_TOO_LONG


class TestNoOp:
    def test_같은_값이면_시각도_안_움직인다(self):
        # 안 바뀐 행의 수정 시각이 흐려지면 "언제 바뀐 에어컨인가" 를 못 읽는다.
        aircon = _aircon()
        aircon.change(name="홀 에어컨", model="AC-1", now=LATER)
        assert aircon.updated_at == NOW

    def test_하나만_실제로_바뀌어도_시각은_움직인다(self):
        aircon = _aircon()
        aircon.change(name="홀 에어컨", model="AC-2", now=LATER)
        assert aircon.updated_at == LATER


def test_표식은_공용_한_벌이다():
    # 도메인마다 하나씩 두면 `is NOT_SENT` 가 경계에서 조용히 거짓이 된다.
    from app.core.domain.models.member.member import NOT_SENT as member_sentinel

    assert member_sentinel is NOT_SENT
