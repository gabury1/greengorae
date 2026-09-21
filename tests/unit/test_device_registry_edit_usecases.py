"""기기 대장 수정·삭제·폐기 창구가 **DB 밖에서** 지는 것을 재는 그물.

형제 파일 `tests/integration/test_device_registry_edit_db.py` 는 두 테이블이 한 트랜잭션
에서 움직이는지를 실 DB 로 잰다. 여기서 재는 것은 그 앞에 있는 것들 — 저장까지 못 가고
거절돼야 하는 요청, 그리고 저장 뒤에 남아야 하는 감사다. 다섯이다:

1. **빈 본문이 400 이다**(설계 결정 D7). 레포에 두 선례가 공존하는데(`update_aircon`
   통과 / `update_membership` 거절) 대장은 사람이 손으로 치는 창구라 빈 요청이 사고
   신호다. **거절이 대상을 잠그기 전이라는 것까지** 잰다 — 순서가 뒤집히면 없는 MAC 에
   빈 본문을 보낼 때 400 이 404 로 바뀐다.
2. **용도 전환은 단독 전송만이다**(설계 제약 C6). 전환은 배치 줄까지 건드리는데 PATCH 의
   부분 수정 의미상 그 파장이 안 보인다.
3. **`mac_address`·`retired_at` 을 본문에 실으면 거절**이다 — *"조용히 무시 ⛔"*.
   `extra="forbid"` 가 그 일을 하므로 사라지면 여기서 빨개진다.
4. **전환 감사가 수정 감사와 갈린다.** `changed=["device_type"]` 로 뭉뚱그리면 배치 줄과
   페어링까지 움직인 사건이 메모 수정과 같은 줄로 읽힌다.
5. **배치 게이트가 세 창구에 한 자리다**(`placement_conflict.ensure_not_deployed`). 삭제·
   폐기·용도 전환이 같은 배치에 같은 코드를 내고 **행위 단어만** 다른지를 맞대 본다 —
   갈려 있으면 한 창구만 고쳐도 나머지 둘이 옛 규칙으로 남은 채 전부 초록이다.

NOTE `tests/wire/` 는 유즈케이스를 stub 으로 갈아끼우고 그 stub 이 아무 인자나 받으므로,
   라우터가 `exclude_unset` 을 잃어도 그쪽은 초록으로 남는다. 그래서 라우터 관통 몇을
   여기서 잰다.
"""

from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Callable, Optional
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.common.dependencies import get_dashboard_admin_session
from app.common.error import AppException, DeviceErrorCode
from app.common.error.error_handler import register_error_handlers
from app.core.adapters.inbound.api_v1_router import api_v1_router
from app.core.application.device.device.delete_device_usecase import DeleteDeviceUsecase
from app.core.application.device.device.retire_device_usecase import (
    RestoreDeviceUsecase,
    RetireDeviceUsecase,
)
from app.core.application.device.device.update_device_usecase import UpdateDeviceUsecase
from app.core.domain.models.auth.values.session import DashboardSession
from app.core.domain.models.device.device import Device
from app.core.domain.models.device.enums.device_type import DeviceType
from app.core.domain.models.device.values.mac_address import MacAddress
from app.core.domain.services.device.device_registration_service import DeviceRegistrationService
from app.core.ports.contracts.device import DevicePlacementView

ADMIN = DashboardSession(member_id="admin-77", email="a@example.com", is_platform_admin=True)
NOW = datetime(2026, 8, 13, 0, 0, tzinfo=timezone.utc)
LATER = datetime(2026, 8, 14, 0, 0, tzinfo=timezone.utc)
MAC = "AA:BB:CC:DD:EE:01"


def _device(mac: str = MAC, device_type: str = "IR_NODE", **overrides) -> Device:
    return Device(
        mac_address=mac,
        device_type=device_type,
        created_at=NOW,
        updated_at=NOW,
        **overrides,
    )


class FakeDeviceRepository:
    """정본 R·U·D 세 슬롯만 세운 대역.

    NOTE `Protocol` 은 명시 상속해도 미구현을 abstract 로 안 잡는다. 나머지 슬롯을 비워 둔
    것이 자동으로 안 터지므로, 이 대역이 수정·삭제·폐기 경로 전용임을 여기 적어 둔다.

    **잠갔는지를 기록한다.** 거절이 잠그기 **전**인지가 이 파일이 재는 것 중 하나라
    대역이 그 사실을 남겨야 한다 — `touched` 가 비어 있다는 것이 곧 "아무것도 안 건드렸다".
    """

    def __init__(
        self,
        existing: Optional[Device] = None,
        by_serial: Optional[Device] = None,
        delete_raises: Optional[AppException] = None,
    ):
        self.existing = existing
        self.by_serial = by_serial
        self.touched: list[str] = []
        self.deleted: list[str] = []
        # 저장소 자신의 락 재확인이 낸 거절을 흉내 낸다(예: 뗀 노드에 이력이 있으면
        # DEVICE_HAS_HISTORY) — 배치 게이트(FakeDeviceQueries)와는 다른 층의 거절이다.
        self.delete_raises = delete_raises

    def find(self, *, mac_address: MacAddress, for_update: bool = False) -> Optional[Device]:
        self.touched.append("find")
        if self.existing is not None and self.existing.mac_address == mac_address:
            return self.existing
        return None

    def find_by(self, *, serial_no: str, for_update: bool = False) -> Optional[Device]:
        self.touched.append("find_by")
        return self.by_serial

    def update(self, *, mac_address: MacAddress, mutate: Callable[[Device], None]) -> Device:
        self.touched.append("update")
        if self.existing is None or self.existing.mac_address != mac_address:
            raise AppException(DeviceErrorCode.DEVICE_NOT_FOUND)
        mutate(self.existing)
        return self.existing

    def delete(self, *, mac_address: MacAddress) -> None:
        self.touched.append("delete")
        if self.delete_raises is not None:
            raise self.delete_raises
        self.deleted.append(mac_address.value)


class FakeDeviceQueries:
    """`find_device_placement` 만 세운 대역 — 삭제·폐기가 그 슬롯만 쓴다."""

    def __init__(self, placement: Optional[DevicePlacementView] = None):
        self.placement = placement
        self.asked: list[str] = []

    def find_device_placement(self, *, mac_address: MacAddress) -> Optional[DevicePlacementView]:
        self.asked.append(mac_address.value)
        return self.placement


class ExplodingNodeRepository:
    """부르면 터지는 대역 — 메모 수정 갈래가 배치 줄을 안 만진다는 것을 재기 위해서다."""

    def find_by(self, *, mac_address: str, for_update: bool = False):
        raise AssertionError("메모 수정이 배치 줄을 물었다")

    def update(self, node_id: UUID, mutate):
        raise AssertionError("메모 수정이 배치 줄을 고쳤다")


class ExplodingUnitOfWork:
    """열면 터지는 대역 — 메모 수정이 트랜잭션을 안 연다는 것을 재기 위해서다.

    쓰기가 정본 U 호출 하나면 경계가 필요 없다. 무심코 열면 그 사실이 코드에서 사라지고,
    다음 사람이 "여기는 원래 트랜잭션이 필요한 자리" 로 읽는다.
    """

    def __enter__(self):
        raise AssertionError("메모 수정이 트랜잭션을 열었다")

    def __exit__(self, exc_type, exc, tb) -> None:  # pragma: no cover - 위에서 이미 터진다
        return None


def _update(
    repository: FakeDeviceRepository, placement: Optional[DevicePlacementView] = None
) -> UpdateDeviceUsecase:
    return UpdateDeviceUsecase(
        repository,
        ExplodingNodeRepository(),
        FakeDeviceQueries(placement),
        ExplodingUnitOfWork(),
        # `serial_no` 충돌 판정은 이 창구가 안 진다 — 등록 창구와 같은 서비스에 넘긴다.
        DeviceRegistrationService(repository),
        clock=lambda: LATER,
    )


def audit_records(caplog, event: str) -> list:
    return [r for r in caplog.records if getattr(r, "_obs", {}).get("event") == event]


# ── 거절이 먼저다 ────────────────────────────────────────────────────────────


def test_빈_본문은_대상을_잠그기_전에_400_으로_거절한다():
    """`update_membership` 과 같은 순서다 — 뒤집으면 없는 MAC 의 빈 본문이 404 가 된다."""
    repository = FakeDeviceRepository()  # 이 MAC 의 대장 줄이 아예 없는 상태다

    with pytest.raises(AppException) as raised:
        _update(repository).execute(admin=ADMIN, mac_address=MAC)

    assert raised.value.error_code is DeviceErrorCode.INVALID_DEVICE_PAYLOAD
    assert repository.touched == [], "거절이 대상을 잠근 뒤였다 — 그러면 404 가 400 을 가린다"


def test_전환을_다른_필드와_섞어_보내면_400_이다():
    """전환은 메모 수정과 성격이 다르다 — 단독 전송을 강제해 사람이 알고 누르게 한다(C6)."""
    repository = FakeDeviceRepository(existing=_device())

    with pytest.raises(AppException) as raised:
        _update(repository).execute(
            admin=ADMIN, mac_address=MAC, device_type=DeviceType.SENSOR_NODE, note="같이 보냄"
        )

    assert raised.value.error_code is DeviceErrorCode.DEVICE_TYPE_CHANGE_NOT_ALONE
    assert repository.touched == [], "섞인 요청이 저장까지 갔다"


def test_없는_MAC_의_메모_수정은_404_다():
    repository = FakeDeviceRepository()

    with pytest.raises(AppException) as raised:
        _update(repository).execute(admin=ADMIN, mac_address=MAC, note="아무거나")

    assert raised.value.error_code is DeviceErrorCode.DEVICE_NOT_FOUND


def test_남이_쓰는_일련번호는_409_이고_없는_MAC_이면_404_가_먼저다():
    """없는 것을 고치려는 요청의 첫 사실은 "그런 물건이 없다" 다 — 충돌 판정보다 앞이다."""
    absent = FakeDeviceRepository(by_serial=_device("AA:BB:CC:DD:EE:09"))
    with pytest.raises(AppException) as missing:
        _update(absent).execute(admin=ADMIN, mac_address=MAC, serial_no="SN-1")
    assert missing.value.error_code is DeviceErrorCode.DEVICE_NOT_FOUND

    taken = FakeDeviceRepository(existing=_device(), by_serial=_device("AA:BB:CC:DD:EE:09"))
    with pytest.raises(AppException) as collided:
        _update(taken).execute(admin=ADMIN, mac_address=MAC, serial_no="SN-1")
    assert collided.value.error_code is DeviceErrorCode.DEVICE_SERIAL_NO_TAKEN
    assert "update" not in taken.touched, "거절했는데 저장이 나갔다"


def test_자기_일련번호를_다시_보내는_것은_충돌이_아니다():
    """소유자가 자신이면 통과한다 — 아니면 오타 한 글자를 고칠 때마다 409 가 난다."""
    device = _device(serial_no="SN-1")
    repository = FakeDeviceRepository(existing=device, by_serial=device)

    _update(repository).execute(admin=ADMIN, mac_address=MAC, serial_no="SN-1")

    assert "update" in repository.touched


# ── 보낸 키만 바뀐다 ─────────────────────────────────────────────────────────


def test_안_보낸_칸은_안_건드리고_null_은_비운다():
    """`NOT_SENT` 표식이 지는 구분이다 — 기본값을 `None` 으로 두면 둘이 합쳐진다."""
    repository = FakeDeviceRepository(existing=_device(model="TEMPIO-N1", note="창고 3번"))

    _update(repository).execute(admin=ADMIN, mac_address=MAC, note=None)

    assert repository.existing.note is None, "`null` 이 비우기로 안 읽혔다"
    assert repository.existing.model == "TEMPIO-N1", "안 보낸 칸이 지워졌다"
    assert repository.existing.updated_at == LATER


# ── 감사 ─────────────────────────────────────────────────────────────────────


def test_수정_감사가_무엇을_바꿨는지까지_남긴다(caplog):
    repository = FakeDeviceRepository(existing=_device())

    with caplog.at_level("INFO"):
        _update(repository).execute(admin=ADMIN, mac_address=MAC, note="회수", model="M-1")

    records = audit_records(caplog, "device_updated")
    assert len(records) == 1
    payload = records[0]._obs["payload"]
    assert payload["member_id"] == ADMIN.member_id
    assert payload["mac_address"] == MAC
    # 정렬해 남긴다 — 키 순서가 요청마다 흔들리면 같은 사건이 다른 줄로 읽힌다.
    assert payload["changed"] == ["model", "note"]


def test_전환_감사는_수정_감사와_다른_이벤트다(caplog):
    """`changed=["device_type"]` 로 뭉뚱그리면 배치 줄까지 움직인 사건이 메모 수정처럼 읽힌다."""
    aircon_id = uuid4()
    node = SimpleNamespace(
        id=uuid4(),
        aircon_id=aircon_id,
        node_type=SimpleNamespace(value="SENSOR_NODE"),
    )

    class FakeNodeRepository:
        """배치 줄이 함께 움직였는지만 본다 — 어느 노드를 고쳤는지 기록한다."""

        def __init__(self):
            self.updated: list[UUID] = []

        def find_by(self, *, mac_address: str, for_update: bool = False):
            return node

        def update(self, node_id: UUID, mutate):
            self.updated.append(node_id)
            return node

    class FakeUnitOfWork:
        """제약을 미뤘는지를 센다 — 복합 FK 가 양방향이라 그것 없이는 커밋이 터진다."""

        def __init__(self):
            self.deferred = 0

        def __enter__(self):
            return self

        def defer_constraints(self) -> None:
            self.deferred += 1

        def __exit__(self, exc_type, exc, tb) -> None:
            return None

    repository = FakeDeviceRepository(existing=_device(device_type="SENSOR_NODE"))
    nodes = FakeNodeRepository()
    unit_of_work = FakeUnitOfWork()

    with caplog.at_level("INFO"):
        result = UpdateDeviceUsecase(
            repository,
            nodes,
            FakeDeviceQueries(),
            unit_of_work,
            DeviceRegistrationService(repository),
            clock=lambda: LATER,
        ).execute(admin=ADMIN, mac_address=MAC, device_type=DeviceType.IR_NODE)

    assert audit_records(caplog, "device_updated") == [], "전환이 수정 감사로 뭉뚱그려졌다"
    records = audit_records(caplog, "device_converted")
    assert len(records) == 1
    assert records[0]._obs["payload"]["unpaired_from"] == str(aircon_id)
    # 응답에도 실린다 — 조용히 끊고 200 만 주면 사람이 모른다.
    assert result.unpaired_from == aircon_id
    # 복합 FK 가 양방향이라 미루지 않으면 어느 쪽을 먼저 고쳐도 그 순간 위반이다(C6).
    assert unit_of_work.deferred == 1
    assert nodes.updated == [node.id], "대장만 바뀌고 배치 줄이 안 따라왔다"


def test_배치_줄이_있으면_삭제도_폐기도_409_고_감사가_안_남는다(caplog):
    placement = DevicePlacementView(
        hub_id=uuid4(), hub_name="1층 허브", store_id=uuid4(), store_name="본죽 안양성원점"
    )
    repository = FakeDeviceRepository(existing=_device())
    queries = FakeDeviceQueries(placement)

    with caplog.at_level("INFO"):
        with pytest.raises(AppException) as deleting:
            DeleteDeviceUsecase(repository, queries).execute(admin=ADMIN, mac_address=MAC)
        with pytest.raises(AppException) as retiring:
            RetireDeviceUsecase(repository, queries).execute(admin=ADMIN, mac_address=MAC)

    for raised in (deleting, retiring):
        assert raised.value.error_code is DeviceErrorCode.DEVICE_DEPLOYED
        # 다음에 할 일(거기서 먼저 떼기)을 알 수 있어야 한다(설계 결정 Q3).
        assert "본죽 안양성원점" in raised.value.message and "1층 허브" in raised.value.message
    assert repository.deleted == []
    assert repository.existing.retired_at is None
    assert audit_records(caplog, "device_deleted") == []
    assert audit_records(caplog, "device_retired") == []


def test_세_창구가_같은_배치에_같은_409_를_내고_행위_단어만_다르다():
    """배치 게이트가 **한 자리**라는 것을 재는 그물.

    셋이 각자 조회하고 각자 문장을 조립하던 때는 한 창구만 고쳐도 나머지 둘이 옛 규칙으로
    남았고, 그래도 전부 초록이었다. 여기서는 세 창구의 `detail` 에서 행위 단어만 빼고
    맞대 본다 — 한 곳에서 나온 문장이면 나머지 글자가 같다.
    """
    placement = DevicePlacementView(
        hub_id=uuid4(), hub_name="1층 허브", store_id=uuid4(), store_name="본죽 안양성원점"
    )

    def _refusal(call) -> AppException:
        with pytest.raises(AppException) as raised:
            call()
        return raised.value

    refusals = {
        "삭제": _refusal(
            lambda: DeleteDeviceUsecase(
                FakeDeviceRepository(existing=_device()), FakeDeviceQueries(placement)
            ).execute(admin=ADMIN, mac_address=MAC)
        ),
        "폐기": _refusal(
            lambda: RetireDeviceUsecase(
                FakeDeviceRepository(existing=_device()), FakeDeviceQueries(placement)
            ).execute(admin=ADMIN, mac_address=MAC)
        ),
        # 전환은 배치 게이트 **앞**에 영구 사실(`can_change_type`) 거절이 있다 — 그것을
        # 통과하는 배치(SENSOR_NODE → IR_NODE)여야 배치 게이트까지 닿는다.
        "용도 전환": _refusal(
            lambda: _update(
                FakeDeviceRepository(existing=_device(device_type="SENSOR_NODE")), placement
            ).execute(admin=ADMIN, mac_address=MAC, device_type=DeviceType.IR_NODE)
        ),
    }

    for action, refused in refusals.items():
        assert refused.error_code is DeviceErrorCode.DEVICE_DEPLOYED, f"{action} 만 다른 코드를 낸다"
        assert action in (refused.detail or ""), f"{action} 창구가 자기 행위 단어를 안 실었다"
    skeletons = {refused.detail.replace(action, "…") for action, refused in refusals.items()}
    assert len(skeletons) == 1, f"창구마다 다른 문장이 나간다 — 게이트가 한 자리가 아니다: {skeletons}"


def test_배치_게이트가_창구마다_배치를_한_번씩만_묻는다():
    """게이트 한 호출이 조회와 거절을 함께 진다 — 갈리면 술어가 창구마다 자란다."""
    queries = FakeDeviceQueries(
        DevicePlacementView(hub_id=uuid4(), hub_name="1층 허브", store_id=uuid4(), store_name="본죽")
    )

    with pytest.raises(AppException):
        DeleteDeviceUsecase(FakeDeviceRepository(existing=_device()), queries).execute(
            admin=ADMIN, mac_address=MAC
        )

    assert queries.asked == [MacAddress.model_validate(MAC).value]


def test_매장에_안_붙은_허브면_매장을_지어내지_않는다():
    """`hubs.store_id` 가 nullable 이라 실재하는 상태다 — 없는 매장을 채우면 찾으러 간다."""
    queries = FakeDeviceQueries(DevicePlacementView(hub_id=uuid4(), hub_name="창고 허브"))

    with pytest.raises(AppException) as raised:
        DeleteDeviceUsecase(FakeDeviceRepository(existing=_device()), queries).execute(
            admin=ADMIN, mac_address=MAC
        )

    assert "창고 허브" in raised.value.message
    assert "매장" not in raised.value.message


def test_되살림은_배치를_묻지_않는다(caplog):
    """폐기가 배치를 안 건드렸으므로 되살림도 안 건드린다 — 그 대칭이 Q3 의 결론이다."""
    repository = FakeDeviceRepository(existing=_device(retired_at=NOW))

    with caplog.at_level("INFO"):
        result = RestoreDeviceUsecase(repository, clock=lambda: LATER).execute(admin=ADMIN, mac_address=MAC)

    assert result.retired_at is None
    assert len(audit_records(caplog, "device_restored")) == 1
    # 조회 포트를 아예 안 받는다 — 받으면 "이 유즈케이스가 배치를 본다"는 거짓 신호가 된다.
    assert "device_queries" not in RestoreDeviceUsecase.__init__.__code__.co_varnames


# ── 채널 계약 ────────────────────────────────────────────────────────────────


def _client(**usecases) -> TestClient:
    app = FastAPI()
    app.include_router(api_v1_router)
    register_error_handlers(app)
    app.state.container = SimpleNamespace(**usecases)
    app.dependency_overrides[get_dashboard_admin_session] = lambda: ADMIN
    return TestClient(app, raise_server_exceptions=False)


@pytest.mark.parametrize("body", [{"mac_address": "AA:BB:CC:DD:EE:02"}, {"retired_at": None}])
def test_바꿀_수_없는_필드를_본문에_실으면_422_다(body):
    """조용히 무시하지 않고 거절한다 — PK 는 못 고치고 폐기는 전용 창구를 지난다."""
    repository = FakeDeviceRepository(existing=_device())
    client = _client(update_device_usecase=_update(repository))

    response = client.patch(f"/api/v1/dashboard/devices/{MAC}", json=body)

    assert response.status_code == 422, response.text[:300]
    assert repository.touched == []


def test_경로의_MAC_도_표기를_접어_넘긴다():
    """`aabbccddee01` 로 불러도 같은 물건에 닿는다 — 자연키 PK 의 대가다(C1).

    NOTE 지금은 안쪽 값객체도 같은 정규화를 하므로 이 한 줄만으로는 경로 검증이 사라진
    것을 못 잡는다. 그 자리는 아래 형식 거절 테스트가 진다.
    """
    repository = FakeDeviceRepository(existing=_device())
    client = _client(update_device_usecase=_update(repository))

    response = client.patch("/api/v1/dashboard/devices/aabbccddee01", json={"note": "회수"})

    assert response.status_code == 200, response.text[:300]
    assert repository.existing.note == "회수"


@pytest.mark.parametrize(
    "call",
    [
        lambda client: client.patch("/api/v1/dashboard/devices/hello", json={"note": "x"}),
        lambda client: client.delete("/api/v1/dashboard/devices/hello"),
        lambda client: client.post("/api/v1/dashboard/devices/hello/retire"),
        lambda client: client.delete("/api/v1/dashboard/devices/hello/retire"),
    ],
)
def test_형식이_깨진_경로_MAC_은_네_창구_모두에서_422_다(call):
    """경로에서 안 거르면 안쪽 값객체가 raw `ValidationError` 로 터져 500 이 된다.

    `canonical_mac()` 은 형식이 틀리면 예외 없이 원본을 반환하는 가드라(설계 결정 D2)
    거절은 값객체가 지는데, 그 예외는 `AppException` 이 아니라 채널이 못 번역한다.
    """
    repository = FakeDeviceRepository(existing=_device())
    queries = FakeDeviceQueries()
    client = _client(
        update_device_usecase=_update(repository),
        delete_device_usecase=DeleteDeviceUsecase(repository, queries),
        retire_device_usecase=RetireDeviceUsecase(repository, queries),
        restore_device_usecase=RestoreDeviceUsecase(repository),
    )

    assert call(client).status_code == 422
    assert repository.touched == []


def test_라우터가_보낸_키만_유즈케이스로_넘긴다():
    """`exclude_unset=True` 를 잃으면 안 보낸 칸의 기본 `None` 이 "비워라"로 읽혀 메모가 지워진다."""
    repository = FakeDeviceRepository(existing=_device(model="TEMPIO-N1", note="창고 3번"))
    client = _client(update_device_usecase=_update(repository))

    response = client.patch(f"/api/v1/dashboard/devices/{MAC}", json={"note": "회수"})

    assert response.status_code == 200, response.text[:300]
    assert repository.existing.model == "TEMPIO-N1", "안 보낸 칸이 지워졌다"


def test_빈_본문은_라우터를_지나도_400_이다():
    """`{}` 는 스키마상 유효하다 — 막는 것은 도메인 실패 카탈로그다(D7)."""
    client = _client(update_device_usecase=_update(FakeDeviceRepository(existing=_device())))

    response = client.patch(f"/api/v1/dashboard/devices/{MAC}", json={})

    assert response.status_code == 400, response.text[:300]


def test_삭제_응답은_지운_물건의_값을_안_싣는다():
    """그 모양이 "아직 있다"로 읽힌다."""
    repository = FakeDeviceRepository(existing=_device())
    client = _client(delete_device_usecase=DeleteDeviceUsecase(repository, FakeDeviceQueries()))

    response = client.delete(f"/api/v1/dashboard/devices/{MAC}")

    assert response.status_code == 200, response.text[:300]
    assert response.json()["data"] is None
    assert repository.deleted == [MAC]


def test_뗀_노드에_이력이_남아_있으면_삭제가_409_device_has_history_다():
    """저장소 자신의 재확인(락 안에서 처음 드러난 이력)이 낸 409 도 그대로 나간다.

    배치 게이트(`ensure_not_deployed`)와는 다른 층의 거절이다 — 배치는 없지만
    (뗀 노드) 이력이 남아 있는 경우로, `PostgresDeviceRepository.delete` 가
    devices 락 뒤 재확인에서 처음 판정하는 자리다.
    """
    repository = FakeDeviceRepository(
        existing=_device(), delete_raises=AppException(DeviceErrorCode.DEVICE_HAS_HISTORY)
    )
    client = _client(delete_device_usecase=DeleteDeviceUsecase(repository, FakeDeviceQueries()))

    response = client.delete(f"/api/v1/dashboard/devices/{MAC}")

    assert response.status_code == 409, response.text[:300]
    assert response.json()["code"] == "DEVICE_HAS_HISTORY"
    assert repository.deleted == []
