"""Device 엔티티 단위 테스트 — 자연키 · 폐기 전이 · 엔티티 밖 판정.

이 엔티티는 세 가지가 옆 엔티티들과 다르고, 그 셋이 여기서 재는 것이다.

- **PK 를 채번하지 않는다.** MAC 이라는 자연키라 `provision` 이 없다. 누가 관례를 보고
  팩토리를 다시 붙이면 식별자를 지어내는 경로가 생긴다.
- **폐기는 멱등이다.** 재시도가 500 이 되지 않게, 그리고 처음 찍힌 시각을 안 덮게.
- **판정이 엔티티 밖에서도 성립한다.** `announce` 게이트는 대장 한 줄을 다 세우지 않고
  컬럼 둘만 읽을 수 있는 자리라, 같은 답이 나와야 한다.
"""

from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device import Device, DeviceType, MacAddress
from app.core.domain.models.device.device import is_retired_state


NOW = datetime(2026, 8, 13, 12, 0, tzinfo=timezone.utc)
MAC = "AA:BB:CC:DD:EE:01"


def _device(**overrides) -> Device:
    fields = {
        "mac_address": MAC,
        "device_type": DeviceType.SENSOR_NODE,
        "created_at": NOW,
        "updated_at": NOW,
    }
    return Device(**{**fields, **overrides})


class TestNaturalKey:
    """PK 를 하드웨어가 들고 온다 — 채번하지 않고, 표기가 흔들리면 안 된다."""

    def test_has_no_provisioning_factory(self):
        """옆 엔티티(`Hub`·`Node`·`Store`)는 전부 `uuid7()` 로 채번하는 팩토리를 갖는다.

        이 타입만 없는 것이 결정이다 — PK 를 하드웨어가 이미 정해 들고 나온다.
        """
        assert not hasattr(Device, "provision")

    def test_normalizes_mac_notation(self):
        """자연키라 표기가 흔들리면 같은 물건이 두 줄로 갈린다. 거부·정규화는 품은 값의 몫."""
        assert _device(mac_address="aabbccddee01").mac_address == MacAddress(value=MAC)

    def test_rejects_non_mac_identifier(self):
        with pytest.raises(ValidationError):
            _device(mac_address="hello")

    def test_rejects_type_outside_the_vocabulary(self):
        with pytest.raises(ValidationError):
            _device(device_type="GATEWAY")


class TestDefaults:
    """등록 직후의 모양 — 창고 물건은 아직 아무것도 모른 채 대장에 오른다."""

    def test_starts_held_not_retired(self):
        device = _device()

        assert device.retired_at is None
        assert device.is_retired() is False
        assert device.can_retire() is True

    def test_memo_fields_start_empty(self):
        """창고 물건은 시리얼·모델·펌웨어를 아직 모르는 채로 등록된다."""
        device = _device()

        assert (device.serial_no, device.model, device.firmware_version, device.note) == (
            None,
            None,
            None,
            None,
        )

    def test_length_caps_are_constants_not_field_constraints(self):
        """필드 제약으로 걸면 저장소 복원 경로에도 걸려, 상한 밖 옛 행 하나가 조회를 터뜨린다."""
        long_note = "가" * (Device.MAX_LENGTHS["note"] + 1)

        assert _device(note=long_note).note == long_note


class TestRetire:
    """폐기 전이 — 시각을 찍고, 두 번 눌러도 처음 시각을 안 덮는다."""

    def test_stamps_the_moment_of_retirement(self):
        device = _device()

        device.retire(now=NOW)

        assert device.retired_at == NOW
        assert device.updated_at == NOW
        assert device.is_retired() is True
        assert device.can_retire() is False

    def test_retiring_twice_is_idempotent(self):
        """거부하면 재시도가 500 이 된다 — 사람이 화면에서 두 번 누르는 동작이다."""
        device = _device()
        device.retire(now=NOW)

        device.retire(now=NOW + timedelta(days=1))

        assert device.is_retired() is True

    def test_second_retire_does_not_overwrite_the_first_moment(self):
        """멱등의 뜻은 "같은 결과"이지 "다시 실행"이 아니다. 덮으면 언제 폐기했는지가 밀린다."""
        device = _device()
        device.retire(now=NOW)

        device.retire(now=NOW + timedelta(days=1))

        assert device.retired_at == NOW
        assert device.updated_at == NOW


class TestRetiredStatePredicate:
    """엔티티를 안 세우고 컬럼만 읽는 자리가 같은 답을 내는가.

    `announce` 게이트가 그 자리다 — 대장 한 줄을 다 복원하지 않고 `retired_at` 만 본다.
    답이 갈리면 게이트가 폐기된 기기를 통과시킨다.
    """

    def test_matches_the_entity_answer(self):
        """엔티티를 세운 자리와 컬럼만 읽은 자리가 같은 답을 낸다.

        갈리면 `announce` 게이트가 폐기한 기기를 통과시킨다.
        """
        assert is_retired_state(_device().retired_at) is False

        retired = _device()
        retired.retire(now=NOW)
        assert is_retired_state(retired.retired_at) is retired.is_retired()

    @pytest.mark.parametrize(
        ("retired_at", "expected"),
        [(None, False), (NOW, True)],
    )
    def test_answers_from_the_raw_column_alone(self, retired_at, expected):
        assert is_retired_state(retired_at) is expected


class TestCanChangeType:
    """`change_type` 의 짝 질문 — 응용층이 거절 **순서**를 가르려고 쓴다."""

    @pytest.mark.parametrize(
        ("frm", "to", "expected"),
        [
            (DeviceType.SENSOR_NODE, DeviceType.IR_NODE, True),
            (DeviceType.IR_NODE, DeviceType.SENSOR_NODE, True),
            (DeviceType.SENSOR_NODE, DeviceType.SENSOR_NODE, True),  # 멱등도 허용 판정이다
            (DeviceType.HUB, DeviceType.IR_NODE, False),  # 허브가 출발지
            (DeviceType.SENSOR_NODE, DeviceType.HUB, False),  # 허브가 도착지
        ],
    )
    def test_only_sensor_and_ir_convert(self, frm, to, expected):
        assert _device(device_type=frm).can_change_type(to) is expected

    def test_transition_agrees_with_the_question(self):
        """질문과 전이가 같은 답을 낸다.

        갈리면 응용층이 "된다" 를 보고 부른 전이가 400 으로 터지고, 거절 순서를 가르려던
        목적이 그 순간 통째로 무너진다.
        """
        device = _device(device_type=DeviceType.SENSOR_NODE)
        assert device.can_change_type(DeviceType.HUB) is False
        with pytest.raises(AppException) as raised:
            device.change_type(DeviceType.HUB, now=NOW)
        assert raised.value.error_code is DeviceErrorCode.DEVICE_TYPE_CHANGE_FORBIDDEN
