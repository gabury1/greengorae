"""`HubWhitelistReport.from_raw` 단위 테스트 — 허브 보고 원문을 느슨하게 복원한다.

강한 스키마 검증이 아니다 — 모르는 phase·잘못된 타입이 와도
그 필드만 `None` 으로 접히고 나머지 필드는 그대로 복원된다.
"""

from app.core.domain.models.device.values.hub_whitelist_report import HubWhitelistReport


class TestFromRawWithNoReport:
    def test_none_raw_yields_all_none(self):
        report = HubWhitelistReport.from_raw(None)

        assert report == HubWhitelistReport(
            capacity=None, phase=None, applied_addresses=None, error_stage=None
        )


class TestFromRawRestoresKnownValues:
    def test_a_fully_populated_report_restores_every_field(self):
        report = HubWhitelistReport.from_raw(
            {
                "phase": "applied_saved",
                "capacity": 12,
                "applied_addresses": ["44:b1:76:17:0d:2a", "e8:3d:c1:95:58:86"],
                "error_stage": "none",
            }
        )

        assert report.phase == "applied_saved"
        assert report.capacity == 12
        assert report.applied_addresses == ("44:b1:76:17:0d:2a", "e8:3d:c1:95:58:86")
        assert report.error_stage == "none"

    def test_an_unknown_phase_still_restores_as_is(self):
        """계약표에 없는 phase(`busy_update`)도 문자열이면 그대로 담는다 — strict 아니다."""
        report = HubWhitelistReport.from_raw({"phase": "busy_update"})

        assert report.phase == "busy_update"


class TestFromRawFoldsBadFieldsToNoneWithoutDroppingTheRest:
    """한 필드가 이상하다고 나머지까지 버리지 않는다."""

    def test_missing_capacity_key_is_none(self):
        assert HubWhitelistReport.from_raw({"phase": "applied_saved"}).capacity is None

    def test_capacity_as_a_string_folds_to_none(self):
        report = HubWhitelistReport.from_raw({"capacity": "12", "phase": "applied_saved"})

        assert report.capacity is None
        assert report.phase == "applied_saved"  # 다른 필드는 그대로 산다

    def test_capacity_as_a_bool_folds_to_none(self):
        """`bool` 은 `int` 의 서브클래스다 — `capacity=true` 는 의미 없는 정수라 명시로 뺀다."""
        assert HubWhitelistReport.from_raw({"capacity": True}).capacity is None

    def test_capacity_zero_is_preserved_not_folded(self):
        """`0` 은 유효한 정수값이다 — falsy 라고 `None` 으로 접으면 안 된다."""
        assert HubWhitelistReport.from_raw({"capacity": 0}).capacity == 0

    def test_phase_as_a_number_folds_to_none(self):
        report = HubWhitelistReport.from_raw({"phase": 1, "capacity": 5})

        assert report.phase is None
        assert report.capacity == 5

    def test_applied_addresses_not_a_list_folds_to_none(self):
        assert (
            HubWhitelistReport.from_raw({"applied_addresses": "44:b1:76:17:0d:2a"}).applied_addresses is None
        )

    def test_applied_addresses_with_a_non_string_element_folds_to_none(self):
        assert HubWhitelistReport.from_raw({"applied_addresses": ["ok", 1]}).applied_addresses is None

    def test_applied_addresses_empty_list_is_preserved_as_empty_tuple(self):
        assert HubWhitelistReport.from_raw({"applied_addresses": []}).applied_addresses == ()

    def test_error_stage_as_a_number_folds_to_none(self):
        assert HubWhitelistReport.from_raw({"error_stage": 0}).error_stage is None

    def test_unknown_top_level_keys_are_ignored(self):
        """계약에 없는 키가 섞여도 알려진 필드는 그대로 복원된다."""
        report = HubWhitelistReport.from_raw({"phase": "applied_saved", "priority": 1})

        assert report.phase == "applied_saved"


class TestConfirmedRevision:
    """허브가 확정한 revision. 저장까지 끝났다는 phase(`applied_saved`)일 때만 저장된 revision 을 준다.

    `applied_revision` 은 저장이 실패해도 이미 새 값일 수 있어(펌웨어 mqtt-transport 계약) 쓰지 않는다.
    """

    def test_applied_saved_gives_the_stored_revision(self):
        report = HubWhitelistReport.from_raw({"phase": "applied_saved", "stored_revision": 42})

        assert report.confirmed_revision == 42

    def test_restored_also_gives_the_stored_revision(self):
        report = HubWhitelistReport.from_raw({"phase": "restored", "stored_revision": 42})

        assert report.confirmed_revision == 42

    def test_any_other_phase_gives_none(self):
        for phase in ("accepted", "received", "failed", "rejected", "recovery_required"):
            report = HubWhitelistReport.from_raw({"phase": phase, "stored_revision": 42})
            assert report.confirmed_revision is None, phase

    def test_a_missing_or_malformed_stored_revision_gives_none(self):
        for stored in (None, True, "42", 4.2):
            report = HubWhitelistReport.from_raw({"phase": "applied_saved", "stored_revision": stored})
            assert report.confirmed_revision is None, stored
