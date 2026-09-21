"""허브 화이트리스트 1단계 포트 계약 — 선언만(Postgres 구현은 다음 판) 재는 래칫.

이 판은 `NodeRepository`/`HubRepository` 에 슬롯을 추가만 한다(포트 계약) — 실 SQL 은
다음 판(영속 어댑터 슬라이스)의 일이다. 그래서 여기서 재는 것은 셋뿐이다.

- 새 슬롯이 기존 계약 테스트(`test_node_repository_contract.py`::`test_fake_satisfies_the_port`
  등)를 깨지 않는다 — `@runtime_checkable Protocol` 의 isinstance 는 이름만 보므로,
  Fake 가 그 이름을 하나라도 안 가지면 조용히 깨진다.
- `WhitelistReplaceMessage` 가 계약(mqtt-transport.md)의 불변식(정수 범위 1..UINT32_MAX ·
  canonical 소문자 · 정렬 · 중복 없음 · 최대 12개)을 **스스로** 지킨다 — 이 타입을 들고
  있다는 사실 자체가 그 계약을 만족한다는 증명이어야 한다(검수 지적 #3, 2026-09-21).
- `HubWhitelistPublisher` 가 `CommandPublisher` 와 별개의 계약이다(같은 발행자가 둘 다
  구조적으로 만족할 수 있다 — 상속 없이).
"""

from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.core.ports.contracts.hub_whitelist import (
    UINT32_MAX,
    NodeAttachFacts,
    NodeMacView,
    NodeUnplacement,
    WhitelistReplaceMessage,
)
from app.core.ports.external.message_broker import CommandPublisher, HubWhitelistPublisher
from app.core.ports.repositories.hub_repository import HubRepository
from app.core.ports.repositories.node_repository import NodeRepository
from tests.conftest import FakeDeviceRepository, FakeHubRepository, FakeNodeRepository


class TestFakesStillSatisfyTheExpandedPorts:
    def test_fake_node_repository_satisfies_node_repository(self):
        assert isinstance(FakeNodeRepository(FakeDeviceRepository()), NodeRepository)

    def test_fake_hub_repository_satisfies_hub_repository(self):
        assert isinstance(FakeHubRepository(FakeDeviceRepository()), HubRepository)

    def test_fake_node_repository_has_the_three_new_slots(self):
        fake = FakeNodeRepository(FakeDeviceRepository())
        for slot in ("list_member_macs", "attach", "delete_if_unreported"):
            assert hasattr(fake, slot), f"`{slot}` 이 없다 — isinstance 는 통과해도 호출은 못 한다"

    def test_fake_hub_repository_has_record_whitelist_report(self):
        assert hasattr(FakeHubRepository(FakeDeviceRepository()), "record_whitelist_report")

    def test_fake_hub_repository_has_get_whitelist_report(self):
        """`get_whitelist_report` — `record_whitelist_report` 의 R 짝(3단계 G1 선행)."""
        fake = FakeHubRepository(FakeDeviceRepository())
        assert hasattr(fake, "get_whitelist_report")
        assert fake.get_whitelist_report(hub_id=uuid4()) == (None, None)


class TestWhitelistReplaceMessageKeepsTheWireInvariants:
    """계약(mqtt-transport.md): "exact integers from 1 through UINT32_MAX", 소문자 정렬 최대 12개."""

    def test_op_and_address_type_default_to_the_fixed_constants(self):
        message = WhitelistReplaceMessage(request_id=1, revision=1, addresses=())

        assert message.op == "replace"
        assert message.address_type == "public"

    @pytest.mark.parametrize("value", [1, UINT32_MAX])
    def test_the_boundaries_are_accepted(self, value):
        message = WhitelistReplaceMessage(request_id=value, revision=value, addresses=())

        assert message.request_id == value
        assert message.revision == value

    @pytest.mark.parametrize("value", [0, -1, UINT32_MAX + 1])
    def test_outside_the_boundaries_is_rejected(self, value):
        with pytest.raises(ValidationError):
            WhitelistReplaceMessage(request_id=value, revision=1, addresses=())

        with pytest.raises(ValidationError):
            WhitelistReplaceMessage(request_id=1, revision=value, addresses=())

    @pytest.mark.parametrize("bad_value", [True, False, "1", None])
    def test_non_strict_int_types_are_rejected(self, bad_value):
        """검수 지적 #6(2단계) — `bool`·`str`·`None` 이 조용히 정수로 접히면 안 된다.

        `bool` 은 `int` 서브클래스라 `ge=1,le=UINT32_MAX` 만으로는 안 걸린다 — `strict=True`
        가 있어야 `True`(=1)·`False`(=0, 어차피 범위 밖) 둘 다 타입 자체로 거절된다.
        """
        with pytest.raises(ValidationError):
            WhitelistReplaceMessage(request_id=bad_value, revision=1, addresses=())

        with pytest.raises(ValidationError):
            WhitelistReplaceMessage(request_id=1, revision=bad_value, addresses=())

    def test_the_message_is_frozen(self):
        message = WhitelistReplaceMessage(request_id=1, revision=1, addresses=())

        with pytest.raises(ValidationError):
            message.revision = 2

    def test_a_valid_sorted_lowercase_list_is_accepted(self):
        message = WhitelistReplaceMessage(
            request_id=1, revision=1, addresses=("aa:bb:cc:dd:ee:01", "ff:ee:dd:cc:bb:aa")
        )

        assert message.addresses == ("aa:bb:cc:dd:ee:01", "ff:ee:dd:cc:bb:aa")

    @pytest.mark.parametrize(
        "addresses",
        [
            pytest.param(("ZZ", "aa"), id="malformed_not_a_mac"),
            pytest.param(("AA:BB:CC:DD:EE:01",), id="uppercase_not_canonical"),
            pytest.param(("aabbccddee01",), id="missing_colons"),
        ],
    )
    def test_a_malformed_address_is_rejected(self, addresses):
        with pytest.raises(ValidationError):
            WhitelistReplaceMessage(request_id=1, revision=1, addresses=addresses)

    def test_an_unsorted_list_is_rejected(self):
        """생성자를 직접 불러도 정렬 규칙을 우회할 수 없다 — `addresses_of` 밖의 호출부라도."""
        with pytest.raises(ValidationError):
            WhitelistReplaceMessage(
                request_id=1, revision=1, addresses=("ff:ee:dd:cc:bb:aa", "aa:bb:cc:dd:ee:01")
            )

    def test_a_duplicate_address_is_rejected(self):
        with pytest.raises(ValidationError):
            WhitelistReplaceMessage(
                request_id=1, revision=1, addresses=("aa:bb:cc:dd:ee:01", "aa:bb:cc:dd:ee:01")
            )

    def test_thirteen_addresses_is_rejected(self):
        thirteen = tuple(f"aa:bb:cc:dd:ee:{i:02x}" for i in range(13))

        with pytest.raises(ValidationError):
            WhitelistReplaceMessage(request_id=1, revision=1, addresses=thirteen)

    def test_exactly_twelve_addresses_is_accepted(self):
        twelve = tuple(f"aa:bb:cc:dd:ee:{i:02x}" for i in range(12))

        message = WhitelistReplaceMessage(request_id=1, revision=1, addresses=twelve)

        assert len(message.addresses) == 12


class TestNodeMacViewIsAPlainProjection:
    """View 부품 — 검증 없이 있는 그대로 나른다(포트 부품 §2 "검증기를 두지 않는다")."""

    def test_defaults_to_not_retired(self):
        assert NodeMacView(mac_address="AA:BB:CC:DD:EE:01").retired is False

    def test_retired_flag_round_trips(self):
        assert NodeMacView(mac_address="AA:BB:CC:DD:EE:01", retired=True).retired is True


class TestNodeAttachFactsAndNodeUnplacementAreDataOnly:
    def test_node_attach_facts_defaults_to_no_existing_row_and_no_members(self):
        facts = NodeAttachFacts()

        assert facts.existing is None
        assert facts.members == ()

    def test_node_unplacement_defaults_to_no_unpaired_aircon(self):
        unplacement = NodeUnplacement(node_id=uuid4())

        assert unplacement.unpaired_aircon_id is None


class TestHubWhitelistPublisherIsASeparateContractFromCommandPublisher:
    """기존 `CommandPublisher` ABC 를 안 건드린다 — 화이트리스트 발행은 별도 Protocol."""

    def test_a_class_can_satisfy_both_structurally_without_inheriting_either(self):
        class _Broker:
            async def connect(self) -> None: ...
            async def disconnect(self) -> None: ...
            async def publish_commands(self, envelope) -> None: ...
            async def publish_hub_whitelist(self, *, hub_mac, message) -> None: ...

        broker = _Broker()

        assert isinstance(broker, HubWhitelistPublisher)
        # CommandPublisher는 ABC라(구조적 Protocol이 아니다) 상속 없이는 isinstance가
        # 성립하지 않는다 — 이 계약이 그 계약과 무관하게 선다는 것을 반증하는 대조다.
        assert not isinstance(broker, CommandPublisher)

    def test_missing_the_whitelist_method_fails_the_new_contract(self):
        class _CommandOnlyBroker:
            async def connect(self) -> None: ...
            async def disconnect(self) -> None: ...
            async def publish_commands(self, envelope) -> None: ...

        assert not isinstance(_CommandOnlyBroker(), HubWhitelistPublisher)
