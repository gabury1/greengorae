"""success() 응답 래퍼 직렬화 테스트.

도메인 모델은 UUID/datetime/Decimal 필드를 가지므로, success()가
이를 JSON 호환 값(str/float)으로 변환하지 못하면 JSONResponse 렌더링에서
TypeError(HTTP 500)가 발생한다. 빈 목록은 통과하므로 반드시 실데이터로 검증한다.
"""

import json
from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

from app.common.response import success
from app.core.domain.models.device.aircon import Aircon
from app.core.domain.models.device.hub import Hub


def _body(response) -> dict:
    return json.loads(response.body)


def _make_hub() -> Hub:
    return Hub(
        id=uuid4(),
        store_id=uuid4(),
        name="테스트 허브",
        mac_address="AA:BB:CC:DD:EE:00",
        firmware_version="1.0.0",
        ip_address=None,
        status="ONLINE",
        last_seen_at=datetime(2026, 6, 10, 12, 0, tzinfo=timezone.utc),
        created_at=datetime(2026, 6, 10, 10, 0, tzinfo=timezone.utc),
        updated_at=datetime(2026, 6, 10, 12, 0, tzinfo=timezone.utc),
    )


def test_success_serializes_model_with_uuid_datetime():
    """단일 도메인 모델: UUID→str, datetime→ISO 문자열."""
    hub = _make_hub()

    body = _body(success(hub))

    assert body["status"] == 200
    assert body["data"]["id"] == str(hub.id)
    assert body["data"]["status"] == "ONLINE"
    assert isinstance(body["data"]["last_seen_at"], str)


def test_success_serializes_model_list():
    """모델 리스트 — 목록 엔드포인트(허브/에어컨 목록)와 동일한 모양."""
    hubs = [_make_hub(), _make_hub()]

    body = _body(success(hubs))

    assert len(body["data"]) == 2
    assert all(isinstance(item["id"], str) for item in body["data"])


def test_success_serializes_decimal_field():
    """Aircon.rated_kw 같은 Decimal 필드 → JSON 숫자."""
    aircon = Aircon(
        id=uuid4(),
        store_id=uuid4(),
        name="홀 에어컨",
        brand="WINIA",
        protocol="TCL112AC",
        model=None,
        rated_kw=Decimal("2.5"),
        install_location=None,
        status="ACTIVE",
        created_at=datetime(2026, 6, 10, 10, 0, tzinfo=timezone.utc),
        updated_at=datetime(2026, 6, 10, 10, 0, tzinfo=timezone.utc),
    )

    body = _body(success(aircon))

    assert float(body["data"]["rated_kw"]) == 2.5


def test_success_serializes_raw_dict_with_uuid_value():
    """모델이 아닌 dict에 UUID 값을 직접 넣는 경우(라우터 일부 패턴)."""
    aircon_id = uuid4()

    body = _body(success({"aircon_id": aircon_id, "unpaired_nodes": 2}))

    assert body["data"]["aircon_id"] == str(aircon_id)
    assert body["data"]["unpaired_nodes"] == 2


def test_success_none_data():
    """data 없는 성공 응답(페어링/언페어 등) — 기존 동작 유지."""
    body = _body(success())

    assert body == {"status": 200, "data": None, "message": None}
