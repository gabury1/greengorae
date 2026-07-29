"""domain · Entity — 장치 명령.

장치로 내보내는 명령 **한 건의 생애**를 추적한다. 발행되고, 나가고, 응답을 받거나 실패하거나
늙어 죽는다. 이 타입은 자기 한 건으로 판정되는 것만 진다 — 어느 상태로 갈 수 있는가.

- 상태는 한 방향으로만 흐른다: `PENDING` → `SENT` → `ACKED`. 어느 지점에서든 `FAILED` ·
  `EXPIRED` 로 끝날 수 있고, **끝난 것은 되돌아오지 않는다**(`is_settled()` 가 참이면 어떤
  전이도 거부한다).
- **전이에 시각이 딸려 있다.** 보내면 `sent_at`, 확인받으면 `acked_at` 이 함께 찍힌다.
  저장 제약이 그걸 강제하고 있었다(`SENT`/`ACKED` 면 `sent_at` 필수, `ACKED` 면 `acked_at`
  필수) — 엔티티가 같은 규칙을 저장 전에 건다.
- **유효 시간은 선택이다.** `ttl` 을 주지 않은 명령은 스스로 늙지 않으며, 응답이 없으면
  실패로 끝내야 한다. 만료 경계는 `<=` 로 `RefreshToken`·`StoreInvitation` 과 같다.
- ⚠️ 출처가 여러 갈래라(제어 판단 발·대시보드 수동·시스템) 연결 식별자가 전부 선택이다.
  어떤 명령은 판단에서, 어떤 명령은 특정 노드·허브·회원에게서만 유래한다.
- ⚠️ **"이 명령을 지금 보내도 되나"는 여기서 지지 않는다.** 장치가 온라인인지·매장이 제어
  대상인지는 다른 엔티티에 걸친 판정이라 도메인 서비스 몫이다.
- ⚠️ 저장 매핑(`DeviceCommandRow`)과 짝이다. 어휘는 `ck_device_commands_status` 와 같은
  목록을 들고 있다.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, ClassVar, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from uuid6 import uuid7

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device.enums.command_source import CommandSource
from app.core.domain.models.device.enums.command_status import CommandStatus
from app.core.domain.models.device.enums.command_type import CommandType


class DeviceCommand(BaseModel):
    # 둘 다 pydantic 기본이 off다. 끄면 기본값과 대입이 검증을 건너뛴다.
    model_config = ConfigDict(validate_default=True, validate_assignment=True)

    # 종착 상태 — 여기 도달하면 어떤 전이도 받지 않는다.
    SETTLED_STATUSES: ClassVar[tuple[CommandStatus, ...]] = (
        CommandStatus.ACKED,
        CommandStatus.FAILED,
        CommandStatus.EXPIRED,
    )

    # 명령 종류가 요구하는 타겟 — 저장 제약 셋이 지고 있던 규칙을 여기로 가져온다.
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
    # 출처가 다양(제어 판단발/대시보드 수동/기타)해서 연결 FK들이 모두 Optional —
    # 어떤 명령은 decision에서, 어떤 명령은 특정 노드/허브/멤버에서만 유래한다.
    decision_id: Optional[UUID] = None
    aircon_id: Optional[UUID] = None
    node_id: Optional[UUID] = None
    hub_id: Optional[UUID] = None
    member_id: Optional[UUID] = None
    command_type: CommandType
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
                COMMAND_ACTOR_MISSING. 둘 다 저장 제약이 지고 있던 규칙을 저장 전에 거는 것이다.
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

    def mark_sent(self, *, now: datetime) -> None:
        """장치로 내보냈음을 기록한다.

        Args:
            now: 전송 시각. 저장 제약이 `SENT` 에 이 값을 요구한다.
        Raises:
            AppException: 대기 상태가 아니면
                DeviceErrorCode.COMMAND_TRANSITION_FORBIDDEN. 이미 나갔거나 끝난 명령을
                다시 보내는 것은 전이가 아니다.
        """
        if not self.is_pending():
            raise AppException(DeviceErrorCode.COMMAND_TRANSITION_FORBIDDEN)
        self.status = CommandStatus.SENT
        self.sent_at = now

    def mark_acked(self, *, now: datetime) -> None:
        """장치가 수신을 확인했음을 기록한다. **성공 종착이다.**

        보낸 적 없는 명령은 확인받을 수 없다 — 저장 제약(`ACKED` 면 `sent_at` 필수)이 같은
        말을 하고 있고, 엔티티가 그것을 저장 전에 건다.

        Args:
            now: 확인 시각.
        Raises:
            AppException: 전송 상태가 아니면 DeviceErrorCode.COMMAND_TRANSITION_FORBIDDEN.
        """
        if self.status is not CommandStatus.SENT:
            raise AppException(DeviceErrorCode.COMMAND_TRANSITION_FORBIDDEN)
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
