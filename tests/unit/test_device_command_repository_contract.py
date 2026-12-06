"""DeviceCommand 정본 슬롯의 **시그니처·발행 SQL 자체**를 계약으로 재는 래칫.

거울: tests/unit/test_node_repository_contract.py · tests/unit/test_aircon_repository_contract.py.

이 파일이 재는 것은 하나다 — **`for_update` 가 실제로 `FOR UPDATE` 를 내보내는가.**
인자만 시그니처에 있고 어댑터가 그것을 안 읽으면, 호출부는 잠갔다고 믿는데 아무것도
안 잠긴다. 그 어긋남은 실 DB 테스트로도 잘 안 잡힌다: 뒤따르는 `update` 가 자기 락을
다시 걸어 결과가 같아지기 때문에 초록이 나온다. 그래서 여기서는 **발행되는 문장**을
구조로 본다.

NOTE **`FOR UPDATE` 가 나간다 ≠ 창이 닫힌다.** 0행을 매치한 `SELECT … FOR UPDATE` 는
아무것도 잠그지 않는다(2026-08-06 실 DB 반증: A 가 없는 키를 `FOR UPDATE` 로 잡아도
B 의 같은 키 INSERT 가 0.00s 로 통과, 대조군은 5초 대기). 그래서 아래 테스트들은
"문장이 나갔다"까지만 주장하고, 무엇이 닫혔는지는 주장하지 않는다.
"""

from __future__ import annotations

import inspect
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy.dialects import postgresql

from app.core.adapters.outbound.persistence.repositories.postgres_device_command_repository import (
    PostgresDeviceCommandRepository,
)
from app.core.ports.repositories.device_command_log_repository import DeviceCommandLogRepository
from app.core.ports.repositories.device_command_repository import DeviceCommandRepository


# ---------------------------------------------------------------------------
# 발행 SQL 을 기록하는 대역
# ---------------------------------------------------------------------------


class _Result:
    def __init__(self, rows):
        self.rows = rows

    def mappings(self):
        return self

    def all(self):
        return self.rows

    def first(self):
        return self.rows[0] if self.rows else None

    def one_or_none(self):
        return self.rows[0] if self.rows else None

    def scalar_one(self):
        return self.rows[0] if self.rows else None


class _RecordingSession:
    """발행된 statement 를 순서대로 모으고, 미리 정한 행을 돌려주는 Session 대역."""

    def __init__(self, script=()):
        self.script = list(script)
        self.statements: list[Any] = []

    def execute(self, statement, params=None):
        self.statements.append(statement)
        index = len(self.statements) - 1
        return _Result(self.script[index] if index < len(self.script) else [])

    def commit(self):
        return None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return None


class _SessionFactory:
    def __init__(self, session):
        self.session = session

    def __call__(self):
        return self.session


def _sql(statement) -> str:
    return " ".join(str(statement.compile(dialect=postgresql.dialect())).split())


def _find_latest_sql(*, for_update: bool) -> str:
    session = _RecordingSession()
    repo = PostgresDeviceCommandRepository(_SessionFactory(session))

    repo.find_latest(hub_mac="AA:BB:CC:DD:EE:01", cmd_id=7, for_update=for_update)

    assert len(session.statements) == 1, f"한 문장이 아니다: {len(session.statements)}"
    return _sql(session.statements[0])


class TestForUpdateActuallyReachesTheStatement:
    """인자가 배선돼 있는가 — 시그니처에만 있고 본문이 안 읽는 자리를 막는다."""

    def test_the_default_read_takes_no_lock(self):
        """기본값은 잠그지 않는다. 켜지 않은 읽기가 남의 쓰기를 막으면 안 된다."""
        assert "FOR UPDATE" not in _find_latest_sql(for_update=False)

    def test_turning_it_on_emits_for_update(self):
        """`for_update=True` 면 그 문장에 `FOR UPDATE` 가 실려 나간다."""
        assert "FOR UPDATE" in _find_latest_sql(for_update=True)

    def test_the_lock_is_not_a_share_lock(self):
        """`FOR SHARE` 가 아니다 — 이 읽기의 뜻은 "고칠 셈으로 읽는다"다."""
        locking = _find_latest_sql(for_update=True)
        assert "FOR SHARE" not in locking, "공유 락으로는 뒤따르는 쓰기를 직렬화하지 못한다"

    def test_the_locked_row_is_the_command_row(self):
        """잠그는 대상이 `device_commands` 다. 허브는 WHERE 안의 서브쿼리라 락 밖이다."""
        locking = _find_latest_sql(for_update=True)
        assert locking.startswith("SELECT"), f"락 SELECT 가 아니다: {locking}"
        assert "FROM device_commands" in locking
        assert "FOR UPDATE OF" not in locking, (
            "`OF` 로 대상을 좁히면 FROM 이 늘어난 날 무엇이 잠기는지가 조용히 갈린다"
        )

    def test_the_lock_does_not_change_what_the_query_selects(self):
        """락은 문장의 **뜻**을 안 바꾼다 — 술어·정렬·상한이 같아야 한다.

        여기가 갈리면 `for_update` 가 "잠근다"가 아니라 "다른 행을 준다"가 된다.
        """
        plain = _find_latest_sql(for_update=False)
        locking = _find_latest_sql(for_update=True)
        assert locking.replace(" FOR UPDATE", "") == plain


class TestTheListingSlotDoesNotTakeALock:
    """목록 조회는 잠글 대상이 "이 행"이 아니라 페이지 한 장이다 — 인자를 안 판다."""

    @pytest.mark.parametrize("owner", [DeviceCommandLogRepository, PostgresDeviceCommandRepository])
    def test_find_all_has_no_for_update(self, owner):
        params = inspect.signature(getattr(owner, "find_all")).parameters
        assert "for_update" not in params, (
            "find_all 에 for_update 를 열면 다음 페이지가 다른 행 집합이라 그 락이 무엇을 "
            "보장하는지 말할 수 없다. 고칠 행이 정해진 자리는 find_latest 다."
        )

    def test_the_listing_statement_is_not_a_locking_read(self):
        session = _RecordingSession(script=[[True], []])
        repo = PostgresDeviceCommandRepository(_SessionFactory(session))

        repo.find_all(store_id=str(uuid4()), limit=10)

        for statement in session.statements:
            assert "FOR UPDATE" not in _sql(statement)


class TestSignaturesEncodeTheContract:
    """CI 에 정적 타입체커가 없다 — 계약을 지키는 것은 런타임 TypeError 다."""

    @pytest.mark.parametrize("owner", [DeviceCommandRepository, PostgresDeviceCommandRepository])
    def test_for_update_is_keyword_only_and_defaults_to_false(self, owner):
        """기본값이 `False` 라 호출부 계약이 안 바뀐다. 켜는 것은 호출부 판단이다."""
        param = inspect.signature(getattr(owner, "find_latest")).parameters["for_update"]
        assert param.default is False, "기본값이 True 면 읽기 하나가 커밋까지 행을 쥔다"
        assert param.kind is inspect.Parameter.KEYWORD_ONLY

    @pytest.mark.parametrize("owner", [DeviceCommandRepository, PostgresDeviceCommandRepository])
    def test_find_latest_takes_every_argument_by_keyword(self, owner):
        params = inspect.signature(getattr(owner, "find_latest")).parameters
        for name in ("hub_mac", "cmd_id"):
            assert params[name].kind is inspect.Parameter.KEYWORD_ONLY
            assert params[name].default is inspect.Parameter.empty

    def test_the_port_and_the_adapter_agree(self):
        """구조적 타이핑이라 어긋남이 컴파일에 안 잡힌다(부품 Repository §6).

        타입힌트가 아니라 **인자 모양**을 맞댄다 — 어댑터는 `from __future__ import
        annotations` 라 애너테이션이 문자열이고, 그것끼리 비교하면 늘 어긋난다.
        """

        def shape(owner):
            return [
                (name, param.kind, param.default)
                for name, param in inspect.signature(getattr(owner, "find_latest")).parameters.items()
            ]

        assert shape(PostgresDeviceCommandRepository) == shape(DeviceCommandRepository)


class TestAdapterActuallyImplementsEverySlot:
    """Protocol 명시 상속의 함정 — 포트에서 이름을 바꾸고 어댑터에서 안 바꾸면
    상속된 `...` 본문이 None 을 조용히 반환한다. "자기 클래스가 직접 정의했나"를 잰다.
    """

    @pytest.mark.parametrize(
        "slot", ["find", "has_newer", "latest_cmd_ids", "find_latest", "find_all", "create", "update"]
    )
    def test_slot_is_defined_by_the_adapter_itself(self, slot):
        assert slot in PostgresDeviceCommandRepository.__dict__, (
            f"`{slot}` 이 포트에서 상속만 되고 있다 — 호출하면 None 이 조용히 돌아온다"
        )


class TestTheUpdateSlotLocksInsideItself:
    """U 슬롯의 락은 인자가 아니라 슬롯 자신이 진다(부품 Repository §한 메서드 = 한 원자)."""

    def test_update_does_not_take_a_for_update_argument(self):
        params = inspect.signature(DeviceCommandRepository.update).parameters
        assert "for_update" not in params, "U 는 잠글지를 고르지 않는다 — 늘 잠근다"

    def test_the_first_statement_of_update_is_a_locking_select(self):
        now = datetime.now(timezone.utc)
        row = {
            "id": uuid4(),
            "aircon_id": uuid4(),
            "node_id": None,
            "hub_id": uuid4(),
            "member_id": uuid4(),
            "command_type": "IR_SEND",
            "payload": {},
            "source": "MANUAL",
            "status": "PENDING",
            "sent_at": None,
            "acked_at": None,
            "expires_at": now,
            "error_message": None,
            "created_at": now,
        }
        session = _RecordingSession(script=[[row], [row]])
        repo = PostgresDeviceCommandRepository(_SessionFactory(session))

        repo.update(row["id"], lambda command: None)

        locking = _sql(session.statements[0])
        assert locking.startswith("SELECT"), f"첫 문장이 락 SELECT 가 아니다: {locking}"
        assert "FOR UPDATE" in locking, "잠그지 않고 읽으면 판정이 잠기지 않은 값을 본다"


def _find_sql(*, for_update: bool) -> str:
    session = _RecordingSession()
    repo = PostgresDeviceCommandRepository(_SessionFactory(session))

    repo.find(uuid4(), for_update=for_update)

    assert len(session.statements) == 1, f"한 문장이 아니다: {len(session.statements)}"
    return _sql(session.statements[0])


class TestFindReadsOneRowById:
    """`find` — 큐가 준 명령 id 로 행 하나를 읽는다. 제어 워커가 보내기 전에 부른다."""

    def test_it_selects_by_id_only(self):
        sql = _find_sql(for_update=False)
        assert sql.startswith("SELECT") and "FROM device_commands" in sql
        assert "WHERE device_commands.id =" in sql
        assert "FOR UPDATE" not in sql

    def test_turning_it_on_emits_for_update(self):
        assert _find_sql(for_update=True).endswith("FOR UPDATE")

    def test_missing_row_is_none(self):
        session = _RecordingSession(script=[[]])
        assert PostgresDeviceCommandRepository(_SessionFactory(session)).find(uuid4()) is None

    @pytest.mark.parametrize("owner", [DeviceCommandRepository, PostgresDeviceCommandRepository])
    def test_for_update_is_keyword_only_and_defaults_to_false(self, owner):
        param = inspect.signature(getattr(owner, "find")).parameters["for_update"]
        assert param.default is False
        assert param.kind is inspect.Parameter.KEYWORD_ONLY
