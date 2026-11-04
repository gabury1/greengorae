"""application · Result — 명령 로그 한 줄이 응용을 떠나 채널로 나가는 모양."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.core.domain.models.device.device_command import DeviceCommand


class CommandLogResult(BaseModel):
    """대시보드 명령 로그의 한 줄.

    NOTE `status` 는 저장값이 아니라 **판정**이다. 유효 시간이 지난 미종착 명령을 그때그때
    `EXPIRED` 로 보여줄 뿐 행은 그대로 둔다 — 늦은 ACK 가 도착하면 `ACKED` 로 돌아갈 수
    있어야 하기 때문이다. 판정 자체는 `DeviceCommand.effective_status` 가 소유하고 여기는
    묻기만 한다. **이 판정을 SQL 로 다시 적지 마라** — SQL 에 같은 규칙을 두 벌 적으면
    `<` 와 `<=` 처럼 경계가 갈린다.
    """

    model_config = ConfigDict(frozen=True)

    id: str
    # 허브로 나간 명령 번호. 설정 명령 응답의 `cmd_id` · ACK 와 이 값으로 맞춘다. 번호가 없던 옛 행은 None
    cmd_id: int | None = None
    command_type: str
    source: str
    status: str  # 표시용 판정(위 NOTE). 저장된 `device_commands.status` 와 다를 수 있다
    aircon_id: str | None = None
    node_id: str | None = None
    hub_id: str | None = None
    payload: dict
    sent_at: str | None = None  # 전송 전이면 None
    acked_at: str | None = None
    failure_reason: str | None = None
    created_at: str

    @classmethod
    def of(cls, command: DeviceCommand, *, now: datetime) -> "CommandLogResult":
        """엔티티에서 화면 모양으로 옮기며 만료를 판정한다.

        Args:
            command: 저장값 그대로의 명령. 이 메서드는 그것을 바꾸지 않는다.
            now: 판정 기준 시각. **밖에서 받는다** — 항목마다 스스로 시계를 읽으면 같은
                목록 안에서 기준이 미세하게 달라진다.
        """
        return cls(
            id=str(command.id),
            cmd_id=command.cmd_id,
            command_type=command.command_type.value,
            source=command.source.value,
            status=command.effective_status(now).value,
            aircon_id=_maybe(command.aircon_id),
            node_id=_maybe(command.node_id),
            hub_id=_maybe(command.hub_id),
            payload=command.payload or {},
            sent_at=_iso(command.sent_at),
            acked_at=_iso(command.acked_at),
            failure_reason=command.error_message,
            created_at=command.created_at.isoformat(),
        )


def _maybe(value: UUID | None) -> str | None:
    return str(value) if value else None


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


class CommandLogsPageResult(BaseModel):
    """명령 로그 한 페이지.

    `next_cursor` 는 **다음 요청에 그대로 되돌려주는 불투명 토큰**이다. 없으면 마지막
    페이지다 — 값이 있는데 다음이 없으면 클라이언트가 빈 페이지를 한 번 더 받는다.
    """

    model_config = ConfigDict(frozen=True)

    items: list[CommandLogResult]
    next_cursor: str | None = None
