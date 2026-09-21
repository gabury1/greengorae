"""Device 정본 CRUD 슬롯의 **시그니처 자체**와 발행 SQL 을 계약으로 재는 래칫.

CI 에 정적 타입체커가 없다(dev 의존성 = pytest·pytest-asyncio·import-linter·ruff).
그래서 `mac_address: MacAddress` 는 문서일 뿐이고, 계약을 실제로 지키는 것은
**키워드 전용 + 기본값 부재 → 런타임 TypeError** 와, 아래 `_RecordingSessionFactory` 가
읽어내는 **발행된 SQL** 이다.

거울: tests/unit/test_hub_repository_contract.py.
Device 에만 있는 항목이 넷이다.

- **매장 경계 인자가 아예 없다.** 다른 계약 파일이 재는 `store_id` 3어휘가 여기선 재는
  대상 자체가 없고, 반대로 *생기면* 안 된다 — 그것을 여기서 잰다(래칫이 뒤집힌 자리).
- **PK 가 자연키다.** R·U·D 가 `UUID` 가 아니라 `MacAddress` 값객체를 받는다.
- **`find` 와 `find_by` 가 다른 키를 진다.** PK 는 `find`, `uq_devices_serial_no` 는
  `find_by` — 허브·노드에서 MAC 이 `find_by` 자리인 것과 갈린다.
- **R 이 주변 트랜잭션에 합류한다.** `read_tx()` 를 써서 `for_update` 가 실효를 갖는
  어댑터 중 하나이고, 여기는 R **전부**가 그렇다(존 어댑터는 잠그는 갈래만 합류한다).
  그 사실을 세션 동일성으로 잰다(맨 아래 클래스).
"""

import inspect

import pytest

from app.common.error import AppException, DeviceErrorCode
from app.core.adapters.outbound.persistence.repositories.postgres_device_repository import (
    PostgresDeviceRepository,
)
from app.core.adapters.outbound.persistence.write_tx import write_tx
from app.core.domain.models.device.values.mac_address import MacAddress
from app.core.ports.repositories.device_repository import DeviceRepository


MAC = MacAddress(value="AA:BB:CC:DD:EE:01")


class _Result:
    """행이 0인 결과 — 이 파일이 재는 것은 반환값이 아니라 발행된 SQL 이다."""

    rowcount = 0

    def mappings(self) -> "_Result":
        return self

    def one_or_none(self) -> None:
        return None

    def scalar_one_or_none(self) -> None:
        return None

    def first(self) -> None:
        return None

    def all(self) -> list:
        return []


class _RecordingSession:
    """실행하지 않고 받아 적기만 하는 세션 — 문장 문자열과 컴파일 결과를 함께 남긴다."""

    def __init__(self, statements: list[str], compiled: list) -> None:
        self.statements = statements
        self.compiled = compiled

    def execute(self, statement, params=None) -> _Result:
        self.statements.append(" ".join(str(statement).split()))
        # 바인딩된 **값**은 문장 문자열에 안 남는다(`:mac_address_1`). 값객체를 그대로
        # 넘기는 회귀는 그 자리에서만 보이므로 컴파일 결과를 따로 들고 있는다.
        self.compiled.append(statement.compile())
        return _Result()

    def commit(self) -> None:
        pass

    def rollback(self) -> None:
        pass

    def __enter__(self) -> "_RecordingSession":
        return self

    def __exit__(self, *exc) -> bool:
        return False


class _RecordingSessionFactory:
    """발행되는 문장만 모으는 세션 팩토리 — 실 DB 없이 SQL 문자열을 본다."""

    def __init__(self):
        self.statements: list[str] = []
        self.compiled: list = []
        self.opened: list[_RecordingSession] = []

    def __call__(self) -> _RecordingSession:
        session = _RecordingSession(self.statements, self.compiled)
        self.opened.append(session)
        return session


def _repo() -> tuple[PostgresDeviceRepository, _RecordingSessionFactory]:
    factory = _RecordingSessionFactory()
    return PostgresDeviceRepository(factory), factory


_ALL_SLOTS = ["create", "find", "find_by", "find_all", "update", "delete"]


class TestSlotSetIsExactlyTheContract:
    """포트 슬롯 집합 == 어댑터 공개 메서드 집합(**등식**).

    `tests/unit/test_container_port_placement.py` 가 같은 등식을 재지만 그쪽 사정거리는
    장치 포트 셋(aircon·hub·node)이라 이 포트는 그물 밖이다. 등식이 없으면 어댑터에
    편의 메서드가 공개로 하나 늘어도 아무도 안 잡고, 그 순간 "포트가 계약의 전부"라는
    성질이 조용히 깨진다.
    """

    def test_port_declares_exactly_the_six_canonical_slots(self):
        slots = frozenset(getattr(DeviceRepository, "__protocol_attrs__"))
        assert slots == frozenset(_ALL_SLOTS)

    def test_adapter_public_methods_equal_the_port_slots(self):
        public = frozenset(
            name
            for name in dir(PostgresDeviceRepository)
            if not name.startswith("_") and callable(getattr(PostgresDeviceRepository, name, None))
        )
        assert public == frozenset(_ALL_SLOTS), (
            f"어댑터 공개 메서드가 포트 슬롯과 다르다 — 남는 것 {sorted(public - set(_ALL_SLOTS))}, "
            f"빠진 것 {sorted(set(_ALL_SLOTS) - public)}. 내부용은 `_` 접두로 둔다"
        )

    @pytest.mark.parametrize("slot", _ALL_SLOTS)
    def test_slot_is_defined_by_the_adapter_itself(self, slot):
        """Protocol 명시 상속의 함정 — 포트에서 이름을 바꾸고 어댑터에서 안 바꾸면
        **상속된 `...` 본문이 None 을 조용히 반환**하며 isinstance 검사도 통과한다."""
        assert slot in PostgresDeviceRepository.__dict__, (
            f"`{slot}` 이 포트에서 상속만 되고 있다 — 호출하면 None 이 조용히 돌아온다"
        )

    def test_the_adapter_satisfies_the_port(self):
        repo, _ = _repo()
        assert isinstance(repo, DeviceRepository)

    def test_there_is_no_announce_slot(self):
        """대장은 기기가 만들지 않는다 — upsert 를 열면 게이트가 무의미해진다.

        허브·노드 포트의 원자 `announce` 를 관례로 베껴 오는 것이 이 판에서 가장
        그럴듯한 실수다. 그 순간 전원만 꽂으면 대장에 저장된다.
        """
        assert not hasattr(DeviceRepository, "announce")
        assert not hasattr(PostgresDeviceRepository, "announce")


class TestNoStoreScopeAnywhere:
    """매장 경계 인자가 **생기면** 빨개진다 — 래칫이 뒤집힌 자리다.

    `devices` 에 `store_id` 컬럼이 없다. 죽은 경계 인자를 "계약 통일"로 두면 *이
    엔티티에 매장 경계가 있다*는 거짓 신호가 되고, 다음 사람이 그 인자에 값을 채우려다
    없는 컬럼을 찾는다(`test_orm_conventions._STORE_UNBOUND_FIND_ALL` 의 등록과 짝).
    """

    @pytest.mark.parametrize("owner", [DeviceRepository, PostgresDeviceRepository])
    @pytest.mark.parametrize("slot", _ALL_SLOTS)
    def test_no_slot_takes_a_store_boundary(self, owner, slot):
        params = inspect.signature(getattr(owner, slot)).parameters
        assert "store_id" not in params, f"{slot}: 매장에 안 매달린 엔티티에 경계 인자가 생겼다"

    def test_find_all_takes_nothing_at_all(self):
        """전역 목록이다 — 경계도 선택 필터도 아직 없다.

        필터를 여는 것 자체는 정상이지만, 그때 기본값은 `UNSET` 이어야 한다(`None` 은
        SQL NULL 이라 뜻이 다르다). 그 규약을 재는 것은
        `test_orm_conventions.test_find_all_filters_default_to_unset_and_the_scope_does_not`
        이고, 여기서는 "오늘은 축이 하나도 안 열려 있다"만 못박는다.
        """
        for owner in (DeviceRepository, PostgresDeviceRepository):
            names = [n for n in inspect.signature(owner.find_all).parameters if n != "self"]
            assert names == [], f"find_all 에 축이 생겼다 — {names}"


class TestKeysAreKeywordOnlyNaturalKeys:
    """자연키를 위치 인자로 두면 `for_update`·`mutate` 자리와 섞인다."""

    @pytest.mark.parametrize("owner", [DeviceRepository, PostgresDeviceRepository])
    @pytest.mark.parametrize("slot", ["find", "update", "delete"])
    def test_mac_address_is_keyword_only_and_has_no_default(self, owner, slot):
        param = inspect.signature(getattr(owner, slot)).parameters["mac_address"]
        assert param.kind is inspect.Parameter.KEYWORD_ONLY, f"{slot}: 위치인자로 두면 키 자리가 섞인다"
        assert param.default is inspect.Parameter.empty, (
            f"{slot}: 키에 기본값을 주면 대상 없는 호출이 문법적으로 가능해진다"
        )

    @pytest.mark.parametrize("slot", ["find", "update", "delete"])
    def test_the_key_is_the_value_object_not_a_raw_string(self, slot):
        """표기가 흔들리면 자연키가 갈린다 — canonical 보장을 타입이 진다.

        `str` 로 열어 두면 `aabbccddee01`(MQTT 토픽 표기)이 그대로 들어와 조용히 0행이 된다.
        """
        annotation = str(
            inspect.signature(getattr(DeviceRepository, slot)).parameters["mac_address"].annotation
        )
        assert "MacAddress" in annotation

    def test_find_by_takes_the_serial_number_not_the_mac(self):
        """PK 는 `find` 가 진다 — 두 슬롯이 같은 키를 지면 한쪽이 이름만 다른 사본이 된다.

        `find_by` 의 근거는 `uq_devices_serial_no` 이고, 그 키 집합이 실제 UNIQUE 제약과
        일치하는지는 `test_orm_conventions.test_find_by_slot_keys_match_a_full_unique_constraint`
        가 스키마와 맞대며 잰다.
        """
        for owner in (DeviceRepository, PostgresDeviceRepository):
            keys = [n for n in inspect.signature(owner.find_by).parameters if n not in ("self", "for_update")]
            assert keys == ["serial_no"]

    def test_create_takes_the_entity(self):
        """C 는 스칼라가 아니라 엔티티를 받는다 — 값 조립이 저장소로 새면 규칙이 갈린다."""
        for owner in (DeviceRepository, PostgresDeviceRepository):
            names = [n for n in inspect.signature(owner.create).parameters if n != "self"]
            assert names == ["device"]

    def test_calling_find_without_the_key_is_a_runtime_error(self):
        repo, _ = _repo()
        with pytest.raises(TypeError):
            repo.find(MAC)


class TestForUpdateIsAnArgumentAndReachesTheSql:
    """R 정본의 `for_update` — 인자를 받고도 구현이 무시하면 계약이 문서에만 산다.

    키 쪽 래칫과 방향이 반대다: 저쪽은 "기본값을 주지 마라"를 재고, 여기는 "기본값이
    `False` 여야 한다"를 잰다. 기본값이 `True` 로 뒤집히면 읽고 끝낼 자리가 전부 행을
    커밋까지 쥔다.
    """

    @pytest.mark.parametrize("owner", [DeviceRepository, PostgresDeviceRepository])
    @pytest.mark.parametrize("slot", ["find", "find_by"])
    def test_for_update_is_keyword_only_and_defaults_to_false(self, owner, slot):
        param = inspect.signature(getattr(owner, slot)).parameters["for_update"]
        assert param.kind is inspect.Parameter.KEYWORD_ONLY, f"{slot}: 위치인자로 두면 키 자리와 섞인다"
        assert param.default is False, f"{slot}: 기본값이 `False` 가 아니면 읽고 끝낼 호출까지 행을 잠근다"

    @pytest.mark.parametrize("slot", ["find", "find_by"])
    def test_the_argument_is_not_a_key(self, slot):
        """`for_update` 는 **읽는 방식**이지 키가 아니다 — bool 이어야 한다.

        같은 성질을 `test_orm_conventions.py` 의 `_FIND_BY_MODIFIERS` 가 스키마와
        맞대며 잰다(키 집합에서 빼 주는 조건).
        """
        annotation = inspect.signature(getattr(DeviceRepository, slot)).parameters["for_update"].annotation
        assert "bool" in str(annotation)

    def test_find_emits_for_update_only_when_asked(self):
        repo, factory = _repo()

        repo.find(mac_address=MAC)
        assert "FOR UPDATE" not in factory.statements[0], "안 물었는데 잠갔다"

        factory.statements.clear()
        repo.find(mac_address=MAC, for_update=True)
        assert "FOR UPDATE" in factory.statements[0], (
            "포트가 `for_update` 를 받는데 SELECT 에 안 붙는다 — 계약이 문서에만 산다"
        )

    def test_find_by_emits_for_update_only_when_asked(self):
        repo, factory = _repo()

        repo.find_by(serial_no="SN-0001")
        assert "FOR UPDATE" not in factory.statements[0], "안 물었는데 잠갔다"

        factory.statements.clear()
        repo.find_by(serial_no="SN-0001", for_update=True)
        assert "FOR UPDATE" in factory.statements[0]

    def test_find_all_does_not_take_the_argument(self):
        """목록 슬롯에는 없다 — 술어가 아예 없어서, 켜면 **대장 전체**를 커밋까지 쥔다."""
        for owner in (DeviceRepository, PostgresDeviceRepository):
            assert "for_update" not in inspect.signature(owner.find_all).parameters


class TestEmittedStatementsMatchTheContract:
    """발행 SQL 이 계약대로인지 — 시그니처만으로는 안 보이는 자리들."""

    def test_the_key_is_bound_as_the_canonical_string(self):
        """값객체가 아니라 그 canonical 표기가 술어에 들어간다.

        엔티티를 그대로 바인딩하면 psycopg 가 그 타입을 모른다 — 실 DB 에서만 터지는
        실패라 여기서 문장 모양으로 먼저 잡는다.
        """
        repo, factory = _repo()
        repo.find(mac_address=MAC)
        assert "devices.mac_address = " in factory.statements[0]
        assert list(factory.compiled[0].params.values()) == ["AA:BB:CC:DD:EE:01"]

    def test_find_all_has_no_predicate_and_orders_by_created_at(self):
        repo, factory = _repo()
        repo.find_all()
        statement = factory.statements[0]
        assert "WHERE" not in statement, "전역 목록인데 술어가 붙었다"
        assert "ORDER BY devices.created_at" in statement

    def test_update_locks_before_it_writes(self):
        """(1) 락 SELECT → (4) 통짜 UPDATE 순서가 뒤집히면 판정과 갱신 사이가 창이 된다."""
        repo, factory = _repo()
        with pytest.raises(AppException) as exc:
            repo.update(mac_address=MAC, mutate=lambda device: None)
        # 락 SELECT 가 0행이라 UPDATE 까지 못 간다 — 부재는 예외로 말한다(`-> Device` 고정).
        assert exc.value.error_code is DeviceErrorCode.DEVICE_NOT_FOUND
        assert len(factory.statements) == 1
        assert factory.statements[0].startswith("SELECT")
        assert "FOR UPDATE" in factory.statements[0]

    def test_delete_does_not_touch_the_hubs_table(self):
        """`hubs` 는 안 건드린다 — 배치 중인 허브를 조용히 지우면 "배치 있으면 409" 를
        저장소가 뚫는다. (뗀 노드 정리는 `nodes` 를 직접 보므로 별도 테스트가 잰다.)
        """
        repo, factory = _repo()
        with pytest.raises(AppException) as exc:
            repo.delete(mac_address=MAC)
        assert exc.value.error_code is DeviceErrorCode.DEVICE_NOT_FOUND
        joined = " ".join(factory.statements)
        assert "hubs" not in joined

    def test_delete_locks_devices_then_nodes_before_deleting_the_device(self):
        """devices 를 먼저 잠그고, 그 MAC 의 뗀 노드 존재를 다시 SELECT 로 확인한
        뒤에야 devices 를 지운다 — `NodePlacementService.attach` 와 같은 순서
        (devices → nodes)라야 반대 순서와 AB-BA 로 안 물린다.

        `_repo()` 의 공용 `_Result` 는 모든 SELECT 를 "행 없음"으로 접어 devices 락에서
        바로 DEVICE_NOT_FOUND 로 끝나 버리므로(뒤 문장이 하나도 안 나간다), 이
        테스트만 devices 락이 행을 찾은 것으로 만드는 전용 대역을 쓴다 — 재는 것은
        판정 결과가 아니라 **문장이 나가는 순서**다.
        """

        class _FoundThenEmptyResult:
            rowcount = 0

            def __init__(self, *, devices_found: bool):
                self._devices_found = devices_found

            def mappings(self) -> "_FoundThenEmptyResult":
                return self

            def one_or_none(self):
                return None

            def scalar_one_or_none(self):
                return MAC.value if self._devices_found else None

            def first(self):
                return None

            def all(self) -> list:
                return []

        class _Session:
            def __init__(self, statements: list[str]) -> None:
                self.statements = statements

            def execute(self, statement, params=None):
                text = " ".join(str(statement).split())
                self.statements.append(text)
                return _FoundThenEmptyResult(devices_found=text.startswith("SELECT devices.mac_address"))

            def commit(self) -> None:
                pass

            def rollback(self) -> None:
                pass

            def __enter__(self) -> "_Session":
                return self

            def __exit__(self, *exc) -> bool:
                return False

        class _Factory:
            def __init__(self) -> None:
                self.statements: list[str] = []

            def __call__(self) -> _Session:
                return _Session(self.statements)

        factory = _Factory()
        repo = PostgresDeviceRepository(factory)

        with pytest.raises(AppException) as exc:
            repo.delete(mac_address=MAC)

        # devices 락은 행을 찾았고(위 대역), 그다음 nodes 재확인도 0행이라 뗀 노드가
        # 아니다(멀쩡한 배치도 아니다) — 그대로 devices DELETE 로 가서 0행이라 NOT_FOUND.
        assert exc.value.error_code is DeviceErrorCode.DEVICE_NOT_FOUND
        assert len(factory.statements) == 3
        assert factory.statements[0].startswith("SELECT devices.mac_address")
        assert "FOR UPDATE" in factory.statements[0]
        assert factory.statements[1].startswith("SELECT")
        assert "nodes" in factory.statements[1]
        assert factory.statements[2].startswith("DELETE FROM devices")


class TestReadsJoinTheAmbientTransaction:
    """R 슬롯이 `read_tx()` 로 주변 경계에 합류한다 — 이 어댑터는 슬롯 전부가 그렇다.

    허브·노드·에어컨은 읽기에 자기 세션을 열어서, 그 세션이 닫히며 락이 풀린다 →
    `for_update=True` 가 오늘 아무것도 안 잠근다(그 포트들의 NOTE). 존 어댑터는 그
    중간이다 — **잠그는 갈래만** 합류한다(`PostgresZoneRepository.find(for_update=True)`).
    여기서 그 선택을
    되돌리면(=`session_factory()` 직접 열기) 용도 전환의 판정이 남의 트랜잭션 밖에서
    낡은 값을 읽게 되고, **시그니처는 그대로라 아무도 안 잡는다.** 그래서 잰다.
    """

    @pytest.mark.parametrize(
        ("slot", "kwargs"),
        [("find", {"mac_address": MAC}), ("find_by", {"serial_no": "SN-0001"}), ("find_all", {})],
    )
    def test_reads_reuse_the_open_write_session(self, slot, kwargs):
        repo, factory = _repo()
        with write_tx(factory) as session:
            getattr(repo, slot)(**kwargs)
            assert factory.opened == [session], (
                f"{slot} 이 주변 트랜잭션 밖에서 자기 세션을 열었다 — 방금 쓴 값을 못 보고, "
                "`for_update` 로 잡은 락도 그 자리에서 풀린다"
            )
