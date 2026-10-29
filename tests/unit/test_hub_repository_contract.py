"""Hub 정본 CRUD 슬롯의 **시그니처 자체**를 계약으로 재는 래칫.

CI 에 정적 타입체커가 없다(dev 의존성 = pytest·pytest-asyncio·import-linter·ruff).
그래서 `store_id: UUID | AnyStore` 는 문서일 뿐이고, fail-open 을 실제로 막는 것은
**키워드 전용 + 기본값 부재 → 런타임 TypeError** 다.

거울: tests/unit/test_aircon_repository_contract.py.
Hub 에만 있는 항목이 둘 — `find_by` 슬롯과, `find_all`/`update` 가 지는
`None`(= `store_id IS NULL`) arm 이다.

R 정본의 `for_update` 도 여기서 잰다 — 인자를 받고도 구현이 무시하면 계약이 문서에만
산다. 재는 것은 발행 SQL 이다(맨 아래 클래스).
"""

import inspect
from uuid import uuid4

import pytest

from app.core.adapters.outbound.persistence.repositories.postgres_hub_repository import PostgresHubRepository
from app.core.adapters.outbound.persistence.write_tx import write_tx
from app.core.ports.repositories.hub_repository import HubRepository
from app.core.ports.repositories.store_scope import ANY_STORE
from tests.conftest import FakeDeviceRepository, FakeHubRepository, make_hub


def _fake() -> FakeHubRepository:
    return FakeHubRepository(FakeDeviceRepository())


class _EmptyResult:
    """행이 0인 결과 — 이 파일이 재는 것은 반환값이 아니라 발행된 SQL 이다."""

    def mappings(self) -> "_EmptyResult":
        return self

    def one_or_none(self) -> None:
        return None

    def all(self) -> list:
        return []


class _RecordingSession:
    def __init__(self, statements: list[str]):
        self.statements = statements

    def execute(self, statement, params=None) -> _EmptyResult:
        self.statements.append(" ".join(str(statement).split()))
        return _EmptyResult()

    def __enter__(self) -> "_RecordingSession":
        return self

    def __exit__(self, *exc) -> bool:
        return False


class _RecordingSessionFactory:
    """발행되는 문장만 모으는 세션 팩토리 — 실 DB 없이 SQL 문자열을 본다."""

    def __init__(self):
        self.statements: list[str] = []

    def __call__(self) -> _RecordingSession:
        return _RecordingSession(self.statements)


class TestStoreScopeIsNotFailOpen:
    """`store_id` 에 기본값을 주면 `find(id)` 가 조용히 전역 조회가 된다."""

    @pytest.mark.parametrize("owner", [HubRepository, PostgresHubRepository])
    @pytest.mark.parametrize("slot", ["find", "find_all", "update"])
    def test_scope_is_keyword_only_and_has_no_default(self, owner, slot):
        param = inspect.signature(getattr(owner, slot)).parameters["store_id"]
        assert param.default is inspect.Parameter.empty, (
            f"{slot}: store_id 에 기본값을 주면 fail-closed 가 fail-open 으로 뒤집힌다"
        )
        assert param.kind is inspect.Parameter.KEYWORD_ONLY, (
            f"{slot}: 위치인자로 두면 순서를 헷갈려 hub_id 자리에 store_id 가 들어간다"
        )

    @pytest.mark.parametrize("owner", [HubRepository, PostgresHubRepository])
    @pytest.mark.parametrize("slot", ["find", "find_all", "update"])
    def test_scope_comes_first(self, owner, slot):
        """경계가 맨 앞이다 — 근거는 `ports/repositories/store_scope.py` 의 "인자 순서" 절.

        `self` 를 뺀 첫 인자가 `store_id` 여야 한다. 뒤로 밀리면 그 앞에 위치 인자를 둘 수
        있게 되어(파이썬은 키워드 전용을 위치 인자 뒤에만 허용한다) "이 슬롯의 인자는
        전부 키워드 전용" 이라는 성질이 조용히 깨진다.
        """
        names = [n for n in inspect.signature(getattr(owner, slot)).parameters if n != "self"]
        assert names[0] == "store_id", f"{slot}: 경계가 맨 앞이 아니다 — {names}"

    @pytest.mark.parametrize("slot", ["update"])
    def test_writes_do_not_accept_any_store(self, slot):
        """쓰기에는 `AnyStore` arm 이 없다 — 경계 없는 갱신·해제를 필요로 하는 호출자가 0건이다.

        해제도 이 `update` 를 타므로 **같은 arm 부재가 해제까지 덮는다** — 파라미터
        목록을 하나만 두고 남긴 것은 쓰기 슬롯이 늘 때 여기부터 늘리라는 표시다.
        """
        annotation = inspect.signature(getattr(HubRepository, slot)).parameters["store_id"].annotation
        assert "AnyStore" not in str(annotation)

    def test_update_keeps_the_unassigned_arm(self):
        """U 의 `None` arm 은 살아 있어야 한다 — 매장 할당이 그 arm 을 탄다.

        `store_id IS NULL` 을 락 술어로 잡는 것이 "미할당인 것만 할당한다"의 구현이다.
        이 arm 이 사라지면 할당이 무경계 갱신으로 되돌아간다.
        """
        annotation = str(inspect.signature(HubRepository.update).parameters["store_id"].annotation)
        assert "None" in annotation

    def test_calling_find_without_a_scope_is_a_runtime_error(self):
        """전역 조회를 하려면 `ANY_STORE` 를 **말해야** 한다 — 생략은 못 한다."""
        with pytest.raises(TypeError):
            _fake().find(uuid4())

    def test_calling_find_all_without_a_scope_is_a_runtime_error(self):
        with pytest.raises(TypeError):
            _fake().find_all()

    def test_calling_update_without_a_scope_is_a_runtime_error(self):
        """해제 경로가 타는 슬롯이다 — 생략이 조용히 "경계 없음"이 되면 남의 매장 허브가 풀린다."""
        with pytest.raises(TypeError):
            _fake().update(uuid4(), lambda hub: None)


class TestFindAllArmsHaveDistinctMeanings:
    """`None` 은 `IS NULL`(미할당)이고 `ANY_STORE` 는 전역이다 — 뜻이 갈리면 조용히 틀린다."""

    def test_none_means_is_null_not_everything(self):
        repo = _fake()
        assigned = make_hub(store_id=uuid4(), mac_address="AA:BB:CC:DD:EE:01")
        unassigned = make_hub(store_id=None, mac_address="AA:BB:CC:DD:EE:02")
        repo.hubs[assigned.id] = assigned
        repo.hubs[unassigned.id] = unassigned

        assert [h.id for h in repo.find_all(store_id=None)] == [unassigned.id]
        assert {h.id for h in repo.find_all(store_id=ANY_STORE)} == {assigned.id, unassigned.id}


class TestSlotsWithNoOccupantAreNotDeclared:
    """점유자 0인 슬롯은 다음 사람이 집어드는 함정이다 — 선언하지 않는다."""

    @pytest.mark.parametrize("slot", ["create", "delete"])
    def test_empty_slot_is_absent(self, slot):
        assert not hasattr(HubRepository, slot), (
            f"`{slot}` 은 이번 판에서 점유자가 0이다. 완결성을 이유로 만들지 말 것(설계문서 배치표 2). "
            "허브 행의 유일한 생성 경로는 원자 `announce` 이고, 삭제 경로는 아예 없다."
        )


class TestAdapterActuallyImplementsEverySlot:
    """Protocol 명시 상속(`class PostgresHubRepository(HubRepository)`)의 함정.

    포트에서 이름을 바꾸고 어댑터에서 안 바꾸면 **상속된 `...` 본문이 None 을 조용히
    반환**하며 isinstance 검사도 통과한다. 그래서 "자기 클래스가 직접 정의했나"를 잰다.
    """

    @pytest.mark.parametrize(
        "slot",
        [
            "announce",
            "announce_many",
            "find",
            "find_by",
            "find_all",
            "update",
            "record_whitelist_report",
            "get_whitelist_report",
            "next_whitelist_revision",
        ],
    )
    def test_slot_is_defined_by_the_adapter_itself(self, slot):
        assert slot in PostgresHubRepository.__dict__, (
            f"`{slot}` 이 포트에서 상속만 되고 있다 — 호출하면 None 이 조용히 돌아온다"
        )

    def test_old_names_are_gone_everywhere(self):
        for stale in (
            "upsert_hub",
            "find_hub",
            "find_hub_by_mac",
            "find_hub_by_id",
            "find_hubs_by_store",
            "find_unregistered_hubs",
            # 살아 있으면 매장 술어 없는 해제 경로가 산다.
            "update_hub_store",
            "update_hub_name",
            # 살아 있으면 해제가 두 벌이 되고, 이쪽 벌은 `Hub.release_from_store` 를
            # 안 태운다 — 같은 규칙이 어댑터 SQL 에 따로 사는 상태가 된다.
            "release",
        ):
            assert not hasattr(HubRepository, stale)
            assert not hasattr(PostgresHubRepository, stale)
            assert not hasattr(FakeHubRepository, stale)

    def test_child_unpair_statement_is_owned_by_the_node_port(self):
        """허브 밑 노드 해제는 `NodeRepository.unpair_all` 한 자리다.

        `clear_nodes_aircon_by_hub` 가 살아 있으면 "허브 노드 해제"가 두 벌이 되고,
        그중 하나는 hubs 소속 해제와 다른 트랜잭션이라 그 사이가 창이 된다.
        """
        from app.core.adapters.outbound.persistence.repositories.postgres_node_repository import (
            PostgresNodeRepository,
        )
        from app.core.ports.repositories.node_repository import NodeRepository

        assert not hasattr(NodeRepository, "clear_nodes_aircon_by_hub")
        assert not hasattr(PostgresNodeRepository, "clear_nodes_aircon_by_hub")
        assert "unpair_all" in PostgresNodeRepository.__dict__, (
            "허브 밑 노드를 푸는 문장이 어디에도 없다 — 해제가 자식을 남긴다"
        )
        # 허브 저장소는 nodes 를 **쓰지 않는다**. 쓰기가 들어오면 트랜잭션이 어댑터
        # 안으로 내려간 것이고, 그때 이 단언이 먼저 빨개진다.
        hub_adapter_source = inspect.getsource(PostgresHubRepository)
        assert "update(nodes)" not in hub_adapter_source, (
            "허브 어댑터가 nodes 를 다시 쓰고 있다 — 조율이 `HubService` 에서 내려왔다"
        )

    def test_fake_satisfies_the_port(self):
        assert isinstance(_fake(), HubRepository)


class TestFakeUpdateRollsBackOnCallbackFailure:
    """콜백이 예외를 내면 저장소가 안 더러워진다 — 실 어댑터의 롤백을 fake 도 흉내낸다."""

    def test_failed_mutate_leaves_the_stored_entity_untouched(self):
        repo = _fake()
        store_id = uuid4()
        hub = make_hub(store_id=store_id, name="옛 이름")
        repo.hubs[hub.id] = hub

        def _boom(h):
            h.rename("바뀐이름", now=h.updated_at)
            raise RuntimeError("콜백 중간 실패")

        with pytest.raises(RuntimeError):
            repo.update(store_id=store_id, hub_id=hub.id, mutate=_boom)

        assert repo.hubs[hub.id].name == "옛 이름"


class TestForUpdateIsAnArgumentAndReachesTheSql:
    """R 정본의 `for_update` — 인자를 받고도 구현이 무시하면 계약이 문서에만 산다.

    `store_id` 쪽 래칫과 방향이 반대다: 저쪽은 "기본값을 주지 마라"를 재고, 여기는
    "기본값이 `False` 여야 한다"를 잰다. 기본값이 `True` 로 뒤집히면 읽고 끝낼 자리가
    전부 행을 커밋까지 쥔다.
    """

    @pytest.mark.parametrize("owner", [HubRepository, PostgresHubRepository, FakeHubRepository])
    @pytest.mark.parametrize("slot", ["find", "find_by"])
    def test_for_update_is_keyword_only_and_defaults_to_false(self, owner, slot):
        param = inspect.signature(getattr(owner, slot)).parameters["for_update"]
        assert param.kind is inspect.Parameter.KEYWORD_ONLY, f"{slot}: 위치인자로 두면 키 자리와 섞인다"
        assert param.default is False, f"{slot}: 기본값이 `False` 가 아니면 읽고 끝낼 호출까지 행을 잠근다"

    @pytest.mark.parametrize("slot", ["find", "find_by"])
    def test_the_argument_is_not_a_key(self, slot):
        """`for_update` 는 **읽는 방식**이지 키가 아니다 — bool 이어야 한다.

        `find_by` 쪽은 같은 성질을 `tests/unit/test_orm_conventions.py` 의
        `_FIND_BY_MODIFIERS` 가 스키마와 맞대며 잰다(키 집합에서 빼 주는 조건).
        """
        annotation = inspect.signature(getattr(HubRepository, slot)).parameters["for_update"].annotation
        assert "bool" in str(annotation)

    def test_find_emits_for_update_only_when_asked(self):
        factory = _RecordingSessionFactory()
        repo = PostgresHubRepository(factory)

        repo.find(store_id=ANY_STORE, hub_id=uuid4())
        assert "FOR UPDATE" not in factory.statements[0], "안 물었는데 잠갔다"

        factory.statements.clear()
        repo.find(store_id=ANY_STORE, hub_id=uuid4(), for_update=True)
        assert "FOR UPDATE" in factory.statements[0], (
            "포트가 `for_update` 를 받는데 SELECT 에 안 붙는다 — 계약이 문서에만 산다"
        )

    def test_find_by_emits_for_update_only_when_asked(self):
        factory = _RecordingSessionFactory()
        repo = PostgresHubRepository(factory)

        repo.find_by(mac_address="AA:BB:CC:DD:EE:01")
        assert "FOR UPDATE" not in factory.statements[0], "안 물었는데 잠갔다"

        factory.statements.clear()
        repo.find_by(mac_address="AA:BB:CC:DD:EE:01", for_update=True)
        assert "FOR UPDATE" in factory.statements[0], (
            "포트가 `for_update` 를 받는데 SELECT 에 안 붙는다 — 계약이 문서에만 산다"
        )

    def test_find_all_does_not_take_the_argument(self):
        """목록 슬롯에는 없다 — 잠글 대상이 한 행이 아니라 술어에 걸리는 전부다.

        `store_id=None` arm 을 켜면 미등록 허브 **전체**를 커밋까지 쥔다. 그리고 이
        슬롯의 결과는 표시 투영이라 되쓰이지 않아 "고칠 셈으로 읽는다"가 성립하지 않는다.
        """
        assert "for_update" not in inspect.signature(HubRepository.find_all).parameters
        assert "for_update" not in inspect.signature(PostgresHubRepository.find_all).parameters


class TestFindByJoinsTheAmbientTransaction:
    """`find_by` 는 열린 쓰기 경계가 있으면 그 세션으로 읽는다 — 자기 세션을 따로 열지 않는다."""

    def test_find_by_reuses_the_open_write_session(self):
        opened: list = []

        class _Session(_RecordingSession):
            def commit(self) -> None:
                return None

        def factory():
            session = _Session([])
            opened.append(session)
            return session

        repo = PostgresHubRepository(factory)
        with write_tx(factory) as session:
            repo.find_by(mac_address="AA:BB:CC:DD:EE:01")
            assert opened == [session], "find_by 가 주변 트랜잭션 밖에서 자기 세션을 열었다"
