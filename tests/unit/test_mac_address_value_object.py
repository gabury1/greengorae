"""MacAddress 값객체 단위 테스트.

`devices.mac_address` 는 자연키 PK 라 **거르지 못한 값이 곧 기본키**가 된다. 그런데 정규화의
정본인 `canonical_mac` 은 검증기가 아니다 — 형식이 틀리면 예외 없이 원본을 그대로 돌려준다.
그래서 두 가지를 함께 잰다: 정규화는 그 유틸을 그대로 물려받는가, 그 유틸의 가드는 여기서
거부로 바뀌는가.
"""

import pytest
from pydantic import ValidationError

from app.common.mac import canonical_mac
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

    def test_trims_surrounding_space(self):
        assert MacAddress(value="  aa:bb:cc:dd:ee:ff  ").value == "AA:BB:CC:DD:EE:FF"

    def test_accepts_plain_string(self):
        """엔티티 필드로 품힐 때 채널이 준 맨 문자열이 그대로 접힌다."""
        assert MacAddress.model_validate("aabbccddeeff") == MacAddress(value="AA:BB:CC:DD:EE:FF")


class TestRejection:
    """무엇이 거부되나 — `canonical_mac` 이 열어 둔 가드를 이 값이 닫는 자리."""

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

    def test_covers_the_guard_that_canonical_mac_leaves_open(self):
        """이 값객체가 필요한 이유의 실증 — 유틸은 비MAC 을 예외 없이 그대로 돌려준다."""
        assert canonical_mac("hello") == "hello"
        with pytest.raises(ValidationError):
            MacAddress(value="hello")


class TestValueSemantics:
    """값으로서의 성질 — 정체성이 없고(표기 무관 동등) 바꿀 수 없다."""

    def test_equal_by_value_regardless_of_notation(self):
        """정체성이 없다 — 표기가 달라도 접힌 값이 같으면 같은 것이다."""
        assert MacAddress(value="aabbccddeeff") == MacAddress(value="AA:BB:CC:DD:EE:FF")

    def test_is_frozen(self):
        mac = MacAddress(value="AA:BB:CC:DD:EE:FF")
        with pytest.raises(ValidationError):
            mac.value = "AA:BB:CC:DD:EE:01"
