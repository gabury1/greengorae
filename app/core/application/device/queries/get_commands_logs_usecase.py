"""application · Usecase — 대시보드가 매장의 명령 로그 최신 목록을 읽는다.

목적: 저장된 명령을 화면 모양으로 옮기며 **만료를 판정해 보여준다**.
핵심 책임: 시각을 읽어 도메인에 내려보내고, 결과를 `CommandLogResult` 로 조립한다.
      **판정을 짓지 않는다** — 만료 여부는 `DeviceCommand.effective_status` 가 소유한다.
주요 협력자: `DeviceCommandRepository`(저장값 조회).
"""

from datetime import datetime
from typing import Callable

from app.common.clock import utc_now
from app.core.application.device.result import CommandLogResult
from app.core.ports.repositories.device_command_repository import DeviceCommandRepository


class GetCommandsLogsUsecase:
    """매장의 명령 로그 최신 `limit` 건을 준다.

    NOTE 만료는 **보여주기만** 하고 행은 안 바꾼다. 늦은 ACK 가 도착하면 `ACKED` 로
    돌아갈 수 있어야 하기 때문이다. 실제로 행을 옮기는 `DeviceCommand.expire` 는 아직
    부르는 데가 없다(만료 스윕 경로 없음 — 백로그).

    NOTE **커서 페이지네이션이 이름뿐이다.** `cursor` 를 받아 저장소까지 넘기지만 저장소가
    그것을 SQL 에 안 싣고 조용히 버린다 — 매 호출이 최신 `limit` 건만 돌려주므로 **두 번째
    페이지를 요청해도 첫 페이지가 온다.** 그래서 `next_cursor` 도 못 준다(라우터가 `None` 을
    하드코딩한다). 재료가 없어서가 아니다 — 마지막 항목의 정렬 키는 손에 있고,
    `GetRecentEventsUsecase` 가 `limit + 1` 로 읽어 `has_more` 를 판단하는 선례를 이미 세웠다
    (`common/pagination.CursorCodec`). 막힌 자리는 저장소이고, 그쪽 주석이 스스로
    "은수 판단 대기" 로 적어 뒀다(응답 계약이 움직이는 별건).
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

    def execute(self, *, store_id: str, limit: int, cursor: str | None) -> list[CommandLogResult]:
        """명령 로그 최신 목록을 화면 모양으로 준다.

        Raises:
            AppException: 매장이 없으면 저장소가 도메인 에러를 던진다. 로그가 하나도
                없는 것은 오류가 아니라 빈 목록이다.
        """
        # 1. 저장값을 읽는다 — 표시 판정이 안 태워진 엔티티다.
        commands = self.device_command_repository.find_all(store_id=store_id, limit=limit, cursor=cursor)
        # 2. 한 시각으로 만료를 판정해 화면 모양으로 옮긴다.
        now = self.clock()
        return [CommandLogResult.of(command, now=now) for command in commands]
