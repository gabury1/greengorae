"""기기 대장 창구 둘(등록·재고목록)이 무엇을 지는지 재는 그물.

무엇을 재나 — 창구가 **wire 밖에서** 지는 것 넷이다:

1. 등록이 표기를 접는다. `aabbccddee01` 로 들어온 MAC 이 `AA:BB:CC:DD:EE:01` 로 저장돼야
   같은 물건이 대장에 두 줄로 안 갈린다(자연키 PK 의 대가, 설계 제약 C1).
2. 중복 MAC 이 409 다. **전용 코드**여야 한다 — 배치 어휘(`HUB_ALREADY_REGISTERED`)를
   재활용하면 창고에 물건을 올리려던 사람에게 "매장에 등록됐다"고 답하게 된다(Q1).
3. 등록 감사에 행위자가 실린다. `CreateAirconUsecase` 가 라우터에서 세션을 `_admin` 으로
   버려 payload 에 "누가"가 없던 사고를 여기서 되풀이하지 않는다.
4. 목록이 `{items, total}` 봉투로 나간다(D8). 배열로 나가면 상한에 닿은 응답을 받은 쪽이
   전부인지 잘린 것인지 못 가른다 — `ListWorkOrdersUsecase` 가 `HACK` 으로 자백한 자리다.

NOTE 등록은 **라우터 관통까지** 잰다. `tests/wire/` 는 유즈케이스를 stub 으로 갈아끼우고
   그 stub 이 아무 인자나 받으므로, 라우터가 세션을 안 넘겨도 그쪽은 초록으로 남는다.
"""

from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Optional
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.common.dependencies import get_dashboard_admin_session
from app.common.error import AppException, DeviceErrorCode
from app.common.error.error_handler import register_error_handlers
from app.core.adapters.inbound.api_v1_router import api_v1_router
from app.core.application.device.device.list_devices_usecase import ListDevicesUsecase
from app.core.application.device.device.register_device_usecase import RegisterDeviceUsecase
from app.core.application.device.device.update_device_usecase import UpdateDeviceUsecase
from app.core.domain.models.auth.values.session import DashboardSession
from app.core.domain.models.device.device import Device
from app.core.domain.models.device.enums.device_type import DeviceType
from app.core.domain.models.device.values.mac_address import MacAddress
from app.core.domain.services.device.device_registration_service import DeviceRegistrationService
from app.core.ports.contracts.device import DeviceInventoryPageView, DeviceInventoryView

ADMIN = DashboardSession(member_id="admin-77", email="a@example.com", is_platform_admin=True)
NOW = datetime(2026, 8, 13, 0, 0, tzinfo=timezone.utc)


class FakeDeviceRepository:
    """`DeviceRepository` 의 C·R 세 슬롯만 세운 대역 — 등록 경로가 그것만 쓴다.

    NOTE `Protocol` 은 명시 상속해도 미구현을 abstract 로 안 잡는다. 나머지 슬롯을 비워 둔
    것이 자동으로 안 터지므로, 이 대역이 등록 경로 전용이라는 사실을 여기 적어 둔다.
    """

    def __init__(self, existing: Optional[Device] = None, by_serial: Optional[Device] = None):
        self.existing = existing
        self.by_serial = by_serial
        self.created: list[Device] = []
        self.looked_up: list[str] = []

    def find(self, *, mac_address: MacAddress, for_update: bool = False) -> Optional[Device]:
        self.looked_up.append(mac_address.value)
        if self.existing is not None and self.existing.mac_address == mac_address:
            return self.existing
        return None

    def find_by(self, *, serial_no: str, for_update: bool = False) -> Optional[Device]:
        self.looked_up.append(f"serial:{serial_no}")
        return self.by_serial

    def create(self, device: Device) -> Device:
        self.created.append(device)
        return device


class FakeDeviceQueries:
    """`DeviceQueries.list_devices` 만 세운 대역 — 목록 유즈케이스가 그 슬롯만 쓴다."""

    def __init__(self, page: DeviceInventoryPageView):
        self.page = page
        self.calls: list[dict] = []

    def list_devices(self, **filters) -> DeviceInventoryPageView:
        self.calls.append(filters)
        return self.page


def _device(mac: str = "AA:BB:CC:DD:EE:01", device_type: str = "HUB", **overrides) -> Device:
    return Device(
        mac_address=mac,
        device_type=device_type,
        created_at=NOW,
        updated_at=NOW,
        **overrides,
    )


def _usecase(repository: FakeDeviceRepository) -> RegisterDeviceUsecase:
    return RegisterDeviceUsecase(DeviceRegistrationService(repository), clock=lambda: NOW)


def audit_records(caplog, event: str) -> list:
    return [r for r in caplog.records if getattr(r, "_obs", {}).get("event") == event]


def test_등록이_MAC_표기를_canonical_로_접어_저장한다():
    repository = FakeDeviceRepository()

    result = _usecase(repository).execute(admin=ADMIN, mac_address="aabbccddee01", device_type=DeviceType.HUB)

    assert repository.created[0].mac_address.value == "AA:BB:CC:DD:EE:01"
    assert result.mac_address == "AA:BB:CC:DD:EE:01"
    # 조회도 접힌 값으로 나가야 한다 — 원문으로 물으면 이미 있는 행을 못 찾아 중복이 샌다.
    assert repository.looked_up == ["AA:BB:CC:DD:EE:01"]


def test_등록_직후에는_배치가_없다():
    """등록이 만드는 것은 대장 한 줄뿐이다 — 배치 줄은 `announce` 가 만든다."""
    result = _usecase(FakeDeviceRepository()).execute(
        admin=ADMIN, mac_address="AA:BB:CC:DD:EE:01", device_type=DeviceType.SENSOR_NODE
    )

    assert result.store_id is None and result.store_name is None
    assert result.retired_at is None


def test_같은_MAC_재등록은_전용_코드로_거절한다():
    repository = FakeDeviceRepository(existing=_device())

    with pytest.raises(AppException) as raised:
        _usecase(repository).execute(admin=ADMIN, mac_address="AA:BB:CC:DD:EE:01", device_type=DeviceType.HUB)

    assert raised.value.error_code is DeviceErrorCode.DEVICE_ALREADY_REGISTERED, (
        "배치 어휘를 재활용하면 창고 등록 실패가 '매장에 등록됐다'로 읽힌다(Q1)"
    )
    assert repository.created == [], "거절했는데 저장이 나갔다"


def test_등록_감사가_행위자와_대상을_댄다(caplog):
    with caplog.at_level("INFO"):
        _usecase(FakeDeviceRepository()).execute(
            admin=ADMIN, mac_address="AA:BB:CC:DD:EE:01", device_type=DeviceType.IR_NODE
        )

    records = audit_records(caplog, "device_registered")
    assert len(records) == 1
    payload = records[0]._obs["payload"]
    assert payload["member_id"] == ADMIN.member_id, f"행위자가 없다 (payload={payload})"
    assert payload["mac_address"] == "AA:BB:CC:DD:EE:01"
    assert payload["device_type"] == "IR_NODE"


def test_거절된_등록은_감사를_안_남긴다(caplog):
    """감사는 쓰기 **뒤**다 — 앞에 두면 '등록됐다'가 거짓이 된다."""
    repository = FakeDeviceRepository(existing=_device())

    with caplog.at_level("INFO"), pytest.raises(AppException):
        _usecase(repository).execute(admin=ADMIN, mac_address="AA:BB:CC:DD:EE:01", device_type=DeviceType.HUB)

    assert audit_records(caplog, "device_registered") == []


def test_라우터가_세션을_유즈케이스까지_넘긴다(caplog):
    """라우트부터 감사까지 한 줄로 관통해서 잰다 — wire 가 못 보는 자리다."""
    usecase = _usecase(FakeDeviceRepository())

    app = FastAPI()
    app.include_router(api_v1_router)
    register_error_handlers(app)
    app.state.container = SimpleNamespace(register_device_usecase=usecase)
    app.dependency_overrides[get_dashboard_admin_session] = lambda: ADMIN
    client = TestClient(app, raise_server_exceptions=False)

    with caplog.at_level("INFO"):
        response = client.post(
            "/api/v1/dashboard/devices",
            json={"mac_address": "aabbccddee01", "device_type": "HUB"},
        )

    assert response.status_code == 200, response.text[:200]
    records = audit_records(caplog, "device_registered")
    assert len(records) == 1, "라우트를 지났는데 감사가 안 남았다"
    assert records[0]._obs["payload"]["member_id"] == ADMIN.member_id


def test_라우터가_형식_틀린_MAC_을_422_로_거른다():
    """값객체의 거절이 raw pydantic 예외로 새면 500 이 된다 — 채널에서 접어 422 로 낸다."""
    app = FastAPI()
    app.include_router(api_v1_router)
    register_error_handlers(app)
    app.state.container = SimpleNamespace(register_device_usecase=_usecase(FakeDeviceRepository()))
    app.dependency_overrides[get_dashboard_admin_session] = lambda: ADMIN
    client = TestClient(app, raise_server_exceptions=False)

    response = client.post(
        "/api/v1/dashboard/devices",
        json={"mac_address": "hello", "device_type": "HUB"},
    )

    assert response.status_code == 422, response.text[:200]


def test_목록이_봉투를_씌우고_필터를_그대로_넘긴다():
    store_id = uuid4()
    queries = FakeDeviceQueries(
        DeviceInventoryPageView(
            items=[
                DeviceInventoryView(device=_device(), store_id=store_id, store_name="본죽 안양성원점"),
                DeviceInventoryView(device=_device("AA:BB:CC:DD:EE:02", "IR_NODE")),
            ],
            total=7,
        )
    )

    result = ListDevicesUsecase(queries).execute(device_type=DeviceType.HUB, deployed=True, limit=2)

    # 봉투 — `total` 이 `len(items)` 와 갈린다. 그 차이가 곧 "잘렸다"는 신호다.
    assert result.total == 7 and len(result.items) == 2
    assert (result.items[0].store_id, result.items[0].store_name) == (store_id, "본죽 안양성원점")
    # 미배치 줄은 두 칸이 함께 빈다 — `bool` 한 칸으로 접지 않은 이유다(D9).
    assert result.items[1].store_id is None and result.items[1].store_name is None
    # 어휘를 그대로 넘긴다 — 문자열로 접으면 조회 포트의 타입 선언이 거짓이 된다.
    assert queries.calls == [{"device_type": DeviceType.HUB, "deployed": True, "retired": False, "limit": 2}]


def test_목록의_기본은_보유_중만이다():
    queries = FakeDeviceQueries(DeviceInventoryPageView())

    ListDevicesUsecase(queries).execute()

    assert queries.calls[0]["retired"] is False, "기본이 폐기 포함이면 재고 수가 부풀려진다"


class _Unused:
    """부르면 터지는 대역 — 충돌 판정 갈래는 이 협력자들을 안 만진다.

    수정 창구는 배치 줄·조회 포트·트랜잭션도 함께 받지만, 일련번호가 이미 남의 것이면
    그 셋에 닿기 전에 거절된다. 대역이 조용히 응답하면 그 사실이 안 재진다.
    """

    def __getattr__(self, name: str):
        raise AssertionError(f"충돌 판정이 안 써야 할 협력자를 불렀다: {name}")


def _update(repository: FakeDeviceRepository) -> UpdateDeviceUsecase:
    """수정 창구를 충돌 판정에 필요한 것만으로 조립한다."""
    return UpdateDeviceUsecase(
        repository,
        _Unused(),
        _Unused(),
        _Unused(),
        DeviceRegistrationService(repository),
        clock=lambda: NOW,
    )


class TestSerialNumberCollision:
    """같은 제약을 두 창구가 같은 답으로 접는가 — 등록도 수정과 같이 409 여야 한다.

    `uq_devices_serial_no` 는 조건 없는 UNIQUE 라 값이 겹치면 저장 시점에 터진다. 그 거절을
    번역하지 않으면 무번역 `IntegrityError` 가 포괄 핸들러까지 올라가 **500** 이 된다 —
    관리자는 무엇이 잘못됐는지 못 본다. 수정 창구(`UpdateDeviceUsecase`)는 이미 409 로 접으므로,
    같은 값에 창구마다 다른 답이 나오면 그 자체가 결함이다.
    """

    def test_남이_쓰는_일련번호로_등록하면_409_다(self):
        owner = _device(mac="AA:BB:CC:DD:EE:09", serial_no="SN-1")
        repository = FakeDeviceRepository(by_serial=owner)

        with pytest.raises(AppException) as raised:
            _usecase(repository).execute(
                admin=ADMIN,
                mac_address="AA:BB:CC:DD:EE:01",
                device_type=DeviceType.SENSOR_NODE,
                serial_no="SN-1",
            )

        assert raised.value.error_code is DeviceErrorCode.DEVICE_SERIAL_NO_TAKEN
        assert repository.created == [], "거절했는데 저장이 나갔다"

    def test_두_창구가_같은_충돌에_같은_말을_한다(self):
        """등록과 수정이 **같은 코드·글자까지 같은 detail** 을 낸다.

        이것이 판정을 한 자리(`DeviceRegistrationService.ensure_serial_no_free`)에 둔
        이유의 서명이다. 판정이 두 벌이면 한쪽 문구만 고쳐도 두 창구가 갈리는데, 그
        갈림은 아무 데서도 안 터지므로 사람이 화면 둘을 나란히 보기 전엔 모른다.
        """
        owner = _device(mac="AA:BB:CC:DD:EE:09", serial_no="SN-1")
        target = "AA:BB:CC:DD:EE:01"

        with pytest.raises(AppException) as registering:
            _usecase(FakeDeviceRepository(by_serial=owner)).execute(
                admin=ADMIN,
                mac_address=target,
                device_type=DeviceType.SENSOR_NODE,
                serial_no="SN-1",
            )

        editing = FakeDeviceRepository(existing=_device(mac=target), by_serial=owner)
        with pytest.raises(AppException) as updating:
            _update(editing).execute(admin=ADMIN, mac_address=target, serial_no="SN-1")

        assert registering.value.error_code is updating.value.error_code
        assert registering.value.detail == updating.value.detail
        assert owner.mac_address.value in registering.value.detail, "누가 쓰고 있는지가 빠졌다"

    def test_주인이_exclude_와_같으면_통과한다(self):
        """자기 제외는 판정 슬롯이 진다 — 수정 창구가 대상 자신을 `exclude` 로 넘긴다.

        이 갈래를 잃으면 오타 한 글자를 고칠 때마다 자기가 쓰던 번호와 부딪혀 409 가 난다.
        등록은 이 인자를 안 넘긴다 — 아직 "자기 것" 이라 부를 대장 줄이 없다.
        """
        target = "AA:BB:CC:DD:EE:01"
        mine = _device(mac=target, serial_no="SN-1")
        repository = FakeDeviceRepository(existing=mine, by_serial=mine)

        DeviceRegistrationService(repository).ensure_serial_no_free("SN-1", exclude=mine.mac_address)

        assert repository.looked_up == ["serial:SN-1"], "자기 것인지 묻지도 않았다"

    def test_미기재는_여럿_공존한다(self):
        # Postgres 의 UNIQUE 는 NULL 을 서로 다르게 본다 — 안 적은 물건끼리는 안 부딪친다.
        repository = FakeDeviceRepository(by_serial=_device(mac="AA:BB:CC:DD:EE:09"))

        _usecase(repository).execute(
            admin=ADMIN, mac_address="AA:BB:CC:DD:EE:01", device_type=DeviceType.SENSOR_NODE, serial_no=None
        )

        assert len(repository.created) == 1
        assert "serial:None" not in repository.looked_up, "안 적은 값으로 충돌을 물었다"
