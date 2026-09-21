"""Node 정본 CRUD 슬롯의 **시그니처·발행 SQL 자체**를 계약으로 재는 래칫.

거울: tests/unit/test_hub_repository_contract.py · tests/unit/test_aircon_repository_contract.py.

Node 에만 있는 항목이 하나 있고 그게 이 파일의 존재 이유다 — **경계 술어가 읽는 문장이
아니라 쓰는 문장에 있는지**. 실 DB 통합 테스트는 그 둘을 구별하지 못한다: 잠그는
SELECT 와 쓰는 UPDATE 가 같은 트랜잭션·같은 술어라 한쪽만 지워도 다른 쪽이 대신 잡아
초록이 나온다. 이 레포에서 실제로 난 사고가 정확히 그 형태다(usecase 의 읽기만 술어로
고치고 저장소의 쓰기는 안 고친 채 주석에 "닫혔다"고 적었다). 그래서 여기서는 발행되는
문장을 **구조로** 본다 — 설계문서가 "주석에 '닫혔다'를 적기 전에 실제 쓰기 문장의
WHERE 를 눈으로 확인한다"고 적어 둔 것을 자동화한 것이다.
"""

from __future__ import annotations

import inspect
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError

from app.common.error import AppException, DeviceErrorCode
from app.core.adapters.outbound.persistence.repositories.postgres_node_repository import (
    PostgresNodeRepository,
)
from app.core.domain.models.device.enums.node_type import NodeType
from app.core.ports.repositories.node_repository import NodeRepository
from app.core.ports.repositories.store_scope import UNSET
from tests.conftest import FakeDeviceRepository, FakeNodeRepository, make_hub, make_node


# ---------------------------------------------------------------------------
# 발행 SQL 을 기록하는 대역
# ---------------------------------------------------------------------------


def _node_row(aircon_id: Any = None) -> dict[str, Any]:
    """기본은 **미배정** 행이다 — `claim_slot` (3)이 `Node.pair_with` 를 태우기 때문이다.

    이 기본값을 `uuid4()`(= 이미 다른 에어컨에 물린 행)로 바꾸면 `NODE_ALREADY_PAIRED` 가
    나며 빨개진다. 점유가 `UPDATE … SET aircon_id=:a` 한 문장이면 "이미 다른 에어컨에
    물렸나"를 **아무도 안 묻기** 때문에 그 자리가 조용히 통과한다.
    """
    now = datetime.now(timezone.utc)
    return {
        "id": uuid4(),
        "aircon_id": aircon_id,
        "hub_id": uuid4(),
        "name": None,
        "mac_address": "AA:BB:CC:DD:EE:01",
        "node_type": "SENSOR_NODE",
        "firmware_version": "1.0.0",
        "install_location": None,
        "install_note": None,
        "setpoint_offset": 0.0,
        "status": "ONLINE",
        "last_seen_at": now,
        "created_at": now,
        "updated_at": now,
    }


class _Result:
    def __init__(self, rows):
        self.rows = rows

    @property
    def rowcount(self):
        # 다건 UPDATE 의 반환 자리(`unpair_all`). 대본이 준 행 수가 곧 rowcount 다.
        return len(self.rows)

    def mappings(self):
        return self

    def all(self):
        return self.rows

    def first(self):
        return self.rows[0] if self.rows else None

    def one_or_none(self):
        return self.rows[0] if self.rows else None


class _RecordingSession:
    """발행된 statement 를 순서대로 모으고, 미리 정한 행을 돌려주는 Session 대역."""

    def __init__(self, script, raise_on: int | None = None):
        self.script = list(script)
        self.statements: list[Any] = []
        self._raise_on = raise_on

    def execute(self, statement, params=None):
        self.statements.append(statement)
        index = len(self.statements) - 1
        if self._raise_on is not None and index == self._raise_on:
            raise IntegrityError(
                "stmt",
                {},
                Exception('duplicate key value violates unique constraint "uq_nodes_active_aircon_type"'),
            )
        return _Result(self.script[index] if index < len(self.script) else [])

    def commit(self):
        return None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return None


class _SessionFactory:
    def __init__(self, session):
        self._session = session

    def __call__(self):
        return self._session


def _sql(statement) -> str:
    return str(statement.compile(dialect=postgresql.dialect()))


# `claim_slot` 이 발행하는 다섯 문장의 대본. **순서가 계약이다** — 이 목록이 곧
# 락 순서(`aircons → hubs → nodes`)의 기계 판독 가능한 사본이다:
#   0 aircons 행 락(SELECT aircons.id … FOR KEY SHARE)
#   1 경계 + hubs 락(SELECT node_type … FOR SHARE OF hubs)
#   2 선점자 축출(UPDATE nodes)
#   3 대상 노드 락(SELECT … FOR UPDATE)
#   4 점유(UPDATE nodes … RETURNING)
# 3번은 (3)이 엔티티에 판정을 묻기 위한 락이고, 0번이 없으면 이 원자가 nodes 를 먼저
# 잡고 aircons 를 나중에(점유 UPDATE 의 FK) 잡아 `AirconRepository.delete` 와 AB-BA 다.
_CLAIM_SLOT_SCRIPT: list[list[Any]] = [
    [{"id": uuid4()}],
    [{"node_type": "SENSOR_NODE"}],
    [],
    [_node_row()],
    [_node_row()],
]


def _claim_slot_statements(*, raise_on: int | None = None) -> list[Any]:
    session = _RecordingSession(_CLAIM_SLOT_SCRIPT, raise_on=raise_on)
    repo = PostgresNodeRepository(_SessionFactory(session))
    try:
        repo.claim_slot(aircon_id=uuid4(), node_id=uuid4(), now=datetime.now(timezone.utc))
    except AppException:
        pass
    return session.statements


class TestTheBoundaryIsInTheWritingStatement:
    """페어링 **쓰기**의 WHERE 를 구조로 확인한다 — 읽기만 좁히고 쓰기를 놓치는 사고 방지."""

    def test_the_claiming_update_carries_the_store_predicate(self):
        """신규 점유 UPDATE 의 WHERE 에 hubs 조인 + 그 에어컨의 매장 술어가 있다.

        이게 없으면 `UPDATE nodes SET aircon_id=:a WHERE nodes.id=:n` 로 되돌아가고,
        "매장에서 떨어진 허브의 노드가 옛 매장 에어컨을 가리키는" 행이 다시 생긴다
        (조회는 전부 hubs 를 조인하므로 화면에는 안 보인다).
        """
        statements = _claim_slot_statements()
        claiming = _sql(statements[-1])

        assert claiming.startswith("UPDATE nodes"), f"마지막 문장이 점유 UPDATE 가 아니다: {claiming}"
        assert "EXISTS" in claiming, "쓰는 문장에 경계 술어(EXISTS … hubs)가 없다"
        assert "hubs.store_id" in claiming, "쓰는 문장이 허브 소속을 안 본다"
        assert "aircons.store_id" in claiming, "경계의 기준이 '그 에어컨의 매장'이 아니다"
        assert "hubs.id = nodes.hub_id" in claiming, "hubs 조인이 이 노드의 허브에 상관되지 않는다"

    def test_the_locking_select_takes_a_share_lock_on_the_hub_row(self):
        """술어만으로는 안 닫힌다 — 겹친 트랜잭션을 막는 것은 hubs 행 락이다.

        `FOR SHARE` 인 이유: 이 원자는 hubs 를 안 바꾸므로 "소속이 내 밑에서 안 바뀐다"만
        필요하다. `release` 의 `FOR UPDATE` 와 서로 막으므로 두 방향 다 닫힌다.
        """
        statements = _claim_slot_statements()
        locking = _sql(statements[1])

        assert "FOR SHARE OF hubs" in locking, "hubs 행 락이 없다 — 술어는 커밋된 옛 값만 본다"
        assert "JOIN nodes" in locking, "노드→허브 조인이 없다"

    def test_the_claiming_path_locks_the_node_row_before_deciding(self):
        """판정 앞에 **노드 행 락**이 있다 — (1)의 락은 `of=hubs` 라 노드를 안 잡는다.

        이 SELECT 가 없으면 `Node.pair_with` 가 보는 `aircon_id` 는 잠기지 않은 값이라,
        판정과 되쓰기 사이에 다른 세션의 페어링이 낄 수 있다 — 매장 축에 대해 닫아 둔
        TOCTOU 가 페어링 축에 그대로 남는다.
        """
        statements = _claim_slot_statements()
        locking_the_node = _sql(statements[3])

        assert locking_the_node.startswith("SELECT"), (
            f"네 번째 문장이 노드 락 SELECT 가 아니다: {locking_the_node}"
        )
        assert "FOR UPDATE" in locking_the_node, "노드 행을 안 잠근다 — 판정이 잠기지 않은 값을 본다"
        assert "FOR SHARE" not in locking_the_node, "노드 행은 바꿀 것이라 공유 락으로는 부족하다"
        # 경계 술어가 잠그는 SELECT 와 쓰는 UPDATE 양쪽에 있다(한쪽만 고치는 변경 방지).
        assert "EXISTS" in locking_the_node and "hubs.store_id" in locking_the_node

    def test_an_already_paired_node_is_refused_by_the_entity(self):
        """**`NODE_ALREADY_PAIRED` 가 운영 경로에서 걸린다.**

        점유가 `UPDATE … SET aircon_id=:a` 한 문장이면 이 판정을 아무도 안 묻는다 —
        판정을 하는 `validate_for_pairing` 은 락 없는 별도 트랜잭션이라 그 사이 값이
        바뀌면 그대로 덮어쓴다. `Node.pair_with` 를 태우는 줄을 지우면 여기가 빨개진다.
        """
        script = list(_CLAIM_SLOT_SCRIPT)
        # 잠근 노드가 **다른** 에어컨에 이미 물려 있다.
        script[3] = [_node_row(aircon_id=uuid4())]
        session = _RecordingSession(script)
        repo = PostgresNodeRepository(_SessionFactory(session))

        with pytest.raises(AppException) as exc:
            repo.claim_slot(aircon_id=uuid4(), node_id=uuid4(), now=datetime.now(timezone.utc))

        assert exc.value.error_code is DeviceErrorCode.NODE_ALREADY_PAIRED
        assert len(session.statements) == 4, "판정이 거절했는데 점유 UPDATE 가 발행됐다"

    def test_the_claiming_update_writes_only_what_the_entity_changed(self):
        """되쓰기가 통짜가 아니다 — `Node.pair_with` 가 건드리는 두 컬럼만 적는다.

        통짜로 넓히면 하트비트(`announce`)가 쓰는 `status`·`last_seen_at` 을 이 트랜잭션이
        읽은 시점 값으로 되감는 모양이 된다. U 슬롯과 여기가 다른 이유다.
        """
        claiming = _sql(_claim_slot_statements()[-1])
        head = claiming.split("WHERE", 1)[0]

        assert "aircon_id=" in head and "updated_at=" in head
        for rewound in ("status=", "last_seen_at=", "firmware_version=", "install_location="):
            assert rewound not in head, f"점유가 `{rewound}` 까지 되쓴다 — 하트비트 값을 되감는다"

    def test_the_eviction_excludes_the_node_being_claimed(self):
        """선점자 축출이 자기 자신을 풀지 않는다 — 같은 에어컨 재페어링은 멱등이다."""
        statements = _claim_slot_statements()
        eviction = _sql(statements[2])

        assert eviction.startswith("UPDATE nodes"), f"세 번째 문장이 축출 UPDATE 가 아니다: {eviction}"
        assert "SET aircon_id=" in eviction
        assert "nodes.id !=" in eviction, "자기 자신을 축출 대상에서 빼지 않는다"

    def test_the_slot_unique_violation_is_still_translated(self):
        """`uq_nodes_active_aircon_type` → `AIRCON_NODE_SLOT_TAKEN` 번역이 살아 있다.

        원자 흡수로 도달 경로가 "다른 세션과 겹칠 때"로 좁아졌을 뿐 사라지지 않았다.
        번역이 빠지면 그 경쟁이 무번역 500 으로 나간다(격자 G-2 가 고쳤던 그 상태).
        """
        # 터지는 자리는 **점유 UPDATE**(대본 4번)다 — 부분 유니크가 걸리는 문장이다.
        session = _RecordingSession(_CLAIM_SLOT_SCRIPT, raise_on=4)
        repo = PostgresNodeRepository(_SessionFactory(session))

        with pytest.raises(AppException) as exc:
            repo.claim_slot(aircon_id=uuid4(), node_id=uuid4(), now=datetime.now(timezone.utc))

        assert exc.value.error_code is DeviceErrorCode.AIRCON_NODE_SLOT_TAKEN

    def test_a_missing_boundary_row_is_a_refusal_not_a_silent_pass(self):
        """(1)이 0행이면 아래 문장이 **하나도** 발행되지 않는다."""
        session = _RecordingSession([[{"id": uuid4()}], []])
        repo = PostgresNodeRepository(_SessionFactory(session))

        with pytest.raises(AppException) as exc:
            repo.claim_slot(aircon_id=uuid4(), node_id=uuid4(), now=datetime.now(timezone.utc))

        assert exc.value.error_code is DeviceErrorCode.NODE_NOT_IN_STORE
        assert len(session.statements) == 2, "경계 판정 전에 쓰기가 발행됐다"

    def test_a_missing_aircon_row_is_a_refusal_before_anything_is_locked(self):
        """(0)이 0행이면 그대로 거절 — 에어컨이 없으면 어차피 경계 술어가 아무 행에도 안 맞았다.

        결과 코드는 전과 같다(`NODE_NOT_IN_STORE`). 바뀐 것은 그것이 나는 **시점**이다.
        """
        session = _RecordingSession([[]])
        repo = PostgresNodeRepository(_SessionFactory(session))

        with pytest.raises(AppException) as exc:
            repo.claim_slot(aircon_id=uuid4(), node_id=uuid4(), now=datetime.now(timezone.utc))

        assert exc.value.error_code is DeviceErrorCode.NODE_NOT_IN_STORE
        assert len(session.statements) == 1, "에어컨 락이 0행인데 아래 문장이 발행됐다"


class TestTheLockOrderIsAircronsThenHubsThenNodes:
    """NOTE AB-BA 교착 방지 — `aircons → hubs → nodes` 순서를 **구조로** 못박는다.

    실 DB 그물(`tests/integration/test_postgres_device_repositories_db.py` 의
    `::test_pairing_and_delete_do_not_deadlock_on_aircons_and_nodes`)은 결과를 재지만,
    거기 재려면 슬롯 **안**에서 상대를 깨우는 seam 이 필요하다 — 교착은 두 트랜잭션이
    서로를 기다리는 찰나에만 성립해서 그냥 돌리면 대개 초록이다. 여기서는 발행 순서를
    직접 본다: 두 그물이 같은 계약의 두 면이다.

    반대편(`AirconRepository.delete` = aircons → nodes)의 순서는
    `tests/unit/test_aircon_repository_contract.py` 와 위 통합 그물이 붙든다.
    """

    def test_the_aircon_row_is_locked_before_any_node_statement(self):
        """첫 문장이 aircons 행 락이고, 그 앞에 nodes 를 만지는 문장이 없다.

        이 순서가 뒤집히면(= 점유 UPDATE 의 FK 가 aircons 락을 처음 잡으면)
        `AirconRepository.delete`(aircons → nodes)와 정확히 AB-BA 가 된다.
        """
        statements = _claim_slot_statements()
        first = _sql(statements[0])

        assert first.startswith("SELECT"), f"첫 문장이 락 SELECT 가 아니다: {first}"
        assert "FROM aircons" in first, "첫 문장이 aircons 를 잡지 않는다"
        assert "FOR KEY SHARE" in first, (
            "aircons 행을 안 잠근다 — 점유 UPDATE 의 FK 가 나중에 잡으면 순서가 뒤집힌다"
        )
        assert "nodes" not in first, "첫 문장이 nodes 를 함께 만진다 — 순서 판정이 흐려진다"

    def test_no_node_statement_precedes_the_aircon_lock(self):
        """nodes 를 만지는 첫 문장의 위치가 aircons 락보다 뒤다."""
        sqls = [_sql(statement) for statement in _claim_slot_statements()]
        first_aircon_lock = next(i for i, sql in enumerate(sqls) if "FOR KEY SHARE" in sql)
        first_node_touch = next(i for i, sql in enumerate(sqls) if "nodes" in sql)

        assert first_aircon_lock < first_node_touch, f"nodes 를 먼저 만진다 — AB-BA 다. 발행 순서: {sqls}"


class TestUnpairAllOnlyCountsWhatItUnpaired:
    """반환값이 wire 계약이다 — 라우터가 `{"unpaired_nodes": n}` 으로 그대로 내보낸다."""

    def test_the_statement_carries_the_is_not_null_predicate(self):
        """술어가 빠지면 rowcount 가 "푼 수"가 아니라 "허브의 노드 수"가 된다.

        실 DB 짝은 `tests/integration/test_postgres_device_repositories_db.py` 의
        `test_unpair_all_returns_only_the_nodes_it_actually_unpaired` 다 — 여기서는
        **문장의 구조**를, 그쪽에서는 **숫자**를 잰다.
        """
        session = _RecordingSession([[]])
        repo = PostgresNodeRepository(_SessionFactory(session))

        repo.unpair_all(hub_id=uuid4())

        statement = _sql(session.statements[0])
        assert statement.startswith("UPDATE nodes"), f"한 문장 UPDATE 가 아니다: {statement}"
        assert "nodes.aircon_id IS NOT NULL" in statement, (
            "이미 풀려 있던 노드까지 세어 응답 숫자가 조용히 틀려진다"
        )
        assert "nodes.hub_id" in statement, "허브 술어가 없다 — 매장 전체를 푼다"

    def test_it_does_not_lock_or_scope_by_store(self):
        """경계·락은 부르는 쪽(허브 U)이 이미 걸었다 — 여기서 또 걸면 순서가 뒤집힌다.

        `FOR UPDATE` 가 여기 붙으면 nodes 를 hubs 보다 먼저 잠그는 경로가 생기고,
        `claim_slot`(hubs → nodes)과 맞물려 데드락이 난다.
        """
        session = _RecordingSession([[]])
        repo = PostgresNodeRepository(_SessionFactory(session))

        repo.unpair_all(hub_id=uuid4())

        assert len(session.statements) == 1, "한 문장이 아니다 — 잠그는 SELECT 가 늘었다"
        assert "store_id" not in _sql(session.statements[0])

    def test_the_slot_takes_its_hub_by_keyword(self):
        params = inspect.signature(getattr(NodeRepository, "unpair_all")).parameters
        assert params["hub_id"].kind is inspect.Parameter.KEYWORD_ONLY
        assert params["hub_id"].default is inspect.Parameter.empty


class TestTheSingleRowReadsCanBeTakenForUpdate:
    """R 단건 슬롯의 `for_update` — 켰을 때 **실제로 `FOR UPDATE` 가 나가는가**.

    기본값이 `False` 라 호출부 계약은 안 바뀐다. 켜는 자리는 오늘 없고, 이 슬롯들은
    주변 `UnitOfWork` 세션에 합류하지 않아 락이 슬롯 밖으로 못 넘어간다 — 그 계약은
    포트 `find` docstring 이 진다. 여기서 재는 것은 **인자가 문장에 도달하는가** 하나다.
    """

    def _statement(self, slot: str, **kwargs) -> str:
        session = _RecordingSession([[_node_row()]])
        repo = PostgresNodeRepository(_SessionFactory(session))
        getattr(repo, slot)(**kwargs)
        return _sql(session.statements[0])

    def test_find_does_not_lock_by_default(self):
        assert "FOR UPDATE" not in self._statement("find", node_id=uuid4())

    def test_find_locks_when_asked(self):
        assert "FOR UPDATE" in self._statement("find", node_id=uuid4(), for_update=True)

    def test_find_by_does_not_lock_by_default(self):
        assert "FOR UPDATE" not in self._statement("find_by", mac_address="AA:BB:CC:DD:EE:01")

    def test_find_by_locks_when_asked(self):
        assert "FOR UPDATE" in self._statement("find_by", mac_address="AA:BB:CC:DD:EE:01", for_update=True)

    @pytest.mark.parametrize("owner", [NodeRepository, PostgresNodeRepository, FakeNodeRepository])
    @pytest.mark.parametrize("slot", ["find", "find_by"])
    def test_the_argument_is_keyword_only_and_defaults_to_false(self, owner, slot):
        """기본값이 뒤집히면 읽고 끝낼 자리까지 커밋 시점 락을 쥔다."""
        param = inspect.signature(getattr(owner, slot)).parameters["for_update"]
        assert param.default is False
        assert param.kind is inspect.Parameter.KEYWORD_ONLY

    @pytest.mark.parametrize("owner", [NodeRepository, PostgresNodeRepository, FakeNodeRepository])
    def test_find_all_has_no_such_argument(self, owner):
        """목록은 표시용이고 잠글 대상이 아니다 — 단건 R 둘만 받는다."""
        assert "for_update" not in inspect.signature(getattr(owner, "find_all")).parameters


class TestSlotsWithNoOccupantAreNotDeclared:
    """점유자 0인 슬롯은 다음 사람이 집어드는 함정이다 — 선언하지 않는다."""

    @pytest.mark.parametrize("slot", ["create", "delete"])
    def test_empty_slot_is_absent(self, slot):
        assert not hasattr(NodeRepository, slot), (
            f"`{slot}` 은 이번 판에서 점유자가 0이다. 완결성을 이유로 만들지 말 것(설계문서 배치표 3). "
            "노드 행의 유일한 생성 경로는 원자 `announce` 이고, 삭제 경로는 아예 없다."
        )


class TestAdapterActuallyImplementsEverySlot:
    """Protocol 명시 상속(`class PostgresNodeRepository(NodeRepository)`)의 함정.

    포트에서 이름을 바꾸고 어댑터에서 안 바꾸면 **상속된 `...` 본문이 None 을 조용히
    반환**하며 isinstance 검사도 통과한다. 그래서 "자기 클래스가 직접 정의했나"를 잰다.
    """

    @pytest.mark.parametrize(
        "slot",
        [
            "announce",
            "claim_slot",
            "unpair_all",
            "find",
            "find_by",
            "find_all",
            "update",
            "attach",
            "delete_if_unreported",
            "list_member_macs",
        ],
    )
    def test_slot_is_defined_by_the_adapter_itself(self, slot):
        assert slot in PostgresNodeRepository.__dict__, (
            f"`{slot}` 이 포트에서 상속만 되고 있다 — 호출하면 None 이 조용히 돌아온다"
        )

    def test_old_names_are_gone_everywhere(self):
        for stale in (
            "upsert_node",
            "find_node",
            "find_unassigned_nodes",
            # 부분 유니크라 `find_by` 후보가 아니었다 — 원자 `claim_slot` 안으로 들어갔다.
            "find_node_by_aircon_and_type",
            # 경계 술어 없는 페어링 쓰기. 되살리면 `claim_slot` 이 닫는 창이 다시 열린다.
            "update_node_aircon",
            # 부모 쪽(`AirconRepository.delete` · 허브 해제)이 흡수한 자식 정리 문장 둘.
            "clear_nodes_by_aircon",
            "clear_nodes_aircon_by_hub",
            # 2단계 정리(2026-09-21) — 폐기 미리 제외 갈래를 걷고 `list_member_macs` 로
            # 개명했다(포트 docstring NOTE). 옛 이름이 되살아나면 "폐기 제외가 SQL 에도
            # 있다"는 옛 셈법이 함께 되살아난다.
            "list_active_macs",
        ):
            assert not hasattr(NodeRepository, stale)
            assert not hasattr(PostgresNodeRepository, stale)
            assert not hasattr(FakeNodeRepository, stale)

    def test_fake_satisfies_the_port(self):
        assert isinstance(FakeNodeRepository(FakeDeviceRepository()), NodeRepository)


class TestSignaturesEncodeTheContract:
    """CI 에 정적 타입체커가 없다 — 계약을 지키는 것은 런타임 TypeError 다."""

    @pytest.mark.parametrize("owner", [NodeRepository, PostgresNodeRepository])
    def test_find_all_scope_is_keyword_only_and_has_no_default(self, owner):
        param = inspect.signature(getattr(owner, "find_all")).parameters["store_id"]
        assert param.default is inspect.Parameter.empty, (
            "find_all: store_id 에 기본값을 주면 fail-closed 가 fail-open 으로 뒤집힌다"
        )
        assert param.kind is inspect.Parameter.KEYWORD_ONLY

    def test_calling_find_all_without_a_scope_is_a_runtime_error(self):
        with pytest.raises(TypeError):
            FakeNodeRepository(FakeDeviceRepository()).find_all()

    @pytest.mark.parametrize("owner", [NodeRepository, PostgresNodeRepository])
    def test_claim_slot_puts_its_scope_first(self, owner):
        """경계가 맨 앞이다 — 근거는 `ports/repositories/store_scope.py` 의 "인자 순서" 절.

        이 슬롯의 경계는 `aircon_id` 다: 매장 술어가 그 값에서 파생되고(스칼라 서브쿼리)
        락 순서의 머리도 aircons 다. 뒤로 밀리면 그 앞에 위치 인자를 둘 수 있게 되어
        "인자가 전부 키워드 전용" 이라는 성질이 조용히 깨진다.
        """
        names = [n for n in inspect.signature(getattr(owner, "claim_slot")).parameters if n != "self"]
        assert names[0] == "aircon_id", f"claim_slot: 경계가 맨 앞이 아니다 — {names}"

    @pytest.mark.parametrize("owner", [NodeRepository, PostgresNodeRepository])
    def test_claim_slot_takes_every_argument_by_keyword(self, owner):
        """경계(`aircon_id`)가 맨 앞으로 오면서 인자가 전부 키워드 전용이 됐다.

        나란히 선 UUID 둘 중 어느 쪽이 에어컨이고 어느 쪽이 노드인지를 순서로 세지 않는다.
        """
        params = inspect.signature(getattr(owner, "claim_slot")).parameters
        for name in ("aircon_id", "node_id", "now"):
            assert params[name].kind is inspect.Parameter.KEYWORD_ONLY, (
                f"claim_slot: {name} 을 위치인자로 두면 나란히 선 UUID 둘이 뒤바뀐다"
            )
            assert params[name].default is inspect.Parameter.empty

    @pytest.mark.parametrize("owner", [NodeRepository, PostgresNodeRepository, FakeNodeRepository])
    @pytest.mark.parametrize("filter_name", ["hub_id", "aircon_id", "node_type"])
    def test_optional_filters_default_to_unset_not_none(self, owner, filter_name):
        """선택 필터의 기본값은 `UNSET`(술어 없음)이다 — `None` 은 SQL NULL 이라 뜻이 다르다.

        기본값을 `None` 으로 두면 그것이 곧 `IS NULL`(미배정 풀)이라 두 뜻이 한 값에
        겹친다 — `find_all(store_id=s)` 가 조용히 "미배정만"으로 좁아진다.
        """
        param = inspect.signature(getattr(owner, "find_all")).parameters[filter_name]
        assert param.default is UNSET, f"find_all: {filter_name} 기본값은 UNSET 이어야 한다"
        assert param.kind is inspect.Parameter.KEYWORD_ONLY

    @pytest.mark.parametrize("owner", [NodeRepository, PostgresNodeRepository, FakeNodeRepository])
    def test_find_all_takes_no_kwargs(self, owner):
        """`**filters` 는 *모양* 의 표기지 리터럴 kwargs 지시가 아니다.

        kwargs 로 받으면 `find_all(store_id=s, hub=x)` 오타가 **조용히 매장 전체**를
        돌려준다 — 경계 걸린 조회에서 그건 사고다. 명시 인자면 TypeError 로 즉사한다.
        """
        assert inspect.signature(getattr(owner, "find_all")).parameters.get("kwargs") is None
        assert not any(
            p.kind is inspect.Parameter.VAR_KEYWORD
            for p in inspect.signature(getattr(owner, "find_all")).parameters.values()
        )

    def test_a_misspelled_filter_dies_instead_of_returning_everything(self):
        with pytest.raises(TypeError):
            FakeNodeRepository(FakeDeviceRepository()).find_all(store_id=uuid4(), hub=uuid4())


class TestUnsetAndNoneAreDifferentPredicates:
    """`UNSET`(술어 없음) ≠ `None`(SQL NULL). fake 로 두 뜻을 함께 못박는다.

    실 DB 쪽 짝은 `tests/integration/test_postgres_device_repositories_db.py` 의
    `test_find_all_arms_and_find_by_mac` 이다 — 둘 다 있어야 "SQL 로도 그렇다"가 된다.
    """

    def _repo_with_one_paired_and_one_free(self):
        state = FakeDeviceRepository()
        store_id, aircon_id = uuid4(), uuid4()
        hub = make_hub(store_id=store_id)
        state.hubs[hub.id] = hub
        free = make_node(hub.id, aircon_id=None, node_type="SENSOR_NODE")
        paired = make_node(hub.id, aircon_id=aircon_id, node_type="IR_NODE", mac_address="AA:BB:CC:DD:EE:02")
        for node in (free, paired):
            state.nodes[node.id] = node
        return FakeNodeRepository(state), store_id, hub.id, aircon_id, free, paired

    def test_unset_keeps_every_node_and_none_keeps_only_the_unassigned(self):
        repo, store_id, _hub_id, _aircon_id, free, paired = self._repo_with_one_paired_and_one_free()

        assert {n.id for n in repo.find_all(store_id=store_id)} == {free.id, paired.id}
        assert [n.id for n in repo.find_all(store_id=store_id, aircon_id=None)] == [free.id]

    def test_each_opened_axis_narrows(self):
        repo, store_id, hub_id, aircon_id, free, paired = self._repo_with_one_paired_and_one_free()

        assert [n.id for n in repo.find_all(store_id=store_id, aircon_id=aircon_id)] == [paired.id]
        assert {n.id for n in repo.find_all(store_id=store_id, hub_id=hub_id)} == {free.id, paired.id}
        assert repo.find_all(store_id=store_id, hub_id=uuid4()) == []
        assert [n.id for n in repo.find_all(store_id=store_id, node_type=NodeType.IR_NODE)] == [paired.id]


class TestFakeUpdateRollsBackOnCallbackFailure:
    """콜백이 예외를 내면 저장소가 안 더러워진다 — 실 어댑터의 롤백을 fake 도 흉내낸다."""

    def test_failed_mutate_leaves_the_stored_entity_untouched(self):
        state = FakeDeviceRepository()
        repo = FakeNodeRepository(state)
        node = make_node(uuid4(), aircon_id=uuid4(), node_type="SENSOR_NODE")
        state.nodes[node.id] = node

        def _boom(n):
            n.unpair(now=n.updated_at)
            raise RuntimeError("콜백 중간 실패")

        with pytest.raises(RuntimeError):
            repo.update(node.id, _boom)

        assert state.nodes[node.id].aircon_id == node.aircon_id
