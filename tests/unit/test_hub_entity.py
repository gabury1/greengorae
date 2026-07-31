"""domain/models/device — Hub 엔티티가 흡수한 규칙 테스트.

허브에 관한 판정이 도메인 서비스 세 곳과 저장소에 흩어져 있었다(격자 §3 Hub).
한 인스턴스만 보고 답이 나오는 것들을 엔티티로 모은다.
"""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device.enums.device_status import DeviceStatus
from app.core.domain.models.device.hub import Hub


NOW = datetime(2026, 7, 30, 12, 0, tzinfo=timezone.utc)
MAC = "14:C1:9F:C6:A2:38"


def _hub(**overrides) -> Hub:
    hub = Hub.provision(mac_address=MAC, now=NOW)
    return hub.model_copy(update=overrides) if overrides else hub


class TestProvision:
    def test_처음_말을_걸면_수신_중으로_태어난다(self):
        # 최초 접속 자체가 살아 있다는 증거다 — 연결 전(PROVISIONING)으로 두면
        # 첫 보고가 온 허브가 죽은 것으로 보인다.
        hub = Hub.provision(mac_address=MAC, now=NOW)
        assert hub.status is DeviceStatus.ONLINE
        assert hub.last_seen_at == NOW

    def test_이름을_모르면_MAC_을_자리표시자로_쓴다(self):
        assert Hub.provision(mac_address=MAC, now=NOW).name == MAC

    def test_펌웨어를_모른다고_적는다(self):
        # None 이 아니라 "unknown" — 아직 보고를 안 받았다는 사실을 남긴다.
        assert Hub.provision(mac_address=MAC, now=NOW).firmware_version == "unknown"

    def test_아직_매장이_없다(self):
        hub = Hub.provision(mac_address=MAC, now=NOW)
        assert hub.store_id is None
        assert hub.is_registered() is False

    def test_식별자는_스스로_만든다(self):
        assert Hub.provision(mac_address=MAC, now=NOW).id != Hub.provision(mac_address=MAC, now=NOW).id


class TestEffectiveStatus:
    def test_임계_안에_보고했으면_수신_중이다(self):
        hub = _hub()
        assert hub.effective_status(NOW + timedelta(seconds=899)) is DeviceStatus.ONLINE
        assert hub.is_online(NOW + timedelta(seconds=899)) is True

    def test_임계를_넘게_조용하면_끊긴_것으로_본다(self):
        hub = _hub()
        assert hub.effective_status(NOW + timedelta(seconds=901)) is DeviceStatus.OFFLINE
        assert hub.is_online(NOW + timedelta(seconds=901)) is False

    def test_임계는_heartbeat_세_주기다(self):
        # 5분 주기 × 3 = 900초. QoS0 heartbeat 한 번 유실에 깜빡이지 않도록.
        assert Hub.OFFLINE_THRESHOLD_SECONDS == 900

    def test_저장된_상태를_바꾸지_않는다(self):
        # G-4 가 고치려는 것 — 이 판정 결과를 status 에 담으면 쓰기 경로에서
        # OFFLINE 이 DB 로 되돌아 써진다. 물어보되 담지 않는다.
        hub = _hub()
        hub.effective_status(NOW + timedelta(days=1))
        assert hub.status is DeviceStatus.ONLINE

    def test_수신_중이_아니면_임계를_안_본다(self):
        hub = _hub(status=DeviceStatus.PROVISIONING)
        assert hub.effective_status(NOW + timedelta(days=1)) is DeviceStatus.PROVISIONING

    def test_한_번도_보고_안_했으면_등록_시각으로_잰다(self):
        hub = _hub(last_seen_at=None)
        assert hub.effective_status(NOW + timedelta(seconds=10)) is DeviceStatus.ONLINE
        assert hub.effective_status(NOW + timedelta(seconds=901)) is DeviceStatus.OFFLINE

    def test_시간대_없는_값도_UTC_로_비교한다(self):
        # 저장소에서 tz 없이 올라오는 값이 있다 — 비교에서 터지면 조회가 통째로 죽는다.
        hub = _hub(last_seen_at=NOW.replace(tzinfo=None))
        assert hub.effective_status(NOW + timedelta(seconds=10)) is DeviceStatus.ONLINE


class TestMarkSeen:
    def test_보고를_받으면_수신_중으로_돌아온다(self):
        later = NOW + timedelta(hours=2)
        hub = _hub(status=DeviceStatus.OFFLINE)
        hub.mark_seen(now=later)
        assert hub.status is DeviceStatus.ONLINE
        assert hub.last_seen_at == later
        assert hub.updated_at == later


class TestRegistration:
    def test_매장에_붙이면_등록된_것이다(self):
        store_id, later = uuid4(), NOW + timedelta(minutes=1)
        hub = _hub()
        hub.assign_to_store(store_id, name="본죽 안양성원점 허브", now=later)
        assert hub.store_id == store_id
        assert hub.name == "본죽 안양성원점 허브"
        assert hub.is_registered() is True
        assert hub.updated_at == later

    def test_이미_다른_매장이_선점했으면_거부한다(self):
        hub = _hub(store_id=uuid4())
        with pytest.raises(AppException) as exc:
            hub.assign_to_store(uuid4(), name="x", now=NOW)
        assert exc.value.error_code is DeviceErrorCode.HUB_ALREADY_REGISTERED

    def test_소속_매장을_묻는다(self):
        store_id = uuid4()
        hub = _hub(store_id=store_id)
        assert hub.belongs_to_store(store_id) is True
        assert hub.belongs_to_store(uuid4()) is False

    def test_매장이_없으면_어디에도_소속되지_않는다(self):
        assert _hub().belongs_to_store(uuid4()) is False

    def test_해제하면_매장이_떨어진다(self):
        later = NOW + timedelta(minutes=1)
        hub = _hub(store_id=uuid4())
        hub.release_from_store(now=later)
        assert hub.store_id is None
        assert hub.is_registered() is False
        assert hub.updated_at == later

    def test_해제는_멱등이다(self):
        # 이미 떨어진 허브를 다시 해제해도 탈이 없다 — 소유권 가드는 조회가 이미 걸렀다.
        hub = _hub()
        hub.release_from_store(now=NOW)
        assert hub.store_id is None


class TestRename:
    """등록이 끝난 뒤 이름을 바꾸는 능력 — `assign_to_store` 가 못 지는 자리."""

    def test_등록된_허브도_이름을_바꾼다(self):
        # `assign_to_store` 는 등록된 허브를 거부하므로(위 테스트), 등록 후 이름 변경은
        # 그 메서드로 못 한다. 저장소의 `update_hub_name` 이 U 슬롯으로 흡수되면서
        # 그 능력이 여기로 옮겨왔다.
        later = NOW + timedelta(minutes=1)
        hub = _hub(store_id=uuid4(), name="옛 이름")
        hub.rename("새 이름", now=later)
        assert hub.name == "새 이름"
        assert hub.updated_at == later

    def test_소속을_건드리지_않는다(self):
        store_id = uuid4()
        hub = _hub(store_id=store_id)
        hub.rename("새 이름", now=NOW + timedelta(minutes=1))
        assert hub.store_id == store_id

    def test_미등록_허브도_이름을_바꾼다(self):
        # 등록 여부와 무관하다 — 구 `update_hub_name` 도 그랬다(능력 축소 금지).
        hub = _hub()
        hub.rename("새 이름", now=NOW)
        assert hub.name == "새 이름"
        assert hub.is_registered() is False


class TestReportingDeviceContract:
    """`ReportingDevice` 는 자식 필드를 **이름으로 읽는다** — 그 계약이 지켜지나."""

    def test_상속하면서_필드를_빠뜨리면_정의_시점에_막힌다(self):
        # 부모에 필드를 선언하면 응답 JSON 키 순서가 밀려서 못 한다. 그래서 계약이
        # 코드에 없는데, 이 훅이 "호출해야 터지는 것"을 "import 만 해도 터지는 것"으로 당긴다.
        from pydantic import BaseModel

        from app.core.domain.models.device.reporting_device import ReportingDevice

        with pytest.raises(TypeError) as exc:

            class Broken(ReportingDevice, BaseModel):
                id: int
                device_status: str = "ONLINE"  # `status` 를 개명한 척

        assert "status" in str(exc.value)

    def test_허브와_노드가_같은_판정을_임계만_달리_쓴다(self):
        from app.core.domain.models.device.node import Node

        assert Hub.OFFLINE_THRESHOLD_SECONDS == 900
        assert Node.OFFLINE_THRESHOLD_SECONDS == 90
        # 판정 자체는 한 곳 — 상속으로 물려받은 같은 함수다.
        assert Hub.effective_status is Node.effective_status

    def test_주입받은_임계가_기본값을_이긴다(self):
        # 운영 튜닝(`Settings.hub_offline_threshold_seconds`)이 조용히 무시되면 안 된다.
        hub = _hub()
        late = NOW + timedelta(seconds=200)
        assert hub.effective_status(late) is DeviceStatus.ONLINE  # 기본 900 안쪽
        assert hub.effective_status(late, threshold_seconds=100) is DeviceStatus.OFFLINE
