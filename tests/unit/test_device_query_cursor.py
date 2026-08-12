"""device 조회 둘의 커서 페이지네이션을 재는 그물.

전에는 이름뿐이었다 — `cursor` 를 받아 저장소까지 넘겼지만 저장소가 SQL 에 안 실어
**두 번째 페이지 요청도 첫 페이지를 받았다**. 유즈케이스는 `next_cursor` 를 아예 못 줬다.

NOTE 커서는 **경계에서 틀린다.** 마지막 페이지에서 토큰을 주면 클라이언트가 빈 페이지를
   한 번 더 받고, 한 개 덜 읽으면 항목이 조용히 사라진다. 그래서 개수보다 경계를 잰다.
"""

from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest

from app.common.error import AppException
from app.core.ports.repositories.store_scope import UNSET
from app.core.application.device.queries.get_commands_logs_usecase import (
    COMMAND_LOGS_CURSOR,
    GetCommandsLogsUsecase,
)
from app.core.domain.models.device.device_command import DeviceCommand
from app.core.domain.models.device.enums.command_source import CommandSource
from app.core.domain.models.device.enums.command_status import CommandStatus
from app.core.domain.models.device.enums.command_type import CommandType

NOW = datetime(2026, 8, 5, 12, 0, tzinfo=timezone.utc)


def _command(seq: int) -> DeviceCommand:
    return DeviceCommand(
        id=UUID(int=seq),
        store_id=uuid4(),
        command_type=CommandType.IR_SEND,
        source=CommandSource.MANUAL,
        status=CommandStatus.ACKED,
        payload={},
        created_at=NOW - timedelta(minutes=seq),
        expires_at=NOW + timedelta(seconds=30),
    )


class _Repo:
    """저장소 대역 — `after` 를 실제로 존중한다(실 어댑터의 keyset WHERE 자리)."""

    def __init__(self, rows: list[DeviceCommand]):
        self.rows = rows
        self.calls: list[dict] = []

    def find_all(self, *, store_id, limit, after=UNSET):
        self.calls.append({"limit": limit, "after": after})
        rows = self.rows
        if after is not UNSET:
            created_at, row_id = after
            rows = [r for r in rows if (r.created_at, str(r.id)) < (created_at, row_id)]
        return rows[:limit]


def _usecase(rows):
    repo = _Repo(rows)
    return GetCommandsLogsUsecase(repo, clock=lambda: NOW), repo


class TestFirstPage:
    def test_다음이_있으면_커서를_준다(self):
        usecase, _ = _usecase([_command(i) for i in range(1, 6)])

        page = usecase.execute(store_id=str(uuid4()), limit=2, cursor=None)

        assert len(page.items) == 2
        assert page.next_cursor is not None

    def test_한_개_더_읽어_다음_유무를_안다(self):
        usecase, repo = _usecase([_command(i) for i in range(1, 6)])

        usecase.execute(store_id=str(uuid4()), limit=2, cursor=None)

        assert repo.calls[0]["limit"] == 3, "limit+1 로 읽지 않으면 다음 유무를 못 안다"

    def test_넘겨준_항목_수는_limit_을_안_넘는다(self):
        usecase, _ = _usecase([_command(i) for i in range(1, 6)])

        page = usecase.execute(store_id=str(uuid4()), limit=2, cursor=None)

        assert len(page.items) == 2, "더 읽은 한 개가 화면으로 새면 안 된다"


class TestLastPage:
    def test_딱_맞게_끝나면_커서를_안_준다(self):
        # 이 경계가 제일 잘 틀린다 — 남은 것이 정확히 limit 이면 다음 페이지는 비어 있다.
        usecase, _ = _usecase([_command(1), _command(2)])

        page = usecase.execute(store_id=str(uuid4()), limit=2, cursor=None)

        assert len(page.items) == 2
        assert page.next_cursor is None, "빈 페이지를 한 번 더 받게 된다"

    def test_비어_있으면_커서를_안_준다(self):
        usecase, _ = _usecase([])

        page = usecase.execute(store_id=str(uuid4()), limit=10, cursor=None)

        assert (page.items, page.next_cursor) == ([], None)


class TestSecondPage:
    def test_커서를_주면_그_뒤부터_온다(self):
        rows = [_command(i) for i in range(1, 6)]
        usecase, _ = _usecase(rows)

        first = usecase.execute(store_id=str(uuid4()), limit=2, cursor=None)
        second = usecase.execute(store_id=str(uuid4()), limit=2, cursor=first.next_cursor)

        assert [i.id for i in second.items] == [str(rows[2].id), str(rows[3].id)]

    def test_페이지가_겹치지_않는다(self):
        rows = [_command(i) for i in range(1, 6)]
        usecase, _ = _usecase(rows)

        first = usecase.execute(store_id=str(uuid4()), limit=2, cursor=None)
        second = usecase.execute(store_id=str(uuid4()), limit=2, cursor=first.next_cursor)

        assert not ({i.id for i in first.items} & {i.id for i in second.items})

    def test_커서가_저장소까지_간다(self):
        usecase, repo = _usecase([_command(i) for i in range(1, 6)])

        first = usecase.execute(store_id=str(uuid4()), limit=2, cursor=None)
        usecase.execute(store_id=str(uuid4()), limit=2, cursor=first.next_cursor)

        assert repo.calls[1]["after"] is not UNSET, "커서가 또 조용히 버려졌다"


class TestBrokenCursor:
    def test_망가진_토큰은_도메인_에러다(self):
        usecase, _ = _usecase([_command(1)])

        with pytest.raises(AppException):
            usecase.execute(store_id=str(uuid4()), limit=2, cursor="!!!not-base64!!!")

    def test_규격이_다른_토큰도_거절한다(self):
        usecase, _ = _usecase([_command(1)])
        남의_토큰 = COMMAND_LOGS_CURSOR.encode(created_at=NOW.isoformat(), id="x")[:-4] + "zzzz"

        with pytest.raises(AppException):
            usecase.execute(store_id=str(uuid4()), limit=2, cursor=남의_토큰)
