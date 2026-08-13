"""`UpdateAirconUsecase.execute` 가 **시그니처로 계약을 말하는지** 재는 그물.

전에는 `fields: dict` 를 받았다. 그러면 무엇을 받는지 시그니처가 말하지 않고, 채널
(`UpdateAirconRequest`, `extra="forbid"`) 밖에서 이 유즈케이스를 부르는 순간 방어가 0이
된다 — 다른 채널(MQTT·배치·CLI)이 생기면 그날 뚫린다.
"""

import inspect
from decimal import Decimal
from uuid import uuid4

import pytest

from app.common.partial_update import NOT_SENT
from app.core.application.device import UpdateAirconUsecase

ADMIN_KEYS = {"admin", "store_id", "aircon_id"}
PATCHABLE = {"name", "brand", "model", "install_location"}


@pytest.fixture
def seeded(create_aircon_usecase, fake_store_queries):
    from app.core.domain.models.auth.values.session import DashboardSession

    admin = DashboardSession(member_id="a-1", email="a@b.c", is_platform_admin=True)
    store_id = uuid4()
    fake_store_queries.stores.add(store_id)
    aircon = create_aircon_usecase.execute(
        admin=admin,
        store_id=store_id,
        name="홀 에어컨",
        brand="WINIA",
        protocol="TCL112AC",
        rated_kw=Decimal("2.5"),
        model="AC-1",
        install_location="홀 남측",
    )
    return admin, store_id, aircon.id


def test_고칠_수_있는_필드가_시그니처에_있다():
    params = inspect.signature(UpdateAirconUsecase.execute).parameters
    assert PATCHABLE <= set(params), f"시그니처가 계약을 안 말한다: {sorted(params)}"


def test_안_보낸_필드의_기본값은_표식이다():
    # `None` 이 기본값이면 "안 보냄" 과 "비우기" 가 같은 모양이 된다.
    params = inspect.signature(UpdateAirconUsecase.execute).parameters
    for field in PATCHABLE:
        assert params[field].default is NOT_SENT, f"{field} 기본값이 표식이 아니다"


def test_키워드로만_받는다():
    # 위치 인자를 허용하면 호출부가 순서에 기대게 되고, 필드를 하나 끼워 넣는 날 조용히 밀린다.
    params = inspect.signature(UpdateAirconUsecase.execute).parameters
    for name, p in params.items():
        if name == "self":
            continue
        assert p.kind is inspect.Parameter.KEYWORD_ONLY, f"{name} 이 위치 인자다"


def test_모르는_키는_즉시_터진다(seeded, update_aircon_usecase):
    # 채널 밖에서 불려도 조용히 무시되지 않는다.
    admin, store_id, aircon_id = seeded
    with pytest.raises(TypeError):
        update_aircon_usecase.execute(
            admin=admin, store_id=store_id, aircon_id=aircon_id, rated_kw=Decimal("9")
        )


def test_보낸_것만_바뀐다(seeded, update_aircon_usecase):
    admin, store_id, aircon_id = seeded

    result = update_aircon_usecase.execute(admin=admin, store_id=store_id, aircon_id=aircon_id, name="홀 A")

    assert (result.name, result.brand, result.model) == ("홀 A", "WINIA", "AC-1")


def test_None_을_보내면_비운다(seeded, update_aircon_usecase):
    admin, store_id, aircon_id = seeded

    result = update_aircon_usecase.execute(admin=admin, store_id=store_id, aircon_id=aircon_id, model=None)

    assert result.model is None


def test_감사에_바꾼_키만_실린다(seeded, update_aircon_usecase, caplog):
    admin, store_id, aircon_id = seeded

    with caplog.at_level("INFO"):
        update_aircon_usecase.execute(
            admin=admin, store_id=store_id, aircon_id=aircon_id, name="홀 A", model=None
        )

    payload = [r for r in caplog.records if getattr(r, "_obs", {}).get("event") == "aircon_updated"][0]._obs[
        "payload"
    ]
    assert payload["changed"] == ["model", "name"]
