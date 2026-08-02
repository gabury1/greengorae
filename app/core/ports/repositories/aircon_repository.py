"""에어컨(aircons) 영속화를 위한 저장소 포트(계약).

구 `DeviceRepository`(허브·노드·에어컨 20개 메서드)를 엔티티 단위로 가른 셋 중 하나다.
가른 이유: 표준 CRUD 슬롯(find/find_by/find_all/create/update/delete)은 엔티티당 한
세트라, 세 엔티티가 한 클래스에 있으면 이름이 충돌해 슬롯화 자체가 성립하지 않는다.

여는 슬롯은 create/find/update/delete 다. 마지막 것이 이 판에서 바뀐 자리다 — 원자
`decommission` 이 정본 D 로 내려왔다(구 이름 `delete_aircon` 은 그 전에 이미 흡수돼
사라졌다). 이름만 바뀐 것이 아니라 **등급**이 바뀐 것이고, "그런데 왜 저 네 테이블이
여전히 한 슬롯 안에 있는가" 를 다시 잰 결과는 아래 `delete` docstring 에 있다.

⚠️ **`delete` 는 이 레포에서 점유자가 없던 슬롯이었고 여기가 첫 점유자다.** 그래서 03
설계문서 §5("D 슬롯은 60개 중 점유자 0")는 이 판부터 낡았다. 그 문서는 레포 밖이라
여기서 고칠 수 없으니 사실을 남긴다 — 인용하기 전에 소스에서 다시 재라:

    grep -rn "^    def delete" app/core/ports/repositories/

**점유자 없는 슬롯을 선언하지 않는다** — 다음 사람이 집어드는 함정이다. 실물 사례가
있었다: `PostgresAdminMemberRepository._insert` 가 부르는 코드 없이 남아 있었고,
2026-08-01 Member 전환에서 그 파일과 함께 사라졌다(그 자리를 재던 래칫은
`tests/unit/test_clock_injection_convention.py` 의 `_TIMESTAMP_WRITERS` 다).

그 규율이 `find_by`/`find_all` 을 계속 비우는 이유이기도 하다.
`uq_aircons_store_id_name` 은 진짜 자연키지만 부르는 코드가 없고, 목록 조회는 이미
`DeviceQueries` 로 갈렸다. (2026-08-01 `find_all` 필터를 여는 판에서 이 자리를 다시 쟀고
그때도 부르는 코드가 없어 열지 않았다. 언젠가 열 때 선택 필터의 기본값은 `UNSET` 이다:
`ports/repositories/store_scope.py` · `node_repository.find_all`.)

구현체는 PostgresAirconRepository(outbound 어댑터).
"""

from typing import Callable, Optional, Protocol, runtime_checkable
from uuid import UUID

from app.core.domain.models.device.aircon import Aircon
from app.core.ports.repositories.store_scope import AnyStore


# runtime_checkable: 구조적 타이핑(덕 타이핑)이라 어댑터가 명시적 상속 없이도
# 이 계약을 만족하는지 isinstance로 런타임 검증 가능 — DI 배선 시 계약 위반 조기 발견용.
@runtime_checkable
class AirconRepository(Protocol):
    def create(self, aircon: Aircon) -> Aircon:
        """이미 만들어진 에어컨 엔티티를 저장한다.

        식별자·시각은 엔티티가 들고 온다(오늘의 생성 경로는
        `Aircon.register_as_submitted`) — 어댑터가 `gen_random_uuid()`/`now()` 로
        만들지 않는다.

        **값 검사는 이 계약에 없다.** 어떤 팩토리로 세워진 엔티티가 오든 그대로 저장한다
        — 목록 밖 `protocol` 도 공백뿐인 `name` 도 온 그대로 들어간다.

        **반환은 입력 엔티티가 아니라 `RETURNING` 행으로 재구성한 것이다.**
        `rated_kw` 가 `numeric(10,2)` 라 저장 시 반올림된 값이 응답 계약이다 —
        입력을 그대로 돌려주면 `2.505` 가 `2.51` 이 아니라 `2.505` 로 나간다.

        Raises:
            AppException(DeviceErrorCode.DASHBOARD_AIRCON_NAME_TAKEN): 같은
                store_id 안에 동일한 name의 에어컨이 이미 있으면(uq_aircons_store_id_name).
            sqlalchemy.exc.IntegrityError: 이름 충돌이 아닌 다른 제약 위반
                (rated_kw는 양수여야 함, store_id가 존재하지 않는 매장을 가리키는 경우 등)은
                번역되지 않고 그대로 전파된다.
        """
        ...

    def update(
        self,
        *,
        store_id: UUID,
        aircon_id: UUID,
        mutate: Callable[[Aircon], None],
    ) -> Aircon:
        """대상을 잠그고 → 엔티티로 복원해 → `mutate` 를 먹이고 → 통짜로 되쓴다.

        5단계:
          1. `SELECT … WHERE id = :id AND store_id = :store_id FOR UPDATE` —
             **경계 술어를 락 술어에 함께 건다.** 0행이면 즉시 AIRCON_NOT_FOUND.
          2. 잠근 행 → 엔티티 복원. **저장값 그대로** — 표시 판정·관용 강하 금지
             (읽기 전용 관용이 U 밑에서는 쓰기 파괴가 된다).
          3. `mutate(entity)`.
          4. 통짜 UPDATE + `RETURNING *`.
          5. 그 행으로 엔티티를 재구성해 반환.

        `store_id` 는 **맨 앞·키워드 전용·기본값 없음**이다(fail-open 금지, 인자 순서와
        "엔티티에도 있는 값을 왜 또 받나"의 정본은 store_scope.py). 경계가 맨 앞이라
        이 슬롯의 인자는 전부 키워드 전용이다. 쓰기에는 `ANY_STORE` 를 허용하지 않는다.

        **`mutate` 계약 — 엔티티 메서드만 부른다.** 콜백이 도는 동안 1단계의 행 락이
        유지된다. 콜백 안에서 저장소를 조회하거나 MQTT 를 발행하면 그 왕복·네트워크
        시간만큼 락이 잡혀 있고, 콜백이 자기 락을 더 잡으면 호출자별로 락 순서가
        갈려 데드락이 난다.

        반환형은 `-> Aircon` 고정이다(`Optional` 금지) — 부재는 None 이 아니라 예외로 말한다.

        Raises:
            AppException(DeviceErrorCode.AIRCON_NOT_FOUND): 대상이 없거나 타 매장 소유일 때.
                잠그는 SELECT 가 0행인 시점에 즉시 나므로, 경계 판정과 갱신 사이에
                TOCTOU 창이 없다.
            AppException(DeviceErrorCode.DASHBOARD_AIRCON_NAME_TAKEN): 바뀐 name이
                같은 store_id 안 다른 에어컨과 충돌하면(uq_aircons_store_id_name).
            sqlalchemy.exc.IntegrityError: 이름 충돌이 아닌 다른 제약 위반은 번역되지
                않고 그대로 전파된다.
            그 밖: `mutate` 가 던진 도메인 예외는 그대로 올라가고, UPDATE 는 발행되지 않는다.
        """
        ...

    def delete(self, *, store_id: UUID, aircon_id: UUID) -> int:
        """설비 폐기 — 물린 노드 해제 + 제어 흔적 정리 + 행 삭제를 **한 트랜잭션**으로.

        2026-08-02 까지 이 자리의 이름은 원자 `decommission` 이었다. 하는 일은 그대로고
        바뀐 것은 등급이다 — "원자" 라는 이름이 **"못 건드린다"** 로 읽혀서, 실제로는
        무엇이 이 묶음을 붙들고 있는지를 아무도 다시 재지 않았다. 아래 "왜 UnitOfWork 로
        안 접었나" 가 그 재측정이고, 그 답이 나온 뒤에는 이름이 정본 D 여도 된다.

        전에는 usecase 가 `NodeService.unpair_all`(nodes 해제) → `AirconService.delete`
        (aircons 삭제)를 **두 트랜잭션**으로 불렀다. 그 사이는 열려 있어서 양방향 모두
        위험했다 — `nodes.aircon_id` FK 가 `ondelete=NO ACTION` 이라,
          · 해제 커밋 후 DELETE 전에 페어링이 끼면 → DELETE 가 FK 로 막혀 **번역 없는 500**
          · DELETE 가 먼저 들어가면 → 페어링 쪽이 사라진 부모를 가리켜 FK 위반
        (migrations/…mvp_schema.py:33-34,135 · 설계문서 원자 목록 `Aircon.decommission`)

        닫는 방법은 U 슬롯과 같다 — **경계 술어를 락 술어에 함께 건다.**
          1. `SELECT … WHERE id = :id AND store_id = :store_id FOR UPDATE`
             0행이면 즉시 AIRCON_NOT_FOUND. 경계 판정과 삭제 사이에 TOCTOU 창이 없다.
             이 락은 부수적으로 경쟁도 닫는다: 페어링(`UPDATE nodes SET aircon_id=…`)은
             FK 때문에 부모 행에 `FOR KEY SHARE` 를 잡아야 하고, 그것이 `FOR UPDATE` 와
             충돌한다. 그래서 두 순서 중 어느 쪽이 이겨도 결과가 정해진다 —
             페어링이 먼저면 폐기가 그 노드까지 보고 해제하고, 폐기가 먼저면 페어링이
             사라진 부모에 걸려 거절된다.
             ⚠️ **그것이 성립하려면 두 경로의 락 순서가 같아야 한다.** 2026-08-02 까지는
             아니었다 — `NodeRepository.claim_slot` 이 nodes 를 먼저 잡고 aircons 를
             나중에 잡아 AB-BA 였고, 겹치면 위 두 결말이 아니라 `deadlock detected` 로
             한쪽이 죽었다. 지금은 순서가 `aircons → hubs → nodes` 로 통일돼 있고
             그 정본은 `claim_slot` 어댑터 docstring 이다. **이 슬롯의 순서를 뒤집지
             마라** — 락이 노드 해제보다 먼저여야 아래 FK 500 이 안 난다.
          2. 잠근 뒤 nodes 해제 → 제어 흔적 정리 → aircons 삭제(FK 의존 순서).
             삭제 문장에도 `store_id` 술어가 함께 걸린다.

        `store_id` 는 **맨 앞·키워드 전용·기본값 없음**이다(fail-open 금지·인자 순서의
        정본은 store_scope.py). 쓰기라서 `ANY_STORE` arm 이 없다.

        **왜 `UnitOfWork` 로 안 접었나 — 락이 해제보다 먼저여야 한다.**
        `UnitOfWork`(2026-08-02)가 트랜잭션 경계를 포트로 올리면서, 이 슬롯도 조율을
        서비스로 올리고 저장소는 제 테이블만 만지는 모양으로 접히는 것처럼 보인다:

            with uow:
                unpaired = node_repository.unpair_all(aircon_id=aircon_id)
                aircon_repository.delete(store_id=store_id, aircon_id=aircon_id)

        **그 모양은 위 (1)의 락을 nodes 해제 뒤로 민다.** 그러면 락을 기다리는 동안
        커밋된 페어링을 해제 UPDATE 가 못 보고, 그 노드가 물린 채로 DELETE 가 발행돼
        `fk_nodes_aircon_id_aircons`(NO ACTION)에 걸린다 — 이 슬롯이 없애려던 바로 그
        번역 없는 500 이 돌아온다. 산문이 아니라 재는 자리가 있다:
        `tests/integration/test_postgres_device_repositories_db.py`
        `::test_delete_wins_the_race_against_a_concurrent_pairing` 은 락의 SQL 문자열이
        아니라 **결과**를 재므로, 순서를 뒤집는 구현에서 빨개진다.

        접으려면 둘이 필요하고 오늘 어느 쪽도 없다:
          · `NodeRepository.unpair_all` 의 `aircon_id` 축. 오늘 그 슬롯이 여는 축은
            `hub_id`(허브 해제가 쓴다)다. 여기가 옮겨오면 그 슬롯이 두 축을 진다.
          · **"부모 행을 잠그고 쥔 채로 있다"를 말하는 포트.** `UnitOfWork` 는 경계를
            말할 뿐 락을 말하지 않는다. 락을 R 슬롯 인자로 노출하면
            (`find(..., for_update=True)`) 잠그고 아무것도 안 하는 호출이 문법적으로
            가능해지고, 그 순간 "락이 언제 풀리는지" 가 포트 계약에서 사라진다.
            그 설계는 이 판의 범위 밖이라 열지 않았다(은수 판단 대기).

        **포트 배치 — 왜 nodes 를 쓰면서 Aircon 포트인가.**
        `nodes.aircon_id` 쓰기 소유권을 한 포트에 모으는 규칙(P0-1 에서
        `clear_nodes_aircon_by_hub` 를 Node 로 귀속시킨 근거)과 여기서 어긋난다.
        어긋나는 이유는 바로 위 락 순서다 — **원자성이 소유권보다 위**다. 이 어댑터들은
        "메서드 하나 = Session 하나" 라 두 포트로 가르면 트랜잭션이 갈리고, 그 갈린
        틈이 정확히 이 슬롯이 없애려는 창이다. P0-1 의 그 규칙은 **자리를 고를 수 있는**
        단독 CRUD 문장에 대한 것이었고, 여기는 고를 자리가 없다.
        대신 `clear_nodes_by_aircon` 은 NodeRepository 에서 사라졌다(부르는 코드가 없다) —
        쓰기가 두 벌로 갈린 게 아니라 통째로 이 슬롯 안으로 들어왔다. 같은 시기에
        `clear_nodes_aircon_by_hub` 도 허브 해제 쪽으로 옮겨갔다(2026-07-31). 소유권은
        이제 "컬럼"이 아니라 "그 컬럼을 움직이는 생애주기 사건" 기준으로 모여 있다.
        (⚠️ 그 허브 쪽 자리는 2026-08-02 에 다시 갈렸다 — `HubRepository.release` 는
        포트에서 걷혔고 `HubRepository.update` + `NodeRepository.unpair_all` 로 나뉘었으며
        묶음은 `UnitOfWork` 가 진다. 그쪽은 `hubs` 한 행의 소속 해제에 판정이 없어
        갈릴 수 있었다. 여기가 못 갈리는 이유는 위 락 순서지 "허브가 그랬으니까" 가 아니다.)
        import-linter 독립성 계약(파일 단위)에는 안 걸린다 — 노드로 나열된 것은
        `postgres_*_repository` 모듈들이고 `orm/*` 은 공유 헬퍼라 명시적으로 빠져 있다.
        선례도 있다: `postgres_node_repository` 가 매장 경계 조인에 `HubRow` 를 읽는다.

        **이 안에서 지우는 자식들.** aircons.id 를 참조하는 FK 를 재는 명령(head 적용 DB):

            psql "$TEMPIO_TEST_DATABASE_URL" -c "\\d aircons"    # 'Referenced by' 절

        ⚠️ `control_policies` 는 **폐기 예정이다**(은수 2026-08-02). 그래서 그 DELETE 를
        별도 포트(`ControlPolicyRepository`)로 빼는 것은 값이 없어 지금 자리에 둔다 —
        곧 사라질 테이블에 계약을 새로 새기는 대신, 사라질 때 이 문장과 이 문단이 함께
        지워지는 편이 싸다. `StoreRepository.create` 가 기본 정책 INSERT 를 자기 안에
        두는 것과 같은 종류의 판단이다.

        ⚠️ **`device_commands` 삭제에는 도메인 전이가 없다.** `PENDING`/`SENT` 로 떠 있던
        명령이 `FAILED`·`EXPIRED` 정산 없이 흔적째 사라진다. `DeviceCommand` 가 말하는
        것은 "끝난 것은 되돌아오지 않는다"(`is_settled`)이고, **"부모가 없어지면 통째로
        없앤다"는 도메인 어디에도 없다** — 이 DELETE 를 시키는 것은 저장 무결성(FK)이지
        도메인이 아니다. 그래서 폐기된 에어컨의 미결 명령은 감사 흔적도 실패 기록도 없이
        증발한다. 정산을 넣을지(엔티티에 `fail`/`expire` 를 태우고 지울지, 아니면 아예
        안 지우고 남길지)는 **은수 판단으로 남긴다** — 이 판에서 안 넣었다.

        Returns:
            해제된 노드 수. **wire 계약이다** — 라우터가 `{"unpaired_nodes": n}` 으로
            그대로 내보낸다(dashboard_router.py 의 DELETE 응답, 스냅샷
            `dashboard_delete_aircon.json`). 그래서 `-> bool` 이 아니라 `-> int` 다.
            D 슬롯이 `bool`/`None` 이 아닌 것이 이 자리의 성질이다.

        Raises:
            AppException(DeviceErrorCode.AIRCON_NOT_FOUND): 대상이 없거나 타 매장 소유일 때.
                잠그는 SELECT 가 0행인 시점에 즉시 난다.
            sqlalchemy.exc.IntegrityError: 여기서 정리하지 않는 FK 가 에어컨을 참조하고
                있으면 번역 없이 그대로 전파된다(위 `\\d aircons` 출력과 어댑터가 발행하는
                DELETE 목록이 어긋나는 날이 그 날이다).
        """
        ...

    def find(self, *, store_id: UUID | AnyStore, aircon_id: UUID) -> Optional[Aircon]:
        """에어컨 한 대를 찾는다.

        `store_id` 에 UUID 를 주면 그 매장 경계 안에서만 찾는다 — 타 매장 자원 접근 차단.
        `ANY_STORE` 를 주면 경계 없이 전역으로 찾는다: 내부 시스템 경로(노드→에어컨
        역참조 등)용이고, 오늘 정당한 호출자는 `node_service` 하나뿐이다.

        **기본값이 없는 것이 계약이다.** 전에는 `find_aircon(store_id, id)` 와
        `find_aircon_by_id(id)` 가 다른 메서드라 경계를 빠뜨리는 것이 문법적으로
        불가능했다. 합치면서 기본값을 주면 그 강제가 사라진다(store_scope.py 참조).

        경계가 맨 앞이라 인자가 전부 키워드 전용이다 — 순서·근거의 정본은 store_scope.py.
        """
        ...
