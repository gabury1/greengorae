"""MacAddress 값객체 단위 테스트.

`devices.mac_address` 는 자연키 PK 라 **거르지 못한 값이 곧 기본키**가 된다. 그래서 두 가지를
함께 잰다: 펌웨어 · 사람이 섞어 쓰는 표기가 하나로 접히는가, MAC 이 아닌 값은 거부되는가.
"""

import pytest
from pydantic import ValidationError

from app.core.domain.models.device.values.mac_address import MacAddress


class TestNormalization:
    """무엇이 canonical 로 접히나 — 펌웨어 두 표기와 사람이 치는 표기."""

    def test_folds_firmware_topic_form(self):
        """허브 토픽 형식(콜론 없는 소문자 12자리)이 서버 표기로 접힌다."""
        assert MacAddress(value="aabbccddeeff").value == "AA:BB:CC:DD:EE:FF"

    def test_folds_ble_node_form(self):
        """노드 BLE 형식(소문자 + 콜론)."""
        assert MacAddress(value="aa:bb:cc:dd:ee:ff").value == "AA:BB:CC:DD:EE:FF"

    def test_keeps_already_canonical_value(self):
        assert MacAddress(value="AA:BB:CC:DD:EE:01").value == "AA:BB:CC:DD:EE:01"

    def test_folds_mixed_case(self):
        assert MacAddress(value="Aa:Bb:Cc:Dd:Ee:Ff").value == "AA:BB:CC:DD:EE:FF"

    def test_trims_surrounding_space(self):
        assert MacAddress(value="  aa:bb:cc:dd:ee:ff  ").value == "AA:BB:CC:DD:EE:FF"

    def test_accepts_plain_string(self):
        """엔티티 필드로 품힐 때 채널이 준 맨 문자열이 그대로 접힌다."""
        assert MacAddress.model_validate("aabbccddeeff") == MacAddress(value="AA:BB:CC:DD:EE:FF")


class TestRejection:
    """무엇이 거부되나."""

    @pytest.mark.parametrize(
        "raw",
        [
            "hello",  # MAC 이 아닌 아무 문자열
            "",
            "   ",
            "AA:BB:CC:DD:EE",  # 5옥텟
            "AA:BB:CC:DD:EE:FF:00",  # 7옥텟
            "AA:BB:CC:DD:EE:FG",  # 16진 아님
            "aabbccddeef",  # 11자리
            "018ff6f2-7b4a-7000-8d84-54c93f5b8a67",  # UUID — hub_id 로 오기도 하는 모양
        ],
    )
    def test_rejects_non_canonical_input(self, raw):
        with pytest.raises(ValidationError):
            MacAddress(value=raw)


class TestValueSemantics:
    """값으로서의 성질 — 정체성이 없고(표기 무관 동등) 바꿀 수 없다."""

    def test_equal_by_value_regardless_of_notation(self):
        """정체성이 없다 — 표기가 달라도 접힌 값이 같으면 같은 것이다."""
        assert MacAddress(value="aabbccddeeff") == MacAddress(value="AA:BB:CC:DD:EE:FF")

    def test_is_frozen(self):
        mac = MacAddress(value="AA:BB:CC:DD:EE:FF")
        with pytest.raises(ValidationError):
            mac.value = "AA:BB:CC:DD:EE:01"


class TestCompact:
    """`compact` — 콜론 없는 소문자 12자리. 펌웨어가 허브를 부르는 모양이고 캐시 키에도 쓴다."""

    def test_is_lowercase_hex_without_colons(self):
        assert MacAddress(value="AA:BB:CC:DD:EE:FF").compact == "aabbccddeeff"

    @pytest.mark.parametrize("written", ["aa:bb:cc:dd:ee:ff", "AABBCCDDEEFF", "aabbccddeeff"])
    def test_every_notation_gives_one_compact_form(self, written):
        assert MacAddress(value=written).compact == "aabbccddeeff"

    def test_is_not_serialized(self):
        """저장 · 응답에 실리는 값은 `value` 하나뿐이다. `compact` 는 거기서 읽어 낸 모양이다."""
        assert MacAddress(value="AA:BB:CC:DD:EE:FF").model_dump() == {"value": "AA:BB:CC:DD:EE:FF"}
