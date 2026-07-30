"""domain/models/device — Aircon 엔티티가 흡수한 규칙 테스트.

에어컨 값 규칙이 **전부 채널(DTO)에만** 있었다 — 길이·공백·비우기 해석이 거기 있고,
프로토콜 화이트리스트는 아예 없었다(격자 §3 Aircon). 실제로 프로덕션에
`TCL112AC123231312123` 이 저장돼 있다(2026-07-30 실측).
"""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device.aircon import UNSET, Aircon
from app.core.domain.models.device.enums.aircon_status import AirconStatus


NOW = datetime(2026, 7, 30, 12, 0, tzinfo=timezone.utc)
LATER = NOW + timedelta(minutes=1)
STORE_ID = uuid4()


def _aircon(**overrides) -> Aircon:
    aircon = Aircon.register(
        store_id=STORE_ID,
        name="홀",
        brand="TCL",
        protocol="TCL112AC",
        rated_kw=Decimal("2.50"),
        now=NOW,
    )
    return aircon.model_copy(update=overrides) if overrides else aircon


class TestRegister:
    def test_바로_가동_대상으로_태어난다(self):
        aircon = _aircon()
        assert aircon.status is AirconStatus.ACTIVE
        assert aircon.is_operable() is True

    def test_식별자는_스스로_만든다(self):
        assert _aircon().id != _aircon().id

    def test_공백을_다듬는다(self):
        aircon = Aircon.register(
            store_id=STORE_ID,
            name="  홀  ",
            brand=" TCL ",
            protocol="TCL112AC",
            rated_kw=Decimal("2.5"),
            now=NOW,
            install_location=" 천장 ",
        )
        assert aircon.name == "홀" and aircon.brand == "TCL"
        assert aircon.install_location == "천장"

    def test_한_글자_이름을_허용한다(self):
        # 프로덕션에 1자짜리가 실제로 있다 — 조이면 정상 입력을 막는다.
        assert _aircon(name="A").name == "A"

    def test_공백뿐인_이름을_거부한다(self):
        with pytest.raises(AppException) as exc:
            Aircon.register(
                store_id=STORE_ID, name="   ", brand="TCL",
                protocol="TCL112AC", rated_kw=Decimal("2.5"), now=NOW,
            )
        assert exc.value.error_code is DeviceErrorCode.AIRCON_PROFILE_FIELD_EMPTY

    def test_너무_긴_이름을_거부한다(self):
        with pytest.raises(AppException) as exc:
            Aircon.register(
                store_id=STORE_ID, name="가" * 101, brand="TCL",
                protocol="TCL112AC", rated_kw=Decimal("2.5"), now=NOW,
            )
        assert exc.value.error_code is DeviceErrorCode.AIRCON_PROFILE_FIELD_TOO_LONG

    def test_정격출력은_양수여야_한다(self):
        for bad in (Decimal("0"), Decimal("-1")):
            with pytest.raises(AppException) as exc:
                Aircon.register(
                    store_id=STORE_ID, name="홀", brand="TCL",
                    protocol="TCL112AC", rated_kw=bad, now=NOW,
                )
            assert exc.value.error_code is DeviceErrorCode.AIRCON_RATED_KW_INVALID

    def test_선택_항목은_생략할_수_있다(self):
        aircon = _aircon()
        assert aircon.model is None and aircon.install_location is None

    def test_선택_항목이_공백뿐이면_모름으로_둔다(self):
        # FE 가 trim() || null 로 보내는 것과 뜻을 맞춘다.
        aircon = Aircon.register(
            store_id=STORE_ID, name="홀", brand="TCL", protocol="TCL112AC",
            rated_kw=Decimal("2.5"), now=NOW, model="   ",
        )
        assert aircon.model is None


class TestProtocol:
    def test_지원_목록_밖은_거부한다(self):
        # 🔴 지금까지 아무도 안 걸어서 프로덕션에 쓰레기가 들어갔다.
        with pytest.raises(AppException) as exc:
            Aircon.register(
                store_id=STORE_ID, name="홀", brand="TCL",
                protocol="TCL112AC123231312123", rated_kw=Decimal("2.5"), now=NOW,
            )
        assert exc.value.error_code is DeviceErrorCode.UNSUPPORTED_PROTOCOL

    def test_허브가_소비하는_숫자를_안다(self):
        # 이름은 사람이 읽는 것, decode_type 이 펌웨어가 실제로 소비하는 값.
        assert Aircon.decode_type_for("TCL112AC") == 57
        assert Aircon.decode_type_for("SAMSUNG_AC") == 46

    def test_모르는_프로토콜의_숫자는_없다(self):
        with pytest.raises(AppException) as exc:
            Aircon.decode_type_for("NOPE")
        assert exc.value.error_code is DeviceErrorCode.UNSUPPORTED_PROTOCOL

    def test_이미_저장된_쓰레기_값도_읽힌다(self):
        # 🔴 쓰기 경로 검사지 필드 제약이 아니다 — 걸었다고 옛 행 조회가 죽으면 안 된다.
        aircon = _aircon(protocol="TCL112AC123231312123")
        assert aircon.supports_protocol() is False
        assert aircon.protocol == "TCL112AC123231312123"


class TestChangeProfile:
    def test_준_것만_바꾼다(self):
        aircon = _aircon()
        aircon.change_profile(name="주방", now=LATER)
        assert aircon.name == "주방"
        assert aircon.brand == "TCL"  # 안 준 것은 그대로
        assert aircon.updated_at == LATER

    def test_생략과_비우기는_다르다(self):
        # 🔴 PATCH 세만틱 — 안 준 것(UNSET)과 명시적 null 을 가른다.
        aircon = _aircon(model="TAC-2020")
        aircon.change_profile(name="주방", now=LATER)
        assert aircon.model == "TAC-2020"  # 생략 = 안 바꿈

        aircon.change_profile(model=None, now=LATER)
        assert aircon.model is None  # 명시적 null = 비우기

    def test_이름과_브랜드는_비울_수_없다(self):
        # 에어컨을 식별하는 최소 정보다.
        for field in ("name", "brand"):
            aircon = _aircon()
            with pytest.raises(AppException) as exc:
                aircon.change_profile(now=LATER, **{field: None})
            assert exc.value.error_code is DeviceErrorCode.AIRCON_PROFILE_FIELD_EMPTY

    def test_공백뿐인_값을_거부한다(self):
        aircon = _aircon()
        with pytest.raises(AppException) as exc:
            aircon.change_profile(name="  ", now=LATER)
        assert exc.value.error_code is DeviceErrorCode.AIRCON_PROFILE_FIELD_EMPTY

    def test_선택_항목의_공백은_비우기로_읽는다(self):
        aircon = _aircon(model="TAC-2020")
        aircon.change_profile(model="   ", now=LATER)
        assert aircon.model is None

    def test_바뀌는_것이_없으면_거부한다(self):
        # 아무것도 안 준 요청과 같은 값을 준 요청 둘 다 no-op 다.
        aircon = _aircon()
        with pytest.raises(AppException) as exc:
            aircon.change_profile(now=LATER)
        assert exc.value.error_code is DeviceErrorCode.AIRCON_PROFILE_NOT_CHANGED

        with pytest.raises(AppException):
            aircon.change_profile(name="홀", now=LATER)

    def test_상태는_이_경로로_못_바꾼다(self):
        # 시그니처에 없는 것이 곧 규칙이다 — 생애주기 전이와 부분수정을 섞지 않는다.
        import inspect

        params = inspect.signature(Aircon.change_profile).parameters
        assert "status" not in params
        assert set(params) == {"self", "name", "brand", "model", "install_location", "now"}

    def test_길이_상한을_생성과_같은_자리에서_잰다(self):
        aircon = _aircon()
        with pytest.raises(AppException) as exc:
            aircon.change_profile(install_location="가" * 201, now=LATER)
        assert exc.value.error_code is DeviceErrorCode.AIRCON_PROFILE_FIELD_TOO_LONG


class TestOperable:
    def test_가동_대상은_ACTIVE_뿐이다(self):
        # `.status == "ACTIVE"` 리터럴이 저장소 세 곳에 흩어져 있던 정의(격자 §4).
        assert _aircon(status=AirconStatus.ACTIVE).is_operable() is True
        assert _aircon(status=AirconStatus.INACTIVE).is_operable() is False
        assert _aircon(status=AirconStatus.MAINTENANCE).is_operable() is False


class TestUnsetSentinel:
    def test_비우기와_구분되는_생략_표식이_공개돼_있다(self):
        # 호출부(저장소·유스케이스)가 "안 바꿈"을 표현하려면 이 값을 쓸 수 있어야 한다.
        assert UNSET is not None
