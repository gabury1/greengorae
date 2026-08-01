"""에어컨(aircons) 영속화를 위한 저장소 포트(계약).

구 `DeviceRepository`(허브·노드·에어컨 20개 메서드)를 엔티티 단위로 가른 셋 중 하나다.
가른 이유: 표준 CRUD 슬롯(find/find_by/find_all/create/update/delete)은 엔티티당 한
세트라, 세 엔티티가 한 클래스에 있으면 이름이 충돌해 슬롯화 자체가 성립하지 않는다.

표준 슬롯은 create/find/update 셋이고, 삭제는 원자 `decommission` 이 유일 경로다
(구 이름 `delete_aircon` 은 그 안으로 흡수돼 사라졌다).
**`delete` 슬롯을 새로 만들지 말 것.** 점유자 0인 슬롯은 다음 사람이 집어드는 함정이다.
실물 사례가 있었다 — `PostgresAdminMemberRepository._insert` 가 호출자 0건인 채로 남아
있었고, 2026-08-01 Member 전환에서 그 파일과 함께 사라졌다(그 자리를 재던 래칫은
`tests/unit/test_clock_injection_convention.py` 의 `_TIMESTAMP_WRITERS` 다).

같은 이유로 `find_by`/`find_all` 도 선언하지 않는다. `uq_aircons_store_id_name` 은
진짜 자연키지만 호출자가 0이고, 목록 조회는 이미 `DeviceQueries` 로 갈렸다.
(2026-08-01 `find_all` 필터를 여는 판에서 이 자리를 다시 쟀다 — 여전히 점유자 0이라
슬롯을 열지 않았다. 언젠가 열 때 선택 필터의 기본값은 `UNSET` 이다:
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
        aircon_id: UUID,
        mutate: Callable[[Aircon], None],
        *,
        store_id: UUID,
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

        `store_id` 는 **키워드 전용·기본값 없음**이다(fail-open 금지, store_scope.py 참조).
        쓰기에는 `ANY_STORE` 를 허용하지 않는다.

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

    def decommission(self, aircon_id: UUID, *, store_id: UUID) -> int:
        """설비 폐기 — 물린 노드 해제 + 제어 흔적 정리 + 행 삭제를 **한 트랜잭션**으로.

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
          2. 잠근 뒤 nodes 해제 → 제어 흔적 정리 → aircons 삭제(FK 의존 순서).
             삭제 문장에도 `store_id` 술어가 함께 걸린다.

        `store_id` 는 **키워드 전용·기본값 없음**이다(fail-open 금지, store_scope.py 참조).
        쓰기라서 `ANY_STORE` arm 이 없다.

        **포트 배치 — 왜 nodes 를 쓰면서 Aircon 포트인가.**
        `nodes.aircon_id` 쓰기 소유권을 한 포트에 모으는 규칙(P0-1 에서
        `clear_nodes_aircon_by_hub` 를 Node 로 귀속시킨 근거)과 여기서 어긋난다.
        어긋나는 이유는 하나다 — **원자성이 소유권보다 위**다. 이 어댑터들은
        "메서드 하나 = Session 하나" 라 두 포트로 가르면 트랜잭션이 갈리고, 그 갈린
        틈이 정확히 이 원자가 없애려는 창이다. P0-1 의 그 규칙은 **자리를 고를 수 있는**
        단독 CRUD 문장에 대한 것이었고, 여기는 고를 자리가 없다.
        대신 `clear_nodes_by_aircon` 은 NodeRepository 에서 사라진다(호출자 0) —
        쓰기가 두 벌로 갈린 게 아니라 통째로 이 원자 안으로 들어왔다.
        `clear_nodes_aircon_by_hub` 도 한때 같은 식으로 Hub 쪽 원자 `release` 안으로
        옮겨갔었다(2026-07-31). ⚠️ **그쪽은 2026-08-02 에 되돌아갔다** —
        `NodeRepository.unpair_all` 이 되고 묶음은 `UnitOfWork` 가 진다. 위 "두 포트로
        가르면 트랜잭션이 갈린다"는 전제가 그 포트에 대해서는 더 이상 참이 아니라는
        뜻이다. **여기 `decommission` 은 이번 판에서 안 건드렸다** — 같은 재측정을
        받아야 하는 자리이고, 그 판정은 이 판의 범위 밖이다(2026-08-02 은수 지시로
        갈래가 갈렸다). 소유권은 "컬럼"이 아니라 "그 컬럼을 움직이는 생애주기 사건"
        기준으로 모여 있다.
        import-linter 독립성 계약(파일 단위)에는 안 걸린다 — 노드로 나열된 것은
        `postgres_*_repository` 모듈들이고 `orm/*` 은 공유 헬퍼라 명시적으로 빠져 있다.
        선례도 있다: `postgres_node_repository` 가 매장 경계 조인에 `HubRow` 를 읽는다.

        Returns:
            해제된 노드 수. **wire 계약이다** — 라우터가 `{"unpaired_nodes": n}` 으로
            그대로 내보낸다(dashboard_router.py 의 DELETE 응답, 스냅샷
            `dashboard_delete_aircon.json`). 그래서 `-> bool` 이 아니라 `-> int` 다.

        Raises:
            AppException(DeviceErrorCode.AIRCON_NOT_FOUND): 대상이 없거나 타 매장 소유일 때.
                잠그는 SELECT 가 0행인 시점에 즉시 난다.
            sqlalchemy.exc.IntegrityError: 여기서 정리하지 않는 FK 가 에어컨을 참조하고
                있으면 번역 없이 그대로 전파된다(어댑터 M-3 기록 참조 — 오늘 live FK 는
                nodes·control_policies·device_commands 셋이고 전부 이 안에서 정리된다).
        """
        ...

    def find(self, aircon_id: UUID, *, store_id: UUID | AnyStore) -> Optional[Aircon]:
        """에어컨 한 대를 찾는다.

        `store_id` 에 UUID 를 주면 그 매장 경계 안에서만 찾는다 — 타 매장 자원 접근 차단.
        `ANY_STORE` 를 주면 경계 없이 전역으로 찾는다: 내부 시스템 경로(노드→에어컨
        역참조 등)용이고, 오늘 정당한 호출자는 `node_service` 하나뿐이다.

        **기본값이 없는 것이 계약이다.** 전에는 `find_aircon(store_id, id)` 와
        `find_aircon_by_id(id)` 가 다른 메서드라 경계를 빠뜨리는 것이 문법적으로
        불가능했다. 합치면서 기본값을 주면 그 강제가 사라진다(store_scope.py 참조).
        """
        ...
