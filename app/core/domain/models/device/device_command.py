"""domain · Entity — 장치 명령.

장치로 내보내는 명령 **한 건의 생애**를 추적한다. 발행되고, 나가고, 응답을 받거나 실패하거나
늙어 죽는다. 이 타입은 자기 한 건으로 판정되는 것만 진다 — 어느 상태로 갈 수 있는가.

- 상태는 한 방향으로만 흐른다: `PENDING` → `SENT` → `ACKED`. 어느 지점에서든 `FAILED` ·
  `EXPIRED` 로 끝날 수 있고, **끝난 것은 되돌아오지 않는다**(`is_settled()` 가 참이면 어떤
  전이도 거부한다).
- **전이에 시각이 딸려 있다.** 보내면 `sent_at`, 확인받으면 `acked_at` 이 함께 찍힌다.
  저장 제약이 그것을 강제한다(`SENT`/`ACKED` 면 `sent_at` 필수, `ACKED` 면 `acked_at`
  필수) — 엔티티가 같은 규칙을 저장 전에 건다.
- **유효 시간은 선택이다.** `ttl` 을 주지 않은 명령은 스스로 늙지 않으며, 응답이 없으면
  실패로 끝내야 한다. 만료 경계는 `<=` 로 `RefreshToken`·`StoreInvitation` 과 같다.
- 출처가 여러 갈래라(제어 판단 발·대시보드 수동·시스템) 연결 식별자가 전부 선택이다.
  어떤 명령은 판단에서, 어떤 명령은 특정 노드·허브·회원에게서만 유래한다.
- **"이 명령을 지금 보내도 되나"는 여기서 지지 않는다.** 장치가 온라인인지·매장이 제어
  대상인지는 다른 엔티티에 걸친 판정이라 도메인 서비스 몫이다.
- 저장 매핑(`DeviceCommandRow`)과 짝이다. 어휘는 `ck_device_commands_status` 와 같은
  목록을 들고 있다.
"""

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
        CommandType.HUB_STATUS: "hub_id",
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

        NOTE **전용 필드가 아니라 `payload` 안의 키 하나다.** IR 명령 내용(무엇을 시킬까)과
        전송 식별자(어떻게 되찾을까)가 같은 dict 에 섞여 있다는 뜻이다. 컬럼으로 빼면
        ACK 조회가 JSON 을 안 뒤져도 되지만 마이그레이션이 붙는 별건이다 — 그때
        옮길 값이 이미 엔티티 안에 있게 하려고 이 자리를 엔티티로 올렸다.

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

    def to_command(self, *, target_mac: str, cmd_id: int) -> Command:
        """이 명령을 장치가 알아듣는 발행 형태로 옮긴다. **아직 비어 있다.**

        자리를 먼저 잡아 두는 이유: 발행 형태를 조립할 값의 대부분(`command_type`·`payload`)을
        이 타입이 이미 쥐고 있다. 지금은 그 조립이 도메인 서비스·유스케이스에 흩어져 있어,
        같은 명령이 경로마다 다른 모양으로 나갈 수 있다.

        모자란 값 둘은 인자로 받는다 — 이 타입이 스스로 구할 수 없기 때문이다.

            target_mac  대상의 MAC. 여기는 `node_id`·`hub_id`(UUID) 만 알아 조회가 필요하다
            cmd_id      허브별 1~65535 순환 채번. 재시작을 견디려 DB max 에서 이어간다

        **왜 아직 구현하지 않았나.** 남은 조각이 `command_type` → 프로토콜 표기 매핑인데
        (예: `RESET_NODE` → `"RESET"`), 프로토콜 개편이 예정돼 있어 지금 만들면 그때 통째로
        버려진다. 개편에서 "프로토콜 어휘 = 저장 어휘"로 맞추면 매핑 자체가 사라지고, 그때
        이 메서드는 두 인자를 받아 조립만 하는 얇은 것이 된다(백로그 F-13).

        Args:
            target_mac: 명령이 나갈 장치의 MAC 주소.
            cmd_id: 허브 단위 순환 명령 번호.
        **포트 계약을 반환한다.** 도메인이 포트를 아는 것은 헥사고날의 정의이지만
        (포트는 도메인이 소유한 계약), `lint-imports` 의 층 목록은 `ports -> domain.models`
        가 실재해서 models 를 맨 아래 둔 탓에 반대 방향이 형식상 위반으로 잡힌다. 그래서
        `pyproject.toml` 의 `ignore_imports` 에 이 한 줄만 예외로 등록해 뒀다.
        **필드로 품는 것은 여전히 안 된다** — 경계 데이터를 엔티티가 소유하면 Entity 규율
        §2 위반이 맞다. 여기는 반환 타입일 뿐이다.

        Returns:
            발행 포트가 받는 명령 형태.
        Raises:
            AppException: 언제나 DeviceErrorCode.COMMAND_WIRE_NOT_IMPLEMENTED.
        """
        raise AppException(DeviceErrorCode.COMMAND_WIRE_NOT_IMPLEMENTED)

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
