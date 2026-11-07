"""domain/models/device — DeviceCommand 엔티티의 전이 테스트.

전이에 딸린 시각 규칙(`SENT`/`ACKED` 면 `sent_at` 필수 등)이 DB CHECK 에만 있었다.
엔티티가 같은 규칙을 지면 "갈 수 있나"를 저장 전에 묻게 된다.
"""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device.enums import CommandUnreachableReason
from app.core.domain.models.device.device_command import DeviceCommand
from app.core.domain.models.device.enums import CommandSource, CommandStatus, CommandType


NOW = datetime(2026, 7, 30, 0, 0, tzinfo=timezone.utc)
LATER = NOW + timedelta(minutes=1)


def _issued(**overrides) -> DeviceCommand:
    defaults = dict(
        aircon_id=uuid4(),
        command_type=CommandType.IR_SEND,
        payload={"temp": 24},
        source=CommandSource.MANUAL,
        member_id=uuid4(),
        now=NOW,
        cmd_id=41,
    )
    defaults.update(overrides)
    return DeviceCommand.issue(**defaults)


class TestIssue:
    def test_번호를_칸과_payload_에_적는다(self):
        # ACK 조회는 칸을 읽는다. payload 의 키는 옛 코드로 되돌렸을 때 ACK 가 찾게 남긴다.
        payload = {"temp": 24}
        cmd = _issued(payload=payload)
        assert cmd.cmd_id == 41
        assert cmd.payload == {"temp": 24, "mqtt_cmd_id": 41}
        # 넘겨받은 dict 를 제자리에서 고치지 않는다. 호출자가 같은 객체를 쥐고 있을 수 있다.
        assert payload == {"temp": 24}

    @pytest.mark.parametrize("bad", [0, 65536, -1])
    def test_번호가_범위_밖이면_거절한다(self, bad):
        with pytest.raises(ValueError):
            _issued(cmd_id=bad)

    def test_대기_상태로_태어난다(self):
        cmd = _issued()
        assert cmd.status is CommandStatus.PENDING
        assert cmd.is_pending() is True
        assert cmd.is_settled() is False

    def test_시각이_아직_안_찍혔다(self):
        cmd = _issued()
        assert cmd.sent_at is None and cmd.acked_at is None

    def test_유효시간을_주면_만료시각이_산정된다(self):
        cmd = _issued(ttl=timedelta(minutes=5))
        assert cmd.expires_at == NOW + timedelta(minutes=5)

    def test_유효시간을_안_주면_만료가_없다(self):
        assert _issued().expires_at is None


class TestMarkSent:
    def test_보내면_시각이_찍힌다(self):
        cmd = _issued()
        cmd.mark_sent(now=LATER)
        assert cmd.status is CommandStatus.SENT
        assert cmd.sent_at == LATER

    def test_보내도_번호는_기록_때_것_그대로다(self):
        # 번호는 기록할 때 정해진다. 다시 보내도 같은 번호로 나간다.
        cmd = _issued()
        cmd.mark_sent(now=LATER)
        assert cmd.cmd_id == 41

    def test_대기가_아니면_거부한다(self):
        cmd = _issued()
        cmd.mark_sent(now=LATER)
        with pytest.raises(AppException) as exc:
            cmd.mark_sent(now=LATER)
        assert exc.value.error_code is DeviceErrorCode.COMMAND_TRANSITION_FORBIDDEN


class TestMarkAcked:
    def test_보낸_뒤에만_확인할_수_있다(self):
        cmd = _issued()
        cmd.mark_sent(now=NOW)
        cmd.mark_acked(now=LATER)
        assert cmd.status is CommandStatus.ACKED
        assert cmd.acked_at == LATER
        assert cmd.is_settled() is True

    def test_대기중에_확인이_와도_받고_전송시각을_채운다(self):
        # 발행 직후 전송 마킹 전에 확인이 먼저 도착할 수 있다. 거부하면 그 명령이 영원히
        # 대기로 남는다 — 확인이 왔다는 것 자체가 나갔다는 증거다(격자 G-1).
        cmd = _issued()
        cmd.mark_acked(now=LATER)
        assert cmd.status is CommandStatus.ACKED
        assert cmd.acked_at == LATER
        # DB CHECK 가 "ACKED 면 sent_at 필수"를 요구한다 — 비어 있으면 이때 채운다.
        assert cmd.sent_at == LATER

    def test_이미_보낸_것은_전송시각을_덮지_않는다(self):
        cmd = _issued()
        cmd.mark_sent(now=NOW)
        cmd.mark_acked(now=LATER)
        assert cmd.sent_at == NOW and cmd.acked_at == LATER

    def test_이미_끝난_것은_거부한다(self):
        cmd = _issued()
        cmd.mark_sent(now=NOW)
        cmd.fail("장치 무응답", now=LATER)
        with pytest.raises(AppException):
            cmd.mark_acked(now=LATER)


class TestFail:
    def test_어느_단계에서든_실패할_수_있다(self):
        pending = _issued()
        pending.fail("발행 실패", now=LATER)
        assert pending.status is CommandStatus.FAILED
        assert pending.error_message == "발행 실패"

        sent = _issued()
        sent.mark_sent(now=NOW)
        sent.fail("장치 거부", now=LATER)
        assert sent.status is CommandStatus.FAILED

    def test_이미_끝난_것은_거부한다(self):
        cmd = _issued()
        cmd.mark_sent(now=NOW)
        cmd.mark_acked(now=LATER)
        with pytest.raises(AppException) as exc:
            cmd.fail("뒤늦은 실패", now=LATER)
        assert exc.value.error_code is DeviceErrorCode.COMMAND_TRANSITION_FORBIDDEN


class TestExpire:
    def test_만료시각이_지나면_만료할_수_있다(self):
        cmd = _issued(ttl=timedelta(minutes=5))
        cmd.mark_sent(now=NOW)
        cmd.expire(now=NOW + timedelta(minutes=6))
        assert cmd.status is CommandStatus.EXPIRED
        assert cmd.is_settled() is True

    def test_아직_안_지났으면_거부한다(self):
        cmd = _issued(ttl=timedelta(minutes=5))
        cmd.mark_sent(now=NOW)
        with pytest.raises(AppException) as exc:
            cmd.expire(now=NOW + timedelta(minutes=1))
        assert exc.value.error_code is DeviceErrorCode.COMMAND_TRANSITION_FORBIDDEN

    def test_만료시각이_없으면_만료하지_않는다(self):
        # 유효 시간을 안 준 명령은 스스로 늙지 않는다 — 실패로 끝내야 한다.
        cmd = _issued()
        cmd.mark_sent(now=NOW)
        with pytest.raises(AppException):
            cmd.expire(now=NOW + timedelta(days=1))

    def test_끝난_것은_만료하지_않는다(self):
        cmd = _issued(ttl=timedelta(minutes=5))
        cmd.mark_sent(now=NOW)
        cmd.mark_acked(now=NOW)
        with pytest.raises(AppException):
            cmd.expire(now=NOW + timedelta(minutes=6))


class TestIsExpired:
    def test_만료시각을_지나면_참(self):
        cmd = _issued(ttl=timedelta(minutes=5))
        assert cmd.is_expired(NOW + timedelta(minutes=6)) is True

    def test_정각은_만료다(self):
        # RefreshToken·StoreInvitation 과 같은 경계(`<=`).
        cmd = _issued(ttl=timedelta(minutes=5))
        assert cmd.is_expired(NOW + timedelta(minutes=5)) is True

    def test_만료시각이_없으면_거짓(self):
        assert _issued().is_expired(NOW + timedelta(days=365)) is False


class TestSafeToRepeat:
    @pytest.mark.parametrize(
        ("command_type", "targets"),
        [
            (CommandType.HUB_RESTART, {"hub_id": uuid4()}),
            (CommandType.NODE_RESET, {"node_id": uuid4()}),
        ],
    )
    def test_재부팅_리셋은_두_번_닿으면_안_된다(self, command_type, targets):
        cmd = DeviceCommand.issue(
            command_type=command_type,
            payload={},
            source=CommandSource.MANUAL,
            member_id=uuid4(),
            now=NOW,
            cmd_id=41,
            hub_id=targets.get("hub_id"),
            node_id=targets.get("node_id"),
        )
        assert cmd.is_safe_to_repeat() is False

    @pytest.mark.parametrize(
        "command_type",
        [t for t in CommandType if t not in (CommandType.HUB_RESTART, CommandType.NODE_RESET)],
    )
    def test_나머지_종류는_두_번_닿아도_결과가_같다(self, command_type):
        target = DeviceCommand.TARGET_BY_TYPE[command_type]
        cmd = DeviceCommand.issue(
            command_type=command_type,
            payload={},
            source=CommandSource.MANUAL,
            member_id=uuid4(),
            now=NOW,
            cmd_id=41,
            aircon_id=uuid4() if target == "aircon_id" else None,
            node_id=uuid4() if target == "node_id" else None,
            hub_id=uuid4() if target == "hub_id" else None,
        )
        assert cmd.is_safe_to_repeat() is True


class TestSettled:
    def test_종착_상태를_구분한다(self):
        assert _issued().is_settled() is False
        for finish in ("ack", "fail", "expire"):
            cmd = _issued(ttl=timedelta(minutes=5))
            cmd.mark_sent(now=NOW)
            if finish == "ack":
                cmd.mark_acked(now=NOW)
            elif finish == "fail":
                cmd.fail("x", now=NOW)
            else:
                cmd.expire(now=NOW + timedelta(minutes=6))
            assert cmd.is_settled() is True


class TestTargetRules:
    """명령 종류마다 필요한 타겟이 다르다 — DB CHECK 셋이 지고 있던 규칙."""

    def test_IR_명령은_에어컨이_필요하다(self):
        with pytest.raises(AppException) as exc:
            DeviceCommand.issue(
                command_type=CommandType.IR_SEND,
                payload={},
                source=CommandSource.SYSTEM,
                now=NOW,
                cmd_id=1,
                node_id=uuid4(),  # 엉뚱한 타겟
            )
        assert exc.value.error_code is DeviceErrorCode.COMMAND_TARGET_MISSING

    def test_노드_명령은_노드가_필요하다(self):
        for t in (
            CommandType.SET_INTERVAL,
            CommandType.NODE_RESET,
            CommandType.TEST,
            CommandType.SET_PROTOCOL,
        ):
            with pytest.raises(AppException) as exc:
                DeviceCommand.issue(
                    command_type=t,
                    payload={},
                    source=CommandSource.SYSTEM,
                    now=NOW,
                    cmd_id=1,
                    aircon_id=uuid4(),
                )
            assert exc.value.error_code is DeviceErrorCode.COMMAND_TARGET_MISSING

    def test_허브_명령은_허브가_필요하다(self):
        for t in (CommandType.HUB_STATUS, CommandType.HUB_RESTART, CommandType.SET_WHITELIST):
            with pytest.raises(AppException) as exc:
                DeviceCommand.issue(
                    command_type=t,
                    payload={},
                    source=CommandSource.SYSTEM,
                    now=NOW,
                    cmd_id=1,
                    node_id=uuid4(),
                )
            assert exc.value.error_code is DeviceErrorCode.COMMAND_TARGET_MISSING

    def test_맞는_타겟이면_통과한다(self):
        DeviceCommand.issue(
            command_type=CommandType.IR_SEND,
            payload={},
            source=CommandSource.SYSTEM,
            now=NOW,
            cmd_id=1,
            aircon_id=uuid4(),
        )
        DeviceCommand.issue(
            command_type=CommandType.TEST,
            payload={},
            source=CommandSource.SYSTEM,
            now=NOW,
            cmd_id=1,
            node_id=uuid4(),
        )
        DeviceCommand.issue(
            command_type=CommandType.HUB_STATUS,
            payload={},
            source=CommandSource.SYSTEM,
            now=NOW,
            cmd_id=1,
            hub_id=uuid4(),
        )


class TestManualNeedsMember:
    def test_수동_명령은_지시한_사람이_있어야_한다(self):
        # 누가 눌렀는지 모르는 수동 명령은 감사할 수 없다.
        with pytest.raises(AppException) as exc:
            DeviceCommand.issue(
                command_type=CommandType.IR_SEND,
                payload={},
                source=CommandSource.MANUAL,
                now=NOW,
                cmd_id=1,
                aircon_id=uuid4(),
            )
        assert exc.value.error_code is DeviceErrorCode.COMMAND_ACTOR_MISSING

    def test_자동_시스템_명령은_사람이_없어도_된다(self):
        for s in (CommandSource.AUTO, CommandSource.SYSTEM):
            DeviceCommand.issue(
                command_type=CommandType.IR_SEND,
                payload={},
                source=s,
                now=NOW,
                cmd_id=1,
                aircon_id=uuid4(),
            )


class TestToCommand:
    """wire 명령(`Command`)으로 옮긴다. 노드 MAC 은 부르는 쪽이 찾아 넘긴다."""

    NODE_MAC = "9E:1F:00:00:0A:02"

    def _wire(self, command_type: CommandType, **targets):
        cmd = _issued(command_type=command_type, aircon_id=None, payload={"x": 1}, **targets)
        return cmd.to_command(node_mac=self.NODE_MAC)

    def test_모든_종류가_저장_이름_그대로_나간다(self):
        # 펌웨어가 받는 이름이 곧 저장 이름이다. 둘이 갈리면 펌웨어는 모르는 명령으로 버린다.
        for command_type, targets in (
            (CommandType.SET_INTERVAL, {"node_id": uuid4()}),
            (CommandType.NODE_RESET, {"node_id": uuid4()}),
            (CommandType.HUB_RESTART, {"hub_id": uuid4()}),
            (CommandType.HUB_STATUS, {"hub_id": uuid4()}),
        ):
            assert self._wire(command_type, **targets).type == command_type.value

    @pytest.mark.parametrize(
        ("command_type", "wire_type"),
        [
            (CommandType.SET_INTERVAL, "SET_INTERVAL"),
            (CommandType.SET_PROTOCOL, "SET_PROTOCOL"),
            (CommandType.TEST, "TEST"),
            (CommandType.NODE_RESET, "NODE_RESET"),
        ],
    )
    def test_노드_명령은_노드_MAC_으로_간다(self, command_type, wire_type):
        wire_command = self._wire(command_type, node_id=uuid4())
        assert (wire_command.type, wire_command.target, wire_command.payload) == (
            wire_type,
            self.NODE_MAC,
            {"x": 1},
        )

    def test_IR_명령은_IR_노드_MAC_으로_간다(self):
        cmd = _issued(node_id=uuid4(), hub_id=uuid4())
        wire_command = cmd.to_command(node_mac=self.NODE_MAC)
        assert (wire_command.type, wire_command.target, wire_command.payload) == (
            "IR_SEND",
            self.NODE_MAC,
            {"temp": 24},
        )

    def test_허브_재시작은_대상이_비어_있다(self):
        # 펌웨어는 대상이 빈 명령만 허브 명령으로 받는다. 허브 MAC 을 실으면 노드 명령으로 보고 버린다.
        wire_command = self._wire(CommandType.HUB_RESTART, hub_id=uuid4())
        assert (wire_command.type, wire_command.target) == ("HUB_RESTART", "")

    def test_허브_상태_요청은_대상이_비어_있다(self):
        wire_command = self._wire(CommandType.HUB_STATUS, hub_id=uuid4())
        assert (wire_command.type, wire_command.target) == ("HUB_STATUS", "")

    def test_행의_번호를_그대로_싣는다(self):
        # 다시 보내도 같은 번호다. payload 의 mqtt_cmd_id 키는 본문이 아니라 싣지 않는다.
        cmd = _issued(node_id=uuid4())
        wire_command = cmd.to_command(node_mac=self.NODE_MAC)
        assert wire_command.cmd_id == 41
        assert "mqtt_cmd_id" not in wire_command.payload

    def test_노드_명령인데_노드_MAC_이_없으면_거절한다(self):
        cmd = _issued(command_type=CommandType.TEST, aircon_id=None, node_id=uuid4(), payload={})
        with pytest.raises(AppException) as exc:
            cmd.to_command(node_mac=None)
        assert exc.value.error_code is DeviceErrorCode.COMMAND_TARGET_MISSING


class TestWhyUnreachable:
    """`DeviceCommand.why_unreachable` — 이 대상에 명령을 보낼 수 있나.

    NOTE 이 판정은 2026-08-04 이전에 **조회의 `WHERE` 절**에 있었다. 그래서 못 보내는 이유
    다섯이 행 부재 하나로 뭉개졌고, 부르는 쪽은 원인이 무엇이든 "에어컨을 찾을 수 없습니다"
    하나만 답했다. 실측(2026-08-03): 본죽&비빔밥 안양성원점 두 대가 IR 노드 미배정으로
    걸리는데 화면에는 그 에어컨이 보인다.

    **엔티티를 못 세우는 자리를 위해 원시값으로 받는다** — `SensorReading.judge_stale` 과
    같은 모양이다.
    """

    def test_a_reachable_target_has_no_reason(self):
        assert (
            DeviceCommand.why_unreachable(
                aircon_found=True, aircon_status="ACTIVE", ir_node_status="ONLINE", hub_status="ONLINE"
            )
            is None
        )

    @pytest.mark.parametrize(
        ("kwargs", "expected", "왜"),
        [
            (
                dict(aircon_found=False, aircon_status=None, ir_node_status=None, hub_status=None),
                CommandUnreachableReason.AIRCON_NOT_FOUND,
                "그런 에어컨이 없거나 남의 매장 것이다",
            ),
            (
                dict(
                    aircon_found=True, aircon_status="INACTIVE", ir_node_status="ONLINE", hub_status="ONLINE"
                ),
                CommandUnreachableReason.AIRCON_INACTIVE,
                "철거된 에어컨",
            ),
            (
                dict(
                    aircon_found=True,
                    aircon_status="MAINTENANCE",
                    ir_node_status="ONLINE",
                    hub_status="ONLINE",
                ),
                CommandUnreachableReason.AIRCON_INACTIVE,
                "점검 중인 에어컨도 가동 대상이 아니다",
            ),
            (
                dict(aircon_found=True, aircon_status="ACTIVE", ir_node_status=None, hub_status=None),
                CommandUnreachableReason.IR_NODE_NOT_PAIRED,
                "에어컨은 있는데 IR 노드가 안 붙었다 — 본죽 두 대가 이 상태",
            ),
            (
                dict(
                    aircon_found=True, aircon_status="ACTIVE", ir_node_status="OFFLINE", hub_status="ONLINE"
                ),
                CommandUnreachableReason.IR_NODE_UNREACHABLE,
                "노드가 응답을 끊었다",
            ),
            (
                dict(
                    aircon_found=True, aircon_status="ACTIVE", ir_node_status="ONLINE", hub_status="OFFLINE"
                ),
                CommandUnreachableReason.HUB_UNREACHABLE,
                "허브가 죽어 명령이 나갈 길이 없다",
            ),
        ],
    )
    def test_each_obstacle_names_itself(self, kwargs, expected, 왜):
        """막힌 이유가 저마다 다른 이름을 갖는다. {왜}"""
        assert DeviceCommand.why_unreachable(**kwargs) is expected

    @pytest.mark.parametrize("status", ["ONLINE", "PROVISIONING"])
    def test_a_provisioning_device_can_still_receive_commands(self, status):
        """갓 붙은 기기에도 보낸다 — 첫 수신 전까지 `PROVISIONING` 에 머무는데 그 사이에도
        IR 은 나간다. 여기서 막으면 설치 직후 제어가 안 된다."""
        assert (
            DeviceCommand.why_unreachable(
                aircon_found=True, aircon_status="ACTIVE", ir_node_status=status, hub_status=status
            )
            is None
        )

    def test_the_more_fundamental_obstacle_wins(self):
        """둘이 동시에 막혀 있으면 **더 근본적인 쪽**을 말한다.

        노드가 안 붙었는데 "허브가 죽었다"고 답하면, 허브를 살려도 여전히 안 된다.
        """
        assert (
            DeviceCommand.why_unreachable(
                aircon_found=True, aircon_status="ACTIVE", ir_node_status=None, hub_status="OFFLINE"
            )
            is CommandUnreachableReason.IR_NODE_NOT_PAIRED
        )


class TestWhitelistIsNotACommandBundle:
    """화이트리스트 행은 명령 묶음으로 옮기지 않는다. 펌웨어가 둘을 한 메시지에 받지 않는다."""

    def test_화이트리스트는_명령_묶음으로_옮기지_않는다(self):
        row = _issued(
            command_type=CommandType.SET_WHITELIST,
            aircon_id=None,
            hub_id=uuid4(),
            payload={"revision": 1_790_000_000, "addresses": ["11:22:33:44:55:01"]},
        )
        with pytest.raises(ValueError):
            row.to_command(node_mac=None)
