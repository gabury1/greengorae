"""`HubWhitelistService` 단위 테스트 — 목록 계산·한도·발행 메시지·in_sync 판정.

전부 순수 함수다(저장소를 안 쥔다, 설계 §5.3) — 픽스처가 필요 없다.
"""

from datetime import datetime, timezone

import pytest

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device.values.hub_whitelist_report import HubWhitelistReport
from app.core.domain.services.device.hub_whitelist_service import HubWhitelistService, NodeMacView

_NOW = datetime(2026, 9, 21, 12, 0, 0, tzinfo=timezone.utc)


@pytest.fixture()
def service() -> HubWhitelistService:
    return HubWhitelistService()


class TestAddressesOf:
    """목록 규칙: 폐기 제외 · 정렬 · 소문자 · 다른 허브 노드 안 섞임."""

    def test_excludes_retired_members(self, service):
        members = (
            NodeMacView(mac_address="AA:BB:CC:DD:EE:01", is_retired=False),
            NodeMacView(mac_address="AA:BB:CC:DD:EE:02", is_retired=True),
        )

        assert service.addresses_of(members) == ("aa:bb:cc:dd:ee:01",)

    def test_normalizes_to_lowercase(self, service):
        members = (NodeMacView(mac_address="AA:BB:CC:DD:EE:01"),)

        assert service.addresses_of(members) == ("aa:bb:cc:dd:ee:01",)

    def test_sorts_the_result(self, service):
        members = (
            NodeMacView(mac_address="FF:00:00:00:00:02"),
            NodeMacView(mac_address="AA:00:00:00:00:01"),
        )

        assert service.addresses_of(members) == ("aa:00:00:00:00:01", "ff:00:00:00:00:02")

    def test_empty_members_yields_an_empty_tuple(self, service):
        assert service.addresses_of(()) == ()

    def test_only_sees_what_it_is_given(self, service):
        """`addresses_of` 는 hub_id 를 모른다 — 호출자가 한 허브 몫만 건네야 다른 허브가
        안 섞인다. 이 테스트는 함수가 입력을 그대로(아무 전역 상태도 안 섞고) 반영한다는
        것으로 그 계약을 확인한다."""
        only_this_hub = (NodeMacView(mac_address="AA:BB:CC:DD:EE:01"),)

        assert service.addresses_of(only_this_hub) == ("aa:bb:cc:dd:ee:01",)

    def test_duplicate_macs_collapse_to_one(self, service):
        members = (
            NodeMacView(mac_address="AA:BB:CC:DD:EE:01"),
            NodeMacView(mac_address="aa:bb:cc:dd:ee:01"),
        )

        assert service.addresses_of(members) == ("aa:bb:cc:dd:ee:01",)


class TestLimitFor:
    """capacity 규칙(§3 D7) — null·0·5·20 네 경우."""

    def test_no_report_at_all_defaults_to_twelve(self, service):
        assert service.limit_for(None) == 12

    def test_capacity_null_defaults_to_twelve(self, service):
        report = HubWhitelistReport(capacity=None)

        assert service.limit_for(report) == 12

    def test_capacity_five_narrows_the_limit(self, service):
        report = HubWhitelistReport(capacity=5)

        assert service.limit_for(report) == 5

    def test_capacity_zero_means_only_an_empty_list(self, service):
        report = HubWhitelistReport(capacity=0)

        assert service.limit_for(report) == 0

    def test_capacity_twenty_is_capped_at_the_hard_limit(self, service):
        report = HubWhitelistReport(capacity=20)

        assert service.limit_for(report) == 12


class TestBuildPublish:
    def test_revision_and_request_id_are_the_same_unix_second(self, service):
        message = service.build_publish(("aa:bb:cc:dd:ee:01",), limit=12, now=_NOW)

        assert message.revision == message.request_id == int(_NOW.timestamp())

    def test_a_different_now_yields_a_different_revision(self, service):
        later = _NOW.replace(second=_NOW.second + 1)

        first = service.build_publish((), limit=12, now=_NOW)
        second = service.build_publish((), limit=12, now=later)

        assert first.revision != second.revision

    def test_the_same_second_called_twice_yields_the_same_values(self, service):
        """§3 D2 의 명시된 한계 — 이 서비스는 같은 초에는 같은 값을 낸다는 것만 보장한다."""
        first = service.build_publish((), limit=12, now=_NOW)
        second = service.build_publish((), limit=12, now=_NOW)

        assert (first.revision, first.request_id) == (second.revision, second.request_id)

    def test_op_and_address_type_are_the_fixed_constants(self, service):
        message = service.build_publish((), limit=12, now=_NOW)

        assert message.op == "replace"
        assert message.address_type == "public"

    def test_exceeding_the_limit_is_rejected(self, service):
        thirteen = tuple(f"aa:bb:cc:dd:ee:{i:02x}" for i in range(13))

        with pytest.raises(AppException) as exc:
            service.build_publish(thirteen, limit=12, now=_NOW)

        assert exc.value.error_code is DeviceErrorCode.HUB_NODE_LIMIT_EXCEEDED

    def test_exactly_at_the_limit_is_accepted(self, service):
        twelve = tuple(f"aa:bb:cc:dd:ee:{i:02x}" for i in range(12))

        message = service.build_publish(twelve, limit=12, now=_NOW)

        assert message.addresses == twelve

    def test_capacity_zero_limit_rejects_any_non_empty_list(self, service):
        with pytest.raises(AppException) as exc:
            service.build_publish(("aa:bb:cc:dd:ee:01",), limit=0, now=_NOW)

        assert exc.value.error_code is DeviceErrorCode.HUB_NODE_LIMIT_EXCEEDED

    def test_capacity_zero_limit_accepts_an_empty_list(self, service):
        message = service.build_publish((), limit=0, now=_NOW)

        assert message.addresses == ()


class TestIsInSync:
    """네 경우 — 보고 없음 · phase 다름 · 목록 다름 · 일치."""

    def test_no_report_is_never_in_sync(self, service):
        assert service.is_in_sync(("aa:bb:cc:dd:ee:01",), None) is False

    def test_matching_addresses_but_wrong_phase_is_not_in_sync(self, service):
        report = HubWhitelistReport(phase="rejected", applied_addresses=("aa:bb:cc:dd:ee:01",))

        assert service.is_in_sync(("aa:bb:cc:dd:ee:01",), report) is False

    def test_applied_phase_but_different_addresses_is_not_in_sync(self, service):
        report = HubWhitelistReport(phase="applied_saved", applied_addresses=("aa:bb:cc:dd:ee:99",))

        assert service.is_in_sync(("aa:bb:cc:dd:ee:01",), report) is False

    def test_applied_phase_with_matching_addresses_is_in_sync(self, service):
        report = HubWhitelistReport(phase="applied_saved", applied_addresses=("aa:bb:cc:dd:ee:01",))

        assert service.is_in_sync(("aa:bb:cc:dd:ee:01",), report) is True

    def test_both_empty_and_applied_is_in_sync(self, service):
        report = HubWhitelistReport(phase="applied_saved", applied_addresses=())

        assert service.is_in_sync((), report) is True
