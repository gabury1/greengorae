"""`StoreRepository` 정본 슬롯의 **시그니처 자체**를 계약으로 재는 래칫.

CI 에 정적 타입체커가 없다(dev 의존성 = pytest·pytest-asyncio·import-linter·ruff).
그래서 포트에 적힌 타입은 문서일 뿐이고, 계약을 실제로 강제하는 것은 여기 적힌 단언들이다.

거울: tests/unit/test_hub_repository_contract.py · tests/unit/test_aircon_repository_contract.py.
Store 에만 있는 항목이 둘 — **매장 경계 인자가 없다**는 것(03 규칙 4)과, R 정본이
`for_update` 로 락 여부를 받는다는 것이다.

NOTE 여기서 재는 것은 **인자가 SQL 까지 닿는가**의 정적 절반뿐이다. 실제로 `FOR UPDATE`
가 발행되는지는 실 DB 가 필요해
`tests/integration/test_work_order_repository_db.py::test_w19b_the_promotion_read_locks_the_store_row`
가 잰다. 둘 중 하나만 있으면 "포트는 인자를 받는데 구현이 무시한다"가 초록으로 지나간다.
"""

import inspect

import pytest

from app.core.adapters.outbound.persistence.repositories.postgres_store_repository import (
    PostgresStoreRepository,
)
from app.core.ports.repositories.store_repository import StoreRepository

_OWNERS = [StoreRepository, PostgresStoreRepository]


class TestLockingIsAskedForExplicitly:
    """R 정본은 `for_update` 로 락 여부를 받는다 — 켜는 것은 호출부 판단이다."""

    @pytest.mark.parametrize("owner", _OWNERS)
    def test_find_takes_for_update_as_a_keyword_with_a_false_default(self, owner):
        """기본값이 `False` 라 켜지 않는 호출부의 계약이 안 바뀐다.

        키워드 전용인 이유는 `find(store_id, True)` 가 읽는 사람에게 아무 뜻도 안 주기
        때문이다 — 락은 눈에 보이는 자리에서 켜져야 한다.
        """
        param = inspect.signature(owner.find).parameters["for_update"]
        assert param.default is False, "기본값이 True 면 읽기만 하는 호출부가 전부 행을 잠근다"
        assert param.kind is inspect.Parameter.KEYWORD_ONLY, (
            "위치인자로 두면 `find(store_id, True)` 가 되어 락이 읽는 눈에 안 보인다"
        )

    def test_the_adapter_wires_for_update_into_the_statement(self):
        """포트가 인자를 받고 구현이 무시하는 갈림을 막는다.

        `if for_update:` 가지를 지우거나 `.with_for_update()` 를 빠뜨려도 시그니처 단언은
        그대로 초록이다. 여기서는 구현 본문이 그 둘을 실제로 들고 있는지를 본다.
        """
        source = inspect.getsource(PostgresStoreRepository.find)

        assert "if for_update:" in source, "인자를 받고도 아무 데도 안 쓴다"
        assert "with_for_update()" in source, "락 인자가 SQL 까지 안 닿는다"

    def test_the_update_slot_locks_unconditionally(self):
        """U 는 인자로 락을 고르지 않는다 — 잠그고 복원하고 되쓰는 것이 한 원자다.

        `for_update` 를 U 에 다는 순간 "안 잠그고 read-modify-write" 라는 선택지가
        생기고, 그 선택지는 통짜 UPDATE 와 함께 갱신 유실이 된다.
        """
        assert "for_update" not in inspect.signature(StoreRepository.update).parameters
        assert "with_for_update()" in inspect.getsource(PostgresStoreRepository.update)


class TestTheListSlotHasNoLockAxis:
    """`find_all` 에는 `for_update` 를 안 판다 — 목록 전체를 미리 잠그는 요구가 없다.

    고칠 자리는 단건 `find` 가 이미 `for_update` 로 연다. 목록이 같은 인자를 받으면 그
    술어(`status`)에 걸리는 매장 전부를 한 호출로 커밋까지 묶는 셈이라, 점유자 없이 계약만
    넓히는 함정이다(포트 docstring 의 NOTE).
    """

    @pytest.mark.parametrize("owner", _OWNERS)
    def test_find_all_does_not_open_a_lock_axis(self, owner):
        assert "for_update" not in inspect.signature(owner.find_all).parameters


class TestStoreIsNotBoundToAStoreScope:
    """매장 자신은 매장 경계에 안 매달린다(03 규칙 4).

    다른 저장소의 `find_all` 은 `store_id` 를 경계로 받지만 여기 두면 *이 엔티티에 매장
    경계가 있다*는 거짓 신호가 된다.
    """

    @pytest.mark.parametrize("owner", _OWNERS)
    def test_find_all_has_no_scope_parameter(self, owner):
        assert "store_id" not in inspect.signature(owner.find_all).parameters

    @pytest.mark.parametrize("owner", _OWNERS)
    def test_find_all_filter_defaults_to_unset_not_none(self, owner):
        """`None` 을 기본값으로 쓰면 그 자리가 SQL NULL 과 겸해져 조용히 틀린다."""
        from app.core.ports.repositories.store_scope import UNSET

        assert inspect.signature(owner.find_all).parameters["status"].default is UNSET


class TestSlotsWithNoOccupantAreNotDeclared:
    """점유자 0인 슬롯은 다음 사람이 집어드는 함정이다 — 선언하지 않는다."""

    @pytest.mark.parametrize("slot", ["find_by", "delete"])
    def test_empty_slot_is_absent(self, slot):
        assert not hasattr(StoreRepository, slot), (
            f"`{slot}` 은 점유자가 0이다. `find_by` 는 걸 자연키가 없고(실 DB 인덱스가 "
            "`pk_stores (id)` 하나뿐이다), 매장은 지우지 않는다 — 보관이 그 전이다."
        )


class TestAdapterActuallyImplementsEverySlot:
    """Protocol 명시 상속(`class PostgresStoreRepository(StoreRepository)`)의 함정.

    포트에서 이름을 바꾸고 어댑터에서 안 바꾸면 **상속된 `...` 본문이 None 을 조용히
    반환**하며 isinstance 검사도 통과한다. 그래서 "자기 클래스가 직접 정의했나"를 잰다.
    """

    @pytest.mark.parametrize("slot", ["create", "find", "find_all", "update"])
    def test_slot_is_defined_by_the_adapter_itself(self, slot):
        assert slot in PostgresStoreRepository.__dict__, (
            f"`{slot}` 이 포트에서 상속만 되고 있다 — 호출하면 None 이 조용히 돌아온다"
        )
