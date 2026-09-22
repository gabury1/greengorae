"""domain/models/device — Node 엔티티가 흡수한 규칙 테스트.

페어링 여부 판정이 `PairingService` 와 `node_service` 에 **2벌**로 있었고,
보고 주기 범위는 DTO 와 `NodeConfigService` 에 **2벌**이었다(격자 §4).
한 인스턴스만 보고 답이 나오는 것들을 엔티티로 모은다.
"""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device.enums.device_status import DeviceStatus
from app.core.domain.models.device.enums.node_type import NodeType
from app.core.domain.models.device.node import Node


NOW = datetime(2026, 7, 30, 12, 0, tzinfo=timezone.utc)
MAC = "44:B1:76:17:0D:2A"
HUB_ID = uuid4()


def _node(**overrides) -> Node:
    node = Node.provision(
        hub_id=HUB_ID,
        mac_address=MAC,
        node_type=NodeType.SENSOR_NODE,
        now=NOW,
    )
    return node.model_copy(update=overrides) if overrides else node


class TestProvision:
    def test_보고가_왔으면_수신_중으로_태어난다(self):
        node = Node.provision(hub_id=HUB_ID, mac_address=MAC, node_type=NodeType.SENSOR_NODE, now=NOW)
        assert node.status is DeviceStatus.ONLINE
        assert node.last_seen_at == NOW

    def test_아직_에어컨에_안_물렸다(self):
        node = Node.provision(hub_id=HUB_ID, mac_address=MAC, node_type=NodeType.IR_NODE, now=NOW)
        assert node.aircon_id is None
        assert node.is_paired() is False

    def test_펌웨어를_모른다고_적는다(self):
        assert _node().firmware_version == "unknown"

    def test_상위_허브를_반드시_안다(self):
        # 고아 노드는 태어날 수 없다 — 소속 허브가 없으면 어느 매장 것인지도 모른다.
        assert _node().hub_id == HUB_ID


class TestPlace:
    """관리자가 허브에 배치해서 태어나는 경로 — `provision`(보고로 태어남)과 뜻이 갈린다."""

    def test_수신_준비_상태로_태어난다(self):
        # `provision` 은 보고 자체가 살아있음의 증거라 ONLINE 으로 태어나지만, `place` 는
        # 아직 아무 보고도 오지 않은 채 관리자가 붙였을 뿐이다 — 살아 있다고 말할 근거가 없다.
        node = Node.place(hub_id=HUB_ID, mac_address=MAC, node_type=NodeType.SENSOR_NODE, now=NOW)

        assert node.status is DeviceStatus.PROVISIONING

    def test_아직_한_번도_보고하지_않았다(self):
        node = Node.place(hub_id=HUB_ID, mac_address=MAC, node_type=NodeType.SENSOR_NODE, now=NOW)

        assert node.last_seen_at is None

    def test_상위_허브를_그대로_받는다(self):
        node = Node.place(hub_id=HUB_ID, mac_address=MAC, node_type=NodeType.SENSOR_NODE, now=NOW)

        assert node.hub_id == HUB_ID

    def test_문자열_노드_종류도_어휘로_접는다(self):
        node = Node.place(hub_id=HUB_ID, mac_address=MAC, node_type="IR_NODE", now=NOW)

        assert node.node_type is NodeType.IR_NODE

    def test_아직_에어컨에_안_물렸다(self):
        node = Node.place(hub_id=HUB_ID, mac_address=MAC, node_type=NodeType.SENSOR_NODE, now=NOW)

        assert node.aircon_id is None

    def test_펌웨어를_모른다고_적는다(self):
        node = Node.place(hub_id=HUB_ID, mac_address=MAC, node_type=NodeType.SENSOR_NODE, now=NOW)

        assert node.firmware_version == "unknown"

    def test_생성_시각과_갱신_시각이_같은_시점이다(self):
        node = Node.place(hub_id=HUB_ID, mac_address=MAC, node_type=NodeType.SENSOR_NODE, now=NOW)

        assert node.created_at == NOW
        assert node.updated_at == NOW


class TestBelongsToHub:
    """명령이 엉뚱한 노드로 가는 것을 막는 판정.

    명령은 허브를 거쳐 BLE 로 나간다. 남의 허브에 붙은 노드 MAC 을 실어 보내면 그 허브는
    자기 주변에서 그것을 못 찾는데, **요청자는 200 과 `cmd_id` 를 받는다** — 잘못 갔다는
    것을 알 방법이 없다. MAC 한 글자만 틀려도 같은 일이 난다.
    """

    def test_제_허브면_참이다(self):
        assert _node().belongs_to_hub(HUB_ID) is True

    def test_남의_허브면_거짓이다(self):
        assert _node().belongs_to_hub(uuid4()) is False

    def test_같은_값의_다른_UUID_객체도_참이다(self):
        # 조회로 갓 만든 UUID 와 엔티티가 든 UUID 는 서로 다른 객체다. 값으로 비교해야 한다.
        from uuid import UUID

        assert _node().belongs_to_hub(UUID(str(HUB_ID))) is True

    def test_문자열로_물으면_거짓이다(self):
        # 경로 파라미터는 `str` 로 들어온다. 타입이 어긋난 채 물으면 **조용히 통과**하는 것이
        # 제일 나쁘다 — 거짓으로 떨어져 호출부가 변환을 빠뜨린 것을 드러낸다.
        assert _node().belongs_to_hub(str(HUB_ID)) is False


class TestPlaceOn:
    def test_다른_허브로_옮긴_새_인스턴스를_낸다(self):
        node = _node()
        other_hub = uuid4()
        later = NOW + timedelta(hours=1)

        moved = node.place_on(other_hub, now=later)

        assert moved.hub_id == other_hub
        assert moved.updated_at == later
        assert node.hub_id == HUB_ID  # 원본은 그대로다

    def test_이력과_페어링은_안_건드린다(self):
        node = _node(aircon_id=uuid4(), last_seen_at=NOW)

        moved = node.place_on(uuid4(), now=NOW)

        assert moved.aircon_id == node.aircon_id
        assert moved.last_seen_at == node.last_seen_at
        assert moved.id == node.id


class TestUnplace:
    def test_허브_소속과_페어링을_함께_비운다(self):
        node = _node(aircon_id=uuid4())
        later = NOW + timedelta(hours=1)

        detached = node.unplace(now=later)

        assert detached.hub_id is None
        assert detached.aircon_id is None
        assert detached.updated_at == later
        assert node.hub_id == HUB_ID  # 원본은 그대로다
        assert node.aircon_id is not None

    def test_이미_무소속이어도_그대로_돌려준다(self):
        node = _node(hub_id=None, aircon_id=None)

        detached = node.unplace(now=NOW)

        assert detached.hub_id is None
        assert detached.aircon_id is None

    def test_이력은_안_건드린다(self):
        node = _node(last_seen_at=NOW)

        detached = node.unplace(now=NOW)

        assert detached.last_seen_at == node.last_seen_at
        assert detached.id == node.id


class TestEffectiveStatus:
    def test_임계는_센서_리포트_세_주기다(self):
        # 30초 주기 × 3 = 90초. 허브(900초)보다 훨씬 짧다 — 보고가 잦기 때문이다.
        assert Node.OFFLINE_THRESHOLD_SECONDS == 90

    def test_임계를_넘게_조용하면_끊긴_것으로_본다(self):
        node = _node()
        assert node.effective_status(NOW + timedelta(seconds=89)) is DeviceStatus.ONLINE
        assert node.effective_status(NOW + timedelta(seconds=91)) is DeviceStatus.OFFLINE

    def test_저장된_상태를_바꾸지_않는다(self):
        node = _node()
        node.effective_status(NOW + timedelta(days=1))
        assert node.status is DeviceStatus.ONLINE

    def test_수신_중이_아니면_임계를_안_본다(self):
        node = _node(status=DeviceStatus.PROVISIONING)
        assert node.effective_status(NOW + timedelta(days=1)) is DeviceStatus.PROVISIONING


class TestMarkSeen:
    def test_보고를_받으면_수신_중으로_돌아온다(self):
        later = NOW + timedelta(hours=2)
        node = _node(status=DeviceStatus.OFFLINE)
        node.mark_seen(now=later)
        assert node.status is DeviceStatus.ONLINE
        assert node.last_seen_at == later


class TestType:
    def test_제_타입인지_답한다(self):
        node = _node()
        assert node.is_type(NodeType.SENSOR_NODE) is True
        assert node.is_type(NodeType.IR_NODE) is False

    def test_문자열로_물어도_같다(self):
        # 저장소·DTO 가 아직 raw 문자열을 넘긴다 — 배선 전환 전까지 둘 다 받는다.
        assert _node().is_type("SENSOR_NODE") is True


class TestPairing:
    def test_에어컨에_물리면_페어링된_것이다(self):
        aircon_id, later = uuid4(), NOW + timedelta(minutes=1)
        node = _node()
        node.pair_with(aircon_id, now=later)
        assert node.aircon_id == aircon_id
        assert node.is_paired() is True
        assert node.is_paired_with(aircon_id) is True
        assert node.updated_at == later

    def test_다른_에어컨에_물린_노드는_거부한다(self):
        node = _node(aircon_id=uuid4())
        with pytest.raises(AppException) as exc:
            node.pair_with(uuid4(), now=NOW)
        assert exc.value.error_code is DeviceErrorCode.NODE_ALREADY_PAIRED

    def test_같은_에어컨으로의_재페어링은_멱등이다(self):
        # 같은 결과를 요청한 것이라 에러가 아니다 — 재시도로 500 을 만들지 않는다.
        aircon_id = uuid4()
        node = _node(aircon_id=aircon_id)
        node.pair_with(aircon_id, now=NOW + timedelta(minutes=1))
        assert node.aircon_id == aircon_id

    def test_떼면_에어컨이_떨어진다(self):
        later = NOW + timedelta(minutes=1)
        node = _node(aircon_id=uuid4())
        node.unpair(now=later)
        assert node.aircon_id is None
        assert node.is_paired() is False
        assert node.updated_at == later

    def test_안_물린_노드는_어느_에어컨_것도_아니다(self):
        assert _node().is_paired_with(uuid4()) is False


class TestChangeType:
    """용도 전환 — 같은 보드에 펌웨어만 다르게 구우면 센서 ↔ IR 이 실제로 바뀐다."""

    def test_타입이_바뀌고_시각이_밀린다(self):
        later = NOW + timedelta(minutes=1)
        node = _node()
        node.change_type(NodeType.IR_NODE, now=later)
        assert node.node_type is NodeType.IR_NODE
        assert node.updated_at == later

    def test_전환하면_에어컨에서_떨어진다(self):
        # 슬롯 UNIQUE 는 (aircon_id, node_type) 이다 — 바꾼 타입 자리에 이미 다른 노드가
        # 저장돼 있을 수 있어, 붙은 채로 바꾸면 저장에서 충돌한다.
        later = NOW + timedelta(minutes=1)
        node = _node(aircon_id=uuid4())
        node.change_type(NodeType.IR_NODE, now=later)
        assert node.aircon_id is None
        assert node.is_paired() is False

    def test_문자열로_줘도_어휘로_접는다(self):
        node = _node()
        node.change_type("IR_NODE", now=NOW + timedelta(minutes=1))
        assert node.node_type is NodeType.IR_NODE

    def test_같은_타입으로의_전환은_멱등이다(self):
        # 같은 결과를 요청한 것이라 에러가 아니다 — 재시도로 500 을 만들지 않는다.
        aircon_id = uuid4()
        node = _node(aircon_id=aircon_id)
        node.change_type(NodeType.SENSOR_NODE, now=NOW + timedelta(minutes=1))
        assert node.node_type is NodeType.SENSOR_NODE
        assert node.aircon_id == aircon_id  # 페어링을 건드리지 않는다
        assert node.updated_at == NOW

    def test_같은_타입을_문자열로_줘도_멱등이다(self):
        aircon_id = uuid4()
        node = _node(aircon_id=aircon_id)
        node.change_type("SENSOR_NODE", now=NOW + timedelta(minutes=1))
        assert node.aircon_id == aircon_id

    def test_모르는_어휘는_거부한다(self):
        # 펌웨어가 보낸 원시 문자열이 그대로 SQL 까지 가 CHECK 위반으로 터지는 것을 막는다.
        node = _node(aircon_id=uuid4())
        with pytest.raises(ValueError):
            node.change_type("HUB", now=NOW + timedelta(minutes=1))
        assert node.node_type is NodeType.SENSOR_NODE
        assert node.aircon_id is not None  # 거부됐으면 아무것도 안 바뀐다


class TestReportInterval:
    def test_허용_범위를_소유한다(self):
        assert Node.REPORT_INTERVAL_LIMITS == (5, 3600)

    def test_범위_안이면_그대로_돌려준다(self):
        for seconds in (5, 30, 3600):
            assert Node.ensure_report_interval(seconds) == seconds

    def test_너무_잦으면_거부한다(self):
        # 5초 미만은 노드·네트워크 과부하.
        with pytest.raises(AppException) as exc:
            Node.ensure_report_interval(4)
        assert exc.value.error_code is DeviceErrorCode.INTERVAL_OUT_OF_RANGE

    def test_너무_뜸하면_거부한다(self):
        # 1시간을 넘기면 제어에 쓸 만큼 신선하지 않다.
        with pytest.raises(AppException) as exc:
            Node.ensure_report_interval(3601)
        assert exc.value.error_code is DeviceErrorCode.INTERVAL_OUT_OF_RANGE
