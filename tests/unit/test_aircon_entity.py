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
from app.core.domain.models.device.aircon import Aircon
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
                store_id=STORE_ID,
                name="   ",
                brand="TCL",
                protocol="TCL112AC",
                rated_kw=Decimal("2.5"),
                now=NOW,
            )
        assert exc.value.error_code is DeviceErrorCode.AIRCON_PROFILE_FIELD_EMPTY

    def test_너무_긴_이름을_거부한다(self):
        with pytest.raises(AppException) as exc:
            Aircon.register(
                store_id=STORE_ID,
                name="가" * 101,
                brand="TCL",
                protocol="TCL112AC",
                rated_kw=Decimal("2.5"),
                now=NOW,
            )
        assert exc.value.error_code is DeviceErrorCode.AIRCON_PROFILE_FIELD_TOO_LONG

    def test_정격출력은_양수여야_한다(self):
        for bad in (Decimal("0"), Decimal("-1")):
            with pytest.raises(AppException) as exc:
                Aircon.register(
                    store_id=STORE_ID,
                    name="홀",
                    brand="TCL",
                    protocol="TCL112AC",
                    rated_kw=bad,
                    now=NOW,
                )
            assert exc.value.error_code is DeviceErrorCode.AIRCON_RATED_KW_INVALID

    def test_반올림하면_0이_되는_값도_거부한다(self):
        # 저장 컬럼이 numeric(10,2) 라 0.004 는 저장되며 0.00 이 되고,
        # ck_aircons_rated_kw(> 0) 를 위반해 500 이 난다. 파이썬에서 양수인 것만으로는
        # 부족하다 — DB 가 보는 값으로 재야 한다.
        with pytest.raises(AppException) as exc:
            Aircon.register(
                store_id=STORE_ID,
                name="홀",
                brand="TCL",
                protocol="TCL112AC",
                rated_kw=Decimal("0.004"),
                now=NOW,
            )
        assert exc.value.error_code is DeviceErrorCode.AIRCON_RATED_KW_INVALID

    def test_컬럼이_담을_수_없는_큰_값도_거부한다(self):
        # numeric(10,2) 는 10^8 이상을 담지 못한다(numeric field overflow).
        with pytest.raises(AppException) as exc:
            Aircon.register(
                store_id=STORE_ID,
                name="홀",
                brand="TCL",
                protocol="TCL112AC",
                rated_kw=Decimal("100000000"),
                now=NOW,
            )
        assert exc.value.error_code is DeviceErrorCode.AIRCON_RATED_KW_INVALID

    def test_저장_가능한_경계는_통과한다(self):
        for ok in (Decimal("0.01"), Decimal("99999999.99")):
            Aircon.register(
                store_id=STORE_ID,
                name="홀",
                brand="TCL",
                protocol="TCL112AC",
                rated_kw=ok,
                now=NOW,
            )

    def test_선택_항목은_생략할_수_있다(self):
        aircon = _aircon()
        assert aircon.model is None and aircon.install_location is None

    def test_선택_항목이_공백뿐이면_모름으로_둔다(self):
        # FE 가 trim() || null 로 보내는 것과 뜻을 맞춘다.
        aircon = Aircon.register(
            store_id=STORE_ID,
            name="홀",
            brand="TCL",
            protocol="TCL112AC",
            rated_kw=Decimal("2.5"),
            now=NOW,
            model="   ",
        )
        assert aircon.model is None


class TestProtocol:
    def test_지원_목록_밖은_거부한다(self):
        # 지금까지 아무도 안 걸어서 프로덕션에 쓰레기가 들어갔다.
        with pytest.raises(AppException) as exc:
            Aircon.register(
                store_id=STORE_ID,
                name="홀",
                brand="TCL",
                protocol="TCL112AC123231312123",
                rated_kw=Decimal("2.5"),
                now=NOW,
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

    def test_어휘가_이름과_숫자를_함께_든다(self):
        # 목록을 따로 들면 이름만 늘리고 숫자를 빼먹는 사고가 난다.
        from app.core.domain.models.device.enums import AirconProtocol

        assert {p.value: p.decode_type for p in AirconProtocol} == {
            "TCL112AC": 57,
            "SAMSUNG_AC": 46,
            "LG": 10,
            "LG2": 51,
            "DAIKIN": 16,
            "COOLIX": 15,
            "HAIER_AC": 38,
            "MITSUBISHI_AC": 20,
            "GREE": 24,
        }

    def test_어휘가_raw_문자열과_호환된다(self):
        # 저장소·DTO 가 아직 raw str 을 넘긴다 — StrEnum 이라 그대로 성립한다.
        from app.core.domain.models.device.enums import AirconProtocol

        assert AirconProtocol.TCL112AC == "TCL112AC"

    def test_이미_저장된_쓰레기_값도_읽힌다(self):
        # 쓰기 경로 검사지 필드 제약이 아니다 — 걸었다고 옛 행 조회가 죽으면 안 된다.
        aircon = _aircon(protocol="TCL112AC123231312123")
        assert aircon.supports_protocol() is False
        assert aircon.protocol == "TCL112AC123231312123"


class TestChangeProfile:
    """이름·제조사 — 비울 수 없는 필드. `None` 은 "이번에 안 바꿈"이다."""

    def test_준_것만_바꾼다(self):
        aircon = _aircon()
        aircon.change_profile(name="주방", now=LATER)
        assert aircon.name == "주방"
        assert aircon.brand == "TCL"  # 안 준 것은 그대로
        assert aircon.updated_at == LATER

    def test_None_은_비우기가_아니라_안_바꿈이다(self):
        # Store 판례 — 뜻이 다른 필드는 메서드를 가른다. 여기서 None 은 생략이고,
        # 비우기는 change_model·change_install_location 이 진다.
        aircon = _aircon()
        aircon.change_profile(name="주방", brand=None, now=LATER)
        assert aircon.brand == "TCL"

    def test_공백뿐인_값을_거부한다(self):
        aircon = _aircon()
        with pytest.raises(AppException) as exc:
            aircon.change_profile(name="  ", now=LATER)
        assert exc.value.error_code is DeviceErrorCode.AIRCON_PROFILE_FIELD_EMPTY

    def test_문자열이_아니면_업무_에러로_거부한다(self):
        # `.strip()` 이 AttributeError(500) 를 내면 업무 실패가 장애로 보인다.
        aircon = _aircon()
        with pytest.raises(AppException) as exc:
            aircon.change_profile(name=12345, now=LATER)
        assert exc.value.error_code is DeviceErrorCode.AIRCON_PROFILE_FIELD_EMPTY

    def test_바뀌는_것이_없으면_조용한_no_op_이다(self):
        """무변경 PATCH 는 200 이다(은수 결정, 2026-07-31).

        이 레포의 정본 PATCH 예제(wire 스냅샷 `dashboard_update_aircon`)가 무변경
        rename 이고, `{"name": 기존값, "model": "새값"}` 같은 부분 PATCH 도 오늘 200 이다.
        `updated_at` 은 움직이지 않는다 — 안 바뀐 행의 수정 시각이 흐려지면 안 된다.
        """
        aircon = _aircon()
        before = aircon.updated_at

        aircon.change_profile(now=LATER)
        aircon.change_profile(name="홀", now=LATER)  # 같은 값

        assert aircon.name == "홀"
        assert aircon.updated_at == before

    def test_비울_수_있는_필드는_이_경로에_없다(self):
        # 시그니처에 없는 것이 곧 규칙이다 — 상태 전이도, 비우기도 섞지 않는다.
        import inspect

        params = inspect.signature(Aircon.change_profile).parameters
        assert set(params) == {"self", "name", "brand", "now"}

    def test_길이_상한을_생성과_같은_자리에서_잰다(self):
        aircon = _aircon()
        with pytest.raises(AppException) as exc:
            aircon.change_profile(name="가" * 101, now=LATER)
        assert exc.value.error_code is DeviceErrorCode.AIRCON_PROFILE_FIELD_TOO_LONG


class TestChangeClearableFields:
    """모델명·설치위치 — 비울 수 있는 필드. `None` 은 "모름으로 되돌림"이다."""

    def test_모델명을_바꾼다(self):
        aircon = _aircon()
        aircon.change_model("TAC-2020", now=LATER)
        assert aircon.model == "TAC-2020"
        assert aircon.updated_at == LATER

    def test_모델명을_비운다(self):
        aircon = _aircon(model="TAC-2020")
        aircon.change_model(None, now=LATER)
        assert aircon.model is None

    def test_공백뿐이면_비우기로_읽는다(self):
        # FE 가 trim() || null 로 보내는 것과 뜻을 맞춘다.
        aircon = _aircon(model="TAC-2020")
        aircon.change_model("   ", now=LATER)
        assert aircon.model is None

    def test_같은_값이면_조용한_no_op_이다(self):
        aircon = _aircon(model="TAC-2020")
        before = aircon.updated_at

        aircon.change_model("TAC-2020", now=LATER)

        assert aircon.model == "TAC-2020"
        assert aircon.updated_at == before

    def test_이미_비어_있는데_또_비워도_no_op_이다(self):
        # `{"model": null}` 은 model 이 이미 null 이어도 오늘 200 이다 — 그 계약을 잇는다.
        aircon = _aircon()
        before = aircon.updated_at

        aircon.change_model(None, now=LATER)

        assert aircon.model is None
        assert aircon.updated_at == before

    def test_설치위치도_같은_계약이다(self):
        # `updated_at` 은 PATCH 응답의 wire 필드다 — 형제 둘과 같은 자리에서 잰다.
        # 여기만 어서션이 빠져 있어서 "값은 바꾸고 수정 시각은 안 올린다"가 초록으로 살았다.
        aircon = _aircon(install_location="천장")
        aircon.change_install_location(None, now=LATER)
        assert aircon.install_location is None
        assert aircon.updated_at == LATER

        later2 = LATER + timedelta(minutes=1)
        aircon.change_install_location(" 벽면 ", now=later2)
        assert aircon.install_location == "벽면"
        assert aircon.updated_at == later2

    def test_설치위치도_같은_값이면_no_op_이다(self):
        aircon = _aircon(install_location="천장")
        before = aircon.updated_at

        aircon.change_install_location("천장", now=LATER)

        assert aircon.install_location == "천장"
        assert aircon.updated_at == before

    def test_상한을_넘으면_거부한다(self):
        aircon = _aircon()
        with pytest.raises(AppException) as exc:
            aircon.change_install_location("가" * 201, now=LATER)
        assert exc.value.error_code is DeviceErrorCode.AIRCON_PROFILE_FIELD_TOO_LONG


class TestOperable:
    def test_가동_대상은_ACTIVE_뿐이다(self):
        # `.status == "ACTIVE"` 리터럴이 저장소 세 곳에 흩어져 있던 정의(격자 §4).
        assert _aircon(status=AirconStatus.ACTIVE).is_operable() is True
        assert _aircon(status=AirconStatus.INACTIVE).is_operable() is False
        assert _aircon(status=AirconStatus.MAINTENANCE).is_operable() is False


class TestAssignmentIsValidated:
    def test_대입도_검증을_탄다(self):
        # pydantic 기본은 off 다. 끄면 `setattr` 이 검증을 건너뛰어 타입이 어긋난 값이
        # 그대로 저장되고, 이 엔티티는 DTO 없이 응답으로 나가므로 그대로 밖에 실린다.
        import pydantic

        aircon = _aircon()
        with pytest.raises(pydantic.ValidationError):
            aircon.store_id = "not-a-uuid"
