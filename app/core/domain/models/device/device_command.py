"""domain · Entity — 장치 명령."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, ClassVar, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from uuid6 import uuid7

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device.enums.aircon_status import AirconStatus
from app.core.domain.models.device.enums.command_source import CommandSource
from app.core.domain.models.device.enums.command_unreachable_reason import CommandUnreachableReason
from app.core.domain.models.device.enums.command_status import CommandStatus
from app.core.domain.models.device.enums.command_type import CommandType
from app.core.domain.models.device.enums.device_status import DeviceStatus
from app.core.ports.contracts.command import Command


class DeviceCommand(BaseModel):
    # 둘 다 pydantic 기본이 off다. 끄면 기본값과 대입이 검증을 건너뛴다.
    model_config = ConfigDict(validate_default=True, validate_assignment=True)

    # 종착 상태 — 여기 도달하면 어떤 전이도 받지 않는다.
    SETTLED_STATUSES: ClassVar[tuple[CommandStatus, ...]] = (
        CommandStatus.ACKED,
        CommandStatus.FAILED,
        CommandStatus.EXPIRED,
    )

    # 명령 종류가 요구하는 타겟 — 저장 제약 셋과 같은 규칙을 저장 전에 건다.
    # 종류마다 나가는 곳이 다르므로, 엉뚱한 타겟만 채운 명령은 애초에 세워지지 않는다.
    TARGET_BY_TYPE: ClassVar[dict[CommandType, str]] = {
        CommandType.IR_SEND: "aircon_id",
        CommandType.IR_TIMING: "aircon_id",
        CommandType.SET_INTERVAL: "node_id",
        CommandType.RESET_NODE: "node_id",
        CommandType.TEST: "node_id",
        CommandType.SET_PROTOCOL: "node_id",
        CommandType.HUB_STATUS: "hub_id",
        CommandType.RESET_HUB: "hub_id",
    }

    # 저장 이름과 wire 이름(펌웨어가 받는 이름)이 다른 종류. 나머지는 같은 이름으로 나간다.
    WIRE_NAMES: ClassVar[dict[CommandType, str]] = {
        CommandType.RESET_NODE: "RESET",
        CommandType.RESET_HUB: "HUB_RESET",
    }

    id: UUID
    decision_id: Optional[UUID] = None
    aircon_id: Optional[UUID] = None
    node_id: Optional[UUID] = None
    hub_id: Optional[UUID] = None
    member_id: Optional[UUID] = None
    command_type: CommandType
    # HACK **jsonb 를 그대로 받은 dict 다. 제 모양은 `command_type` 별 Vo 와 그 판별 유니온이다**
    #   (Entity.md §2). 지금 shape 이 여섯이다 — SET_PROTOCOL{protocol,decode_type} ·
    #   SET_INTERVAL{interval_sec} · TEST{led} · HUB_STATUS{} · IR_SEND · IR_TIMING.
    #   **지금 두는 이유**: 도메인이 이 안을 한 번도 안 깐다(까는 곳은 어댑터 SQL 한 줄뿐 —
    #   `payload["mqtt_cmd_id"]`). 세우려면 펌웨어와의 계약인 `ports/contracts/command.py`
    #   까지 함께 가야 해서, 명령 계약을 타입으로 세우는 별개 판에서 한다.
    payload: dict[str, Any]
    source: CommandSource
    status: CommandStatus = CommandStatus.PENDING
    # 발행·수신확인·만료 시각은 라이프사이클 진행에 따라 채워지므로 초기엔 비어 있음.
    sent_at: Optional[datetime] = None
    acked_at: Optional[datetime] = None
    expires_at: Optional[datetime] = None
    error_message: Optional[str] = None
    # 허브로 나간 MQTT 명령 번호(1~65535 순환) · 자동 틱 시각 · 기록하는 순간의 매장.
    #   칸만 먼저 넓혔다 — 채우는 코드는 제어 워커 문서 ②-1 · ③ 이 붙인다.
    cmd_id: Optional[int] = None
    tick_at: Optional[datetime] = None
    store_id: Optional[UUID] = None
    created_at: datetime

    @classmethod
    def issue(
        cls,
        *,
        command_type: CommandType,
        payload: dict[str, Any],
        source: CommandSource,
        now: datetime,
        ttl: timedelta | None = None,
        decision_id: UUID | None = None,
        aircon_id: UUID | None = None,
        node_id: UUID | None = None,
        hub_id: UUID | None = None,
        member_id: UUID | None = None,
    ) -> DeviceCommand:
        """명령을 발행한다. **대기 상태로 태어난다.**

        아직 나가지 않았으므로 `sent_at` 이 비어 있다 — 저장 제약이 `PENDING` 에는 그 시각을
        요구하지 않는 것과 같다.

        Args:
            command_type: 명령 종류(장치 프로토콜의 어휘).
            payload: 명령 본문.
            source: 출처(AUTO·MANUAL·SYSTEM).
            now: 발행 시각.
            ttl: 유효 기간. 주지 않으면 이 명령은 스스로 만료되지 않는다.
            decision_id: 제어 판단에서 유래했으면 그 판단.
            aircon_id: 대상 에어컨.
            node_id: 대상 노드.
            hub_id: 경유 허브.
            member_id: 수동 명령이면 지시한 회원.
        Returns:
            대기 상태의 새 명령.
        Raises:
            AppException: 명령 종류에 맞는 타겟이 없으면
                DeviceErrorCode.COMMAND_TARGET_MISSING. 수동 명령인데 지시한 회원이 없으면
                COMMAND_ACTOR_MISSING. 둘 다 저장 제약과 같은 규칙을 저장 전에 거는 것이다.
        """
        targets = {"aircon_id": aircon_id, "node_id": node_id, "hub_id": hub_id}
        if targets[cls.TARGET_BY_TYPE[command_type]] is None:
            raise AppException(DeviceErrorCode.COMMAND_TARGET_MISSING)
        if source is CommandSource.MANUAL and member_id is None:
            raise AppException(DeviceErrorCode.COMMAND_ACTOR_MISSING)

        return cls(
            id=uuid7(),
            command_type=command_type,
            payload=payload,
            source=source,
            status=CommandStatus.PENDING,
            expires_at=(now + ttl) if ttl is not None else None,
            decision_id=decision_id,
            aircon_id=aircon_id,
            node_id=node_id,
            hub_id=hub_id,
            member_id=member_id,
            created_at=now,
        )

    def is_pending(self) -> bool:
        """아직 나가지 않았는가.

        Returns:
            발행만 되고 전송 전이면 True.
        """
        return self.status is CommandStatus.PENDING

    def is_settled(self) -> bool:
        """생애가 끝났는가.

        Returns:
            확인·실패·만료 중 하나면 True. 참이면 어떤 전이도 받지 않는다.
        """
        return self.status in self.SETTLED_STATUSES

    def is_expired(self, now: datetime) -> bool:
        """유효 시간이 지났는가.

        만료 시각 정각은 만료로 친다 — `RefreshToken`·`StoreInvitation` 과 같은 경계다.
        유효 시간을 안 준 명령은 늙지 않으므로 언제 물어도 거짓이다.

        Args:
            now: 판정 기준 시각.
        Returns:
            유효 시간이 있고 그것을 지났으면 True.
        """
        return self.expires_at is not None and self.expires_at <= now

    @staticmethod
    def why_unreachable(
        *,
        aircon_found: bool,
        aircon_status: Optional[str],
        ir_node_status: Optional[str],
        hub_status: Optional[str],
    ) -> Optional[CommandUnreachableReason]:
        """이 대상에 명령을 보낼 수 없는 이유. 보낼 수 있으면 `None`.

        **엔티티를 못 세우는 자리를 위해 원시값으로 받는다** — `SensorReading.judge_stale` 과
        같은 모양이다. 대상 조회는 에어컨·노드·허브를 조인한 투영이라 어느 엔티티도 세울 수
        없고, 그렇다고 판정을 그 조회의 `WHERE` 에 두면 못 보내는 이유 다섯이 행 부재 하나로
        뭉개진다.

        순서가 뜻을 가진다 — 먼저 걸리는 것이 더 근본적인 이유다. 노드가 안 붙었으면 허브
        상태를 물어봐야 소용이 없다.

        Args:
            aircon_found: 그 매장에 그 에어컨이 있었나. 거짓이면 나머지는 안 본다.
            aircon_status: `AirconStatus` 저장값.
            ir_node_status: IR 노드의 `DeviceStatus` 저장값. **노드가 안 붙었으면 `None`** 이고,
                그 `None` 자체가 "미배정"이라는 답이다.
            hub_status: 그 노드가 매달린 허브의 `DeviceStatus` 저장값.
        Returns:
            보낼 수 없는 이유. 보낼 수 있으면 `None`.
        """
        if not aircon_found or aircon_status is None:
            return CommandUnreachableReason.AIRCON_NOT_FOUND
        if not AirconStatus(aircon_status).is_operable:
            return CommandUnreachableReason.AIRCON_INACTIVE
        if ir_node_status is None:
            return CommandUnreachableReason.IR_NODE_NOT_PAIRED
        if not DeviceStatus(ir_node_status).can_receive_command:
            return CommandUnreachableReason.IR_NODE_UNREACHABLE
        if hub_status is None or not DeviceStatus(hub_status).can_receive_command:
            return CommandUnreachableReason.HUB_UNREACHABLE
        return None

    def mark_sent(self, *, now: datetime, mqtt_cmd_id: int) -> None:
        """장치로 내보냈음을 기록한다 — **브로커가 매긴 번호를 함께 남긴다.**

        `mqtt_cmd_id` 는 발행 시점에 브로커가 이 명령에 매긴 1~65535 순환 번호이고,
        **ACK 가 돌아올 때 이 명령을 되찾는 열쇠**다(`payload->>'mqtt_cmd_id'` 로 찾는다).
        이 번호를 저장소가 `jsonb_set(payload, '{mqtt_cmd_id}', …)` 으로 SQL 에서 얹으면
        "나갈 때 브로커가 준 번호를 기록한다"는 도메인 사실이 SQL 한 줄에만 남고, 정본 U 의
        통짜 UPDATE 로는 표현할 수 없게 된다. 그래서 여기서 얹는다.

        NOTE 번호는 `cmd_id` 칸과 `payload` 의 `mqtt_cmd_id` 키 두 곳에 적는다. ACK 조회는 아직
        payload 키(표현식 인덱스)를 읽고, 다음 번호 시드는 칸을 읽는다. payload 키는 ACK 가
        칸으로 옮겨 가면 걷어 낸다.

        `payload` 를 제자리에서 고치지 않고 새 dict 로 갈아 끼운다 — 호출자가 넘긴 dict 를
        공유하고 있을 수 있어서다(`DeviceCommand.issue` 가 받은 그 객체다).

        Args:
            now: 전송 시각. 저장 제약이 `SENT` 에 이 값을 요구한다.
            mqtt_cmd_id: 브로커가 매긴 발행 번호.
        Raises:
            AppException: 대기 상태가 아니면
                DeviceErrorCode.COMMAND_TRANSITION_FORBIDDEN. 이미 나갔거나 끝난 명령을
                다시 보내는 것은 전이가 아니다.
        """
        if not self.is_pending():
            raise AppException(DeviceErrorCode.COMMAND_TRANSITION_FORBIDDEN)
        self.status = CommandStatus.SENT
        self.sent_at = now
        self.cmd_id = mqtt_cmd_id
        self.payload = {**self.payload, "mqtt_cmd_id": mqtt_cmd_id}

    def mark_acked(self, *, now: datetime) -> None:
        """장치가 수신을 확인했음을 기록한다. **성공 종착이다.**

        **대기 상태에서 확인이 와도 받는다.** 발행 직후 전송 마킹이 끝나기 전에 확인이 먼저
        도착할 수 있고(`postgres_device_command_repository` 가 `PENDING`·`SENT` 를 모두
        받는다), 거기서 거부하면 그 명령은 영원히 대기로 남는다. "보낸 적 없는 명령은
        확인받을 수 없다"로 막으면 현실과 어긋난다.

        **확인이 왔다는 것 자체가 나갔다는 증거**이므로, 전송 시각이 비어 있으면 이때 채운다.
        저장 제약(`ACKED` 면 `sent_at` 필수)도 그렇게 해야 지켜진다 — 그 위반이 실제 500 을
        내는 경로다(격자 G-1).

        Args:
            now: 확인 시각. 전송 시각이 비어 있으면 같은 값으로 채운다.
        Raises:
            AppException: 이미 끝난 명령이면 DeviceErrorCode.COMMAND_TRANSITION_FORBIDDEN.
        """
        if self.is_settled():
            raise AppException(DeviceErrorCode.COMMAND_TRANSITION_FORBIDDEN)
        if self.sent_at is None:
            self.sent_at = now
        self.status = CommandStatus.ACKED
        self.acked_at = now

    def fail(self, error_message: str, *, now: datetime) -> None:
        """실패로 끝낸다. **되돌릴 수 없다.**

        발행 직후든 전송 후든 실패할 수 있다 — 어느 단계에서 깨졌는지는 `sent_at` 이 말한다.

        Args:
            error_message: 실패 사유. 운영자가 읽는다.
            now: 실패 시각.
        Raises:
            AppException: 이미 끝난 명령이면 DeviceErrorCode.COMMAND_TRANSITION_FORBIDDEN.
        """
        if self.is_settled():
            raise AppException(DeviceErrorCode.COMMAND_TRANSITION_FORBIDDEN)
        self.status = CommandStatus.FAILED
        self.error_message = error_message

    def to_command(self, *, hub_mac: str, node_mac: Optional[str]) -> Command:
        """이 명령을 wire 명령(`Command`, 허브로 실제로 나가는 모양)으로 옮긴다.

        대상 MAC 은 이 타입이 스스로 구할 수 없어(여기는 `node_id` · `hub_id` UUID 만 안다)
        부르는 쪽이 찾아 넘긴다. 어느 MAC 을 대상으로 싣는지는 종류가 정한다.

            노드 대상(IR · 설정 · 테스트 · 노드 리셋)   node_mac
            허브 재시작                                hub_mac
            허브 상태 요청                              빈 문자열(허브 전체에 묻는다)

        저장 이름과 wire 이름이 다른 것은 둘이다: `RESET_NODE` → `RESET`, `RESET_HUB` → `HUB_RESET`.
        나머지는 같다. 번호(`cmd_id`)는 0 으로 둔다 — 발행할 때 매긴다. payload 에 남은 옛 번호
        (`mqtt_cmd_id`)는 싣지 않는다.

        Args:
            hub_mac: 명령이 지나갈 허브의 MAC.
            node_mac: 대상 노드의 MAC. 허브 대상 종류면 None 이어도 된다.
        Returns:
            발행 포트가 받는 명령 형태.
        Raises:
            AppException: 노드 대상 종류인데 `node_mac` 이 없으면 DeviceErrorCode.COMMAND_TARGET_MISSING.
        """
        if self.command_type is CommandType.HUB_STATUS:
            # 허브 상태 요청만 대상이 비어 있다. 지금 펌웨어 계약이 그렇다.
            target = ""
        elif self.TARGET_BY_TYPE[self.command_type] == "hub_id":
            target = hub_mac
        else:
            if node_mac is None:
                raise AppException(DeviceErrorCode.COMMAND_TARGET_MISSING)
            target = node_mac
        payload = {key: value for key, value in self.payload.items() if key != "mqtt_cmd_id"}
        return Command(
            target=target,
            type=self.WIRE_NAMES.get(self.command_type, self.command_type.value),
            payload=payload,
        )

    def effective_status(self, now: datetime) -> CommandStatus:
        """지금 화면에 보일 상태. **저장값이 아니라 판정이다.**

        `EXPIRED` 는 `device_commands.status` 에 안 들어 있는 값이다 — 유효 시간이 지난
        미종착 명령을 그때그때 만료로 **보여줄** 뿐, 행은 그대로 둔다(늦은 ACK 가 도착하면
        `ACKED` 로 돌아갈 수 있어야 한다). 실제로 행을 옮기는 것은 `expire()` 다.

        **이 판정을 SQL 로 다시 적지 마라.** `list_command_logs` 가
        `case(status in ('PENDING','SENT') and expires_at < now() → 'EXPIRED')` 로 두 벌째를
        들었을 때 경계가 갈렸다 — 이 레포의 만료 경계는 `<=`(`is_expired`) 하나인데 그 SQL 만
        `<` 였다. SQL 로 옮겨 적으면 같은 갈림이 다시 난다.
        `Hub`/`Node` 의 `ReportingDevice.effective_status` 와 같은 자리이고, 그쪽 규율도
        같다 — **물어보되 담지 않는다**(조회가 엔티티에게 묻고 View 에 싣는다).

        Args:
            now: 판정 기준 시각.
        """
        if self.status in (CommandStatus.PENDING, CommandStatus.SENT) and self.is_expired(now):
            return CommandStatus.EXPIRED
        return self.status

    def expire(self, *, now: datetime) -> None:
        """유효 시간이 지나 포기한다. **되돌릴 수 없다.**

        실패와 가른 이유는 원인이 다르기 때문이다 — 실패는 무언가 깨진 것이고, 만료는
        기다림이 끝난 것이다. 운영자가 둘을 같은 눈으로 보면 장치 고장과 응답 지연을
        구분하지 못한다.

        Args:
            now: 판정 기준 시각.
        Raises:
            AppException: 아직 만료되지 않았거나(유효 시간이 없는 경우 포함) 이미 끝난
                명령이면 DeviceErrorCode.COMMAND_TRANSITION_FORBIDDEN.
        """
        if self.is_settled() or not self.is_expired(now):
            raise AppException(DeviceErrorCode.COMMAND_TRANSITION_FORBIDDEN)
        self.status = CommandStatus.EXPIRED
