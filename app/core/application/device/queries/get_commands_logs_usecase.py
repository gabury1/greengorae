"""application · Usecase — 대시보드가 매장의 명령 로그 한 페이지를 읽는다.

목적: 저장된 명령을 화면 모양으로 옮기며 **만료를 판정해 보여준다**.
핵심 책임: 커서를 정렬 키로 풀어 저장소에 넘기고, 시각을 읽어 도메인에 내려보내고,
      다음 페이지 지점을 토큰으로 실어 준다. **판정을 짓지 않는다** — 만료 여부는
      `DeviceCommand.effective_status` 가 소유한다.
주요 협력자: `DeviceCommandRepository`(저장값 조회) · `CursorCodec`(토큰 규격).
"""

from datetime import datetime
from typing import Callable

from app.common.clock import utc_now
from app.common.error import AppException, DashboardErrorCode
from app.common.pagination import CursorCodec
from app.core.ports.repositories.store_scope import UNSET
from app.core.application.device.result import CommandLogResult, CommandLogsPageResult
from app.core.ports.repositories.device_command_repository import DeviceCommandRepository

# 순서가 계약이다 — SQL 의 `ORDER BY created_at DESC, id DESC` 와 같은 순서로 적는다.
COMMAND_LOGS_CURSOR = CursorCodec(
    fields=("created_at", "id"),
    invalid=DashboardErrorCode.INVALID_DASHBOARD_LOG_CURSOR,
)


class GetCommandsLogsUsecase:
    """매장의 명령 로그를 커서 페이지네이션으로 조회한다.

    NOTE 만료는 **보여주기만** 하고 행은 안 바꾼다. 늦은 ACK 가 도착하면 `ACKED` 로
    돌아갈 수 있어야 하기 때문이다. 실제로 행을 옮기는 `DeviceCommand.expire` 는 아직
    부르는 데가 없다(만료 스윕 경로 없음 — 백로그).
    """

    def __init__(
        self,
        device_command_repository: DeviceCommandRepository,
        clock: Callable[[], datetime] = utc_now,
    ):
        self.device_command_repository = device_command_repository
        # 시각은 응용이 읽어 내려보낸다. 항목마다 스스로 읽으면 같은 목록 안에서 만료
        # 기준이 미세하게 달라진다.
        self.clock = clock

    def execute(self, *, store_id: str, limit: int, cursor: str | None) -> CommandLogsPageResult:
        """명령 로그 한 페이지와 다음 지점을 준다.

        Args:
            store_id: 매장. 경계는 저장소가 조인으로 건다.
            limit: 한 페이지에 실을 최대 건수.
            cursor: 직전 페이지가 준 `next_cursor`. 첫 페이지면 `None`.

        Returns:
            이 페이지의 항목과 다음 커서. 더 볼 것이 없으면 `next_cursor` 가 `None` 이다.

        Raises:
            AppException: 커서가 어긋나면 `INVALID_DASHBOARD_LOG_CURSOR`,
                매장이 없으면 저장소가 도메인 에러를 던진다. 로그가 하나도 없는 것은
                오류가 아니라 빈 목록이다.
        """
        # 1. 토큰을 정렬 키로 푼다 — 저장소는 토큰 형식을 모른다.
        # 커서가 없으면 술어를 안 건다 — `None` 은 SQL NULL 이라 뜻이 다르다(store_scope).
        after = self._decode(cursor) if cursor else UNSET
        # 2. **한 개 더** 읽는다. 그래야 다음 페이지가 있는지 알 수 있다.
        rows = self.device_command_repository.find_all(store_id=store_id, limit=limit + 1, after=after)
        has_more = len(rows) > limit
        page = rows[:limit]
        # 3. 한 시각으로 만료를 판정해 화면 모양으로 옮긴다.
        now = self.clock()
        return CommandLogsPageResult(
            items=[CommandLogResult.of(command, now=now) for command in page],
            # 4. 더 볼 것이 있을 때만 지점을 싣는다 — 마지막 페이지에서 토큰을 주면
            #    클라이언트가 빈 페이지를 한 번 더 받는다.
            next_cursor=self._encode(page[-1]) if has_more and page else None,
        )

    @staticmethod
    def _decode(cursor: str) -> tuple[datetime, str]:
        """토큰을 정렬 키로 푼다 — **시각으로 읽히는지는 여기서 본다.**

        `CursorCodec` 은 값이 문자열인지까지만 본다. 어떤 필드가 시각인지 아는 쪽이
        규격을 가진 이쪽뿐이라서다. 반환 순서는 어댑터의 keyset 비교와 같아야 한다.
        """
        key = COMMAND_LOGS_CURSOR.decode(cursor)
        try:
            created_at = datetime.fromisoformat(key["created_at"])
        except ValueError:
            raise AppException(DashboardErrorCode.INVALID_DASHBOARD_LOG_CURSOR)
        return (created_at, key["id"])

    @staticmethod
    def _encode(command) -> str:
        """이번 페이지의 **마지막** 행을 다음 페이지의 시작 지점으로 싣는다."""
        return COMMAND_LOGS_CURSOR.encode(created_at=command.created_at.isoformat(), id=str(command.id))
