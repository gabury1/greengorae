"""DeviceType 어휘 단위 테스트 — `NodeType` 과의 부분집합 관계를 잰다.

두 어휘의 값이 겹치는 것은 우연이 아니라 계약이다: `nodes.node_type` 이 복합 FK 로
`devices.device_type` 을 참조하므로, 한쪽에만 값이 늘면 저장 시점에 터진다. 그 겹침이
지금도 참인지를 여기서 잰다.
"""

import pytest

from app.core.domain.models.device.enums.device_type import DeviceType
from app.core.domain.models.device.enums.node_type import NodeType


class TestVocabulary:
    """어휘 자체 — 무엇이 목록에 있고, 밖의 값은 어떻게 되나."""

    def test_has_three_values(self):
        assert {t.value for t in DeviceType} == {"HUB", "SENSOR_NODE", "IR_NODE"}

    def test_is_a_string_subtype(self):
        """문자열 하위형이라 raw 문자열로 비교·직렬화하는 소비자와 그대로 호환된다."""
        assert DeviceType.HUB == "HUB"

    def test_rejects_value_outside_the_vocabulary(self):
        with pytest.raises(ValueError):
            DeviceType("GATEWAY")


class TestNodeTypeIsASubset:
    """`NodeType` 과의 포함 관계 — 값이 겹치는 것이 계약임을 잰다.

    부분집합이지 같은 집합이 아니라는 것까지 잰다. 두 어휘를 잇는 변환 함수는 두지
    않으므로(`device_type.py` 참조), 그 항등이 성립하는지도 여기가 유일하게 본다.
    """

    def test_every_node_type_value_exists_here(self):
        assert {t.value for t in NodeType} <= {t.value for t in DeviceType}

    @pytest.mark.parametrize("node_type", list(NodeType))
    def test_each_node_value_folds_back(self, node_type):
        """값마다 항등이 성립하는가 — 접는 자리가 이 사실 위에 서 있다.

        용도 전환이 `NodeType(device_type.value)` 로 그 자리에서 접는다. 값이 항등이라
        변환 함수를 두지 않았으므로, 그것을 재는 자리가 여기뿐이다.
        """
        assert NodeType(DeviceType(node_type.value).value) is node_type

    def test_hub_has_no_node_counterpart(self):
        """부분집합이지 같은 집합이 아니다 — `HUB` 는 `nodes` 로 못 넘어간다."""
        with pytest.raises(ValueError):
            NodeType(DeviceType.HUB.value)
