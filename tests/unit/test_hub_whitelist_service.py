"""`HubWhitelistService` 단위 테스트 — 목록 계산·한도·발행 메시지·in_sync 판정.

여기서 재는 메서드는 전부 순수 함수다 — 저장소·발행자를 안 쥔다. 생성자가 그것들을
받긴 하지만(`publish` 전용), 이 테스트들은 그 메서드를 안 부르므로 `None` 으로 채운다.
"""

import pytest

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device.values.hub_whitelist_report import HubWhitelistReport
from app.core.domain.services.device.hub_whitelist_service import HubWhitelistService
from app.core.ports.contracts.hub_whitelist import UINT32_MAX, NodeMacView


@pytest.fixture()
def service() -> HubWhitelistService:
    return HubWhitelistService(None, None, command_number_service=None, command_dispatch_service=None)


class TestAddressesOf:
    """목록 규칙: 폐기 제외 · 정렬 · 소문자.

    "다른 허브 노드 안 섞임"은 여기서 안 잰다 — `addresses_of` 는 `hub_id` 를 아예
    모르는 순수 함수라 "허브가 섞이지 않는다"는 이 함수의 계약이 아니라 **호출자가
    한 허브 몫만 건넨다**는 상위 계약이다. 그 상위 계약을 실제로 재는 자리는
    `NodeRepository.list_member_macs` 의 실 DB 통합 테스트
    (`tests/integration/test_postgres_device_repositories_db.py` — 두 허브 밑에 노드를
    각각 심고 한쪽만 돌아오는지)다. 여기 남기는 것은 "이 함수는 준 것만 본다"는
    더 좁고 정확한 사실뿐이다.
    """

    def test_excludes_retired_members(self, service):
        members = (
            NodeMacView(mac_address="AA:BB:CC:DD:EE:01", retired=False),
            NodeMacView(mac_address="AA:BB:CC:DD:EE:02", retired=True),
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

    def test_result_depends_only_on_the_given_members_not_on_any_hidden_state(self, service):
        """순수 함수라는 것만 잰다 — 입력 밖의 전역 상태를 안 본다."""
        only_this_hub = (NodeMacView(mac_address="AA:BB:CC:DD:EE:01"),)

        assert service.addresses_of(only_this_hub) == ("aa:bb:cc:dd:ee:01",)

    def test_duplicate_macs_collapse_to_one(self, service):
        members = (
            NodeMacView(mac_address="AA:BB:CC:DD:EE:01"),
            NodeMacView(mac_address="aa:bb:cc:dd:ee:01"),
        )

        assert service.addresses_of(members) == ("aa:bb:cc:dd:ee:01",)


class TestLimitFor:
    """capacity 규칙 — null·0·5·20 네 경우."""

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
    """`revision` 은 이제 호출자가 발급해 준 값이다 — 이 서비스는 그 값을 검증·조립만 한다."""

    def test_revision_and_request_id_are_always_equal(self, service):
        message = service.build_command(("aa:bb:cc:dd:ee:01",), limit=12, revision=1758434561)

        assert message.revision == message.request_id == 1758434561

    def test_op_and_address_type_are_the_fixed_constants(self, service):
        message = service.build_command((), limit=12, revision=1)

        assert message.op == "replace"
        assert message.address_type == "public"

    def test_exceeding_the_limit_is_rejected(self, service):
        thirteen = tuple(f"aa:bb:cc:dd:ee:{i:02x}" for i in range(13))

        with pytest.raises(AppException) as exc:
            service.build_command(thirteen, limit=12, revision=1)

        assert exc.value.error_code is DeviceErrorCode.HUB_NODE_LIMIT_EXCEEDED

    def test_exactly_at_the_limit_is_accepted(self, service):
        twelve = tuple(f"aa:bb:cc:dd:ee:{i:02x}" for i in range(12))

        message = service.build_command(twelve, limit=12, revision=1)

        assert message.addresses == twelve

    def test_capacity_zero_limit_rejects_any_non_empty_list(self, service):
        with pytest.raises(AppException) as exc:
            service.build_command(("aa:bb:cc:dd:ee:01",), limit=0, revision=1)

        assert exc.value.error_code is DeviceErrorCode.HUB_NODE_LIMIT_EXCEEDED

    def test_capacity_zero_limit_accepts_an_empty_list(self, service):
        message = service.build_command((), limit=0, revision=1)

        assert message.addresses == ()

    def test_a_revision_of_zero_is_rejected(self, service):
        """`revision` 이 계약 하한(1) 미만이면 프로그램 결함 — `HubRepository` 가 정상
        채번에서는 절대 0을 안 주지만, 이 함수는 그 전제를 스스로도 지킨다."""
        with pytest.raises(ValueError):
            service.build_command((), limit=12, revision=0)

    def test_a_revision_above_uint32_max_is_rejected(self, service):
        with pytest.raises(ValueError):
            service.build_command((), limit=12, revision=UINT32_MAX + 1)

    def test_a_revision_at_uint32_max_is_accepted(self, service):
        message = service.build_command((), limit=12, revision=UINT32_MAX)

        assert message.revision == UINT32_MAX

    def test_the_limit_check_runs_before_the_revision_check(self, service):
        """한도 초과가 먼저 걸린다 — 잘못된 revision 이 같이 와도 409 가 난다.

        `publish` 가 한도 검사를 먼저 하고 통과해야 채번을 부르는 순서와 같은 규율을
        이 순수 함수도 지킨다 — 둘 다 "번호를 쓰기 전에 자격부터 본다".
        """
        thirteen = tuple(f"aa:bb:cc:dd:ee:{i:02x}" for i in range(13))

        with pytest.raises(AppException) as exc:
            service.build_command(thirteen, limit=12, revision=0)

        assert exc.value.error_code is DeviceErrorCode.HUB_NODE_LIMIT_EXCEEDED


class TestIsInSync:
    """네 경우 — 보고 없음 · phase 다름 · 목록 다름 · 일치."""

    def test_no_report_is_never_in_sync(self, service):
        assert service.is_in_sync(("aa:bb:cc:dd:ee:01",), None) is False

    def test_matching_addresses_but_wrong_phase_is_not_in_sync(self, service):
        report = HubWhitelistReport(phase="rejected", applied_addresses=("aa:bb:cc:dd:ee:01",))

        assert service.is_in_sync(("aa:bb:cc:dd:ee:01",), report) is False

    def test_restored_phase_with_matching_addresses_is_in_sync(self, service):
        """`restored` — 부팅 시 이전에 저장해 둔 목록을 그대로 복원했다는 보고.

        새로 적용한 것이 아니라 재부팅으로 저장돼 있던 상태를 다시 읽은 것뿐이라,
        `applied_saved` 와 같은 확정 상태로 본다.
        """
        report = HubWhitelistReport(phase="restored", applied_addresses=("aa:bb:cc:dd:ee:01",))

        assert service.is_in_sync(("aa:bb:cc:dd:ee:01",), report) is True

    def test_restored_phase_with_different_addresses_is_not_in_sync(self, service):
        report = HubWhitelistReport(phase="restored", applied_addresses=("aa:bb:cc:dd:ee:99",))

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

    def test_a_hub_reporting_uppercase_addresses_still_matches(self, service):
        """허브 원문의 대소문자 표기가 `desired`(소문자)와 달라도 맞는다."""
        report = HubWhitelistReport(phase="applied_saved", applied_addresses=("AA:BB:CC:DD:EE:01",))

        assert service.is_in_sync(("aa:bb:cc:dd:ee:01",), report) is True

    def test_a_hub_reporting_a_different_order_still_matches(self, service):
        """`desired` 는 정렬돼 오지만, 허브 원문은 정렬 순서를 안 지킬 수 있다."""
        report = HubWhitelistReport(
            phase="applied_saved", applied_addresses=("aa:bb:cc:dd:ee:02", "aa:bb:cc:dd:ee:01")
        )

        assert service.is_in_sync(("aa:bb:cc:dd:ee:01", "aa:bb:cc:dd:ee:02"), report) is True

    def test_a_report_with_no_applied_addresses_field_is_not_in_sync(self, service):
        """`from_raw` 가 `applied_addresses` 를 못 읽었으면(`None`) 맞다고 말할 근거가 없다."""
        report = HubWhitelistReport(phase="applied_saved", applied_addresses=None)

        assert service.is_in_sync((), report) is False

    def test_a_hub_reporting_without_colons_still_matches(self, service):
        """콜론 없이 보고해도(`addresses_of` 와 같은 `MacAddress` 정규화) 맞다고 본다."""
        report = HubWhitelistReport(phase="applied_saved", applied_addresses=("aabbccddee01",))

        assert service.is_in_sync(("aa:bb:cc:dd:ee:01",), report) is True

    def test_a_report_with_a_malformed_address_falls_back_to_lowercase_and_does_not_match(self, service):
        """`MacAddress` 조차 못 접는 값은 소문자로만 접혀 비교되고, 예외 없이 '안 맞다'로 갈린다."""
        report = HubWhitelistReport(phase="applied_saved", applied_addresses=("NOT-A-MAC",))

        assert service.is_in_sync(("aa:bb:cc:dd:ee:01",), report) is False
