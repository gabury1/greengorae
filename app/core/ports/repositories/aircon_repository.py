"""ports · Repository — 에어컨(aircons)의 영속 계약.

에어컨 한 엔티티의 영속 계약이 이 파일 하나에 모인다. 표준 CRUD 슬롯
(find/find_by/find_all/create/update/delete)은 엔티티당 한 세트라, 허브·노드·에어컨을
한 포트에 담으면 `find`/`update` 이름이 부딪혀 슬롯화 자체가 성립하지 않는다 — 그래서
세 엔티티가 각자 포트를 진다. 몸통은 비어 있다: 실제 SQL 은 구현 어댑터
`PostgresAirconRepository`(outbound) 가 진다.

- 여는 슬롯은 create · find · update · delete 넷이다.
- **존 배정도 이 U 슬롯을 지난다.** 존↔에어컨은 1:N 이고 그 관계는 `aircons.zone_id` 컬럼
  하나라, 붙이고 떼는 것이 이 슬롯의 통짜 UPDATE 한 문장이다 — **존 저장소에는 배정 슬롯이
  없다**(호출자는 `AssignAirconToZoneUsecase`·`DetachAirconFromZoneUsecase`, 전이는
  `Aircon.enter_zone`/`leave_zone`). 문장이 하나면 그 자체로 원자적이라 존 쪽에 원자
  슬롯을 둘 이유가 없고, 두면 그 저장소가 남의 테이블을 쓰기 경로로 만지게 된다.
  **예외는 `ZoneRepository.delete` 하나다** — 존이 사라질 때 그 슬롯이 이 컬럼을 NULL 로
  되돌린다. FK 가 NO ACTION 이라 해제와 행 삭제를 가르면 그 사이가 깨져서이고, 배정을
  정하는 것이 아니라 사라진 부모를 가리키는 참조를 푸는 것이다(그 슬롯 docstring).
- **`find_by`/`find_all` 은 비워 둔다.** `uq_aircons_store_id_name` 은 진짜 자연키지만
  부르는 코드가 없고, 목록 조회는 `DeviceQueries` 로 갈렸다. 점유자 없는 슬롯은 다음
  사람이 집어드는 함정이라 선언하지 않는다 — 그 자리를 재는 래칫은
  `tests/unit/test_aircon_repository_contract.py` 다. 언젠가 열 때 선택 필터의 기본값은
  `UNSET` 이다(`ports/repositories/store_scope.py` · `node_repository.find_all`).
- **`delete` 는 aircons 한 테이블만 만지지 않는다.** nodes 해제와 제어 흔적 정리가 같은
  슬롯 안에 있고, 왜 갈리지 않는지의 근거는 그 슬롯 docstring 이다.
- **점유자 없는 슬롯을 선언하지 않는다** — 다음 사람이 집어드는 함정이다. D 슬롯이 지금
  몇 자리인지 인용하기 전에 소스에서 다시 재라:

      grep -rn "^    def delete" app/core/ports/repositories/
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

        셋이 한 슬롯인 이유는 `nodes.aircon_id` FK 가 `ondelete=NO ACTION` 이기 때문이다
        (migrations/…mvp_schema.py:33-34,135). 노드 해제와 행 삭제를 두 트랜잭션으로
        가르면 그 사이가 양방향으로 깨진다:
          · 해제 커밋 후 DELETE 전에 페어링이 끼면 → DELETE 가 FK 로 막혀 **번역 없는 500**
          · DELETE 가 먼저 들어가면 → 페어링 쪽이 사라진 부모를 가리켜 FK 위반

        닫는 방법은 U 슬롯과 같다 — **경계 술어를 락 술어에 함께 건다.**
          1. `SELECT … WHERE id = :id AND store_id = :store_id FOR UPDATE`
             0행이면 즉시 AIRCON_NOT_FOUND. 경계 판정과 삭제 사이에 TOCTOU 창이 없다.
             이 락은 부수적으로 경쟁도 닫는다: 페어링(`UPDATE nodes SET aircon_id=…`)은
             FK 때문에 부모 행에 `FOR KEY SHARE` 를 잡아야 하고, 그것이 `FOR UPDATE` 와
             충돌한다. 그래서 두 순서 중 어느 쪽이 이겨도 결과가 정해진다 —
             페어링이 먼저면 폐기가 그 노드까지 보고 해제하고, 폐기가 먼저면 페어링이
             사라진 부모에 걸려 거절된다.
             NOTE **그것이 성립하려면 두 경로의 락 순서가 같아야 한다.** 갈리면 결말이
             위 둘이 아니라 `deadlock detected` 로 한쪽이 죽는다(번역 없는 500). 순서는
             `aircons → hubs → nodes` 로 통일돼 있고 그 정본은 `claim_slot` 어댑터
             docstring 이다. **이 슬롯의 순서를 뒤집지 마라** — 락이 노드 해제보다
             먼저여야 아래 FK 500 이 안 난다.
          2. 잠근 뒤 nodes 해제 → 제어 흔적 정리 → aircons 삭제(FK 의존 순서).
             삭제 문장에도 `store_id` 술어가 함께 걸린다.

        `store_id` 는 **맨 앞·키워드 전용·기본값 없음**이다(fail-open 금지·인자 순서의
        정본은 store_scope.py). 쓰기라서 `ANY_STORE` arm 이 없다.

        **왜 `UnitOfWork` 로 안 접었나 — 락이 해제보다 먼저여야 한다.**
        트랜잭션 경계가 `UnitOfWork` 포트로 올라가 있으니, 이 슬롯도 조율을 위층으로
        올리고 저장소는 제 테이블만 만지는 모양으로 접히는 것처럼 보인다:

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
          · **부모 행을 잠근 채로 슬롯 밖까지 쥐는 길.** `find` 이 `for_update` 를 받게
            됐지만 그 락은 이 어댑터에서 슬롯 밖으로 안 이어진다 — 읽기 슬롯이 주변
            `UnitOfWork` 세션에 합류하지 않고 `session_factory()` 를 직접 열어, `with` 가
            닫히는 순간 락이 풀린다(그 슬롯 docstring 의 NOTE). 그래서 `with uow:` 안에서
            켜도 다음 슬롯이 그 락을 물려받지 못한다.

        **포트 배치 — 왜 nodes 를 쓰면서 Aircon 포트인가.**
        `nodes.aircon_id` 쓰기 소유권을 한 포트에 모으는 규칙과 여기서 어긋난다.
        어긋나는 이유는 바로 위 락 순서다 — **원자성이 소유권보다 위**다. 이 어댑터들은
        "메서드 하나 = Session 하나" 라 두 포트로 가르면 트랜잭션이 갈리고, 그 갈린
        틈이 정확히 이 슬롯이 없애려는 창이다. 그 소유권 규칙은 **자리를 고를 수 있는**
        단독 CRUD 문장에 대한 것이고, 여기는 고를 자리가 없다. 소유권의 기준도 "컬럼"이
        아니라 "그 컬럼을 움직이는 생애주기 사건" 이다.
        import-linter 독립성 계약(파일 단위)에는 안 걸린다 — 노드로 나열된 것은
        `postgres_*_repository` 모듈들이고 `orm/*` 은 공유 헬퍼라 명시적으로 빠져 있다.
        선례도 있다: `postgres_node_repository` 가 매장 경계 조인에 `HubRow` 를 읽는다.

        **이 안에서 지우는 자식들.** aircons.id 를 참조하는 FK 를 재는 명령(head 적용 DB):

            psql "$TEMPIO_TEST_DATABASE_URL" -c "\\d aircons"    # 'Referenced by' 절

        NOTE `control_policies` 는 **폐기 예정이다**(은수 판단). 그래서 그 DELETE 를
        별도 포트(`ControlPolicyRepository`)로 빼는 것은 값이 없어 지금 자리에 둔다 —
        곧 사라질 테이블에 계약을 새로 새기는 대신, 사라질 때 이 문장과 이 문단이 함께
        지워지는 편이 싸다. `StoreRepository.create` 가 기본 정책 INSERT 를 자기 안에
        두는 것과 같은 종류의 판단이다.

        NOTE **`device_commands` 삭제에는 도메인 전이가 없다.** `PENDING`/`SENT` 로 떠 있던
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

    def find(
        self,
        *,
        store_id: UUID | AnyStore,
        aircon_id: UUID,
        for_update: bool = False,
    ) -> Optional[Aircon]:
        """에어컨 한 대를 찾는다. 없으면 None.

        `store_id` 에 UUID 를 주면 그 매장 경계 안에서만 찾는다 — 타 매장 자원 접근 차단.
        `ANY_STORE` 를 주면 경계 없이 전역으로 찾는다: 내부 시스템 경로(노드→에어컨
        역참조 등)용이고, 오늘 정당한 호출자는 `node_service` 하나뿐이다.

        **`store_id` 에 기본값이 없는 것이 계약이다.** 주는 순간 경계를 빠뜨린 호출이
        문법적으로 가능해지고, 그때 `find(aircon_id=…)` 는 조용히 전역 조회가 된다.
        경계가 맨 앞이라 인자가 전부 키워드 전용이다 — 순서·근거의 정본은 store_scope.py.

        `for_update` — `True` 면 잠그는 SELECT 로 읽는다. 세 축은 `StoreRepository.find`
        와 같다:
          · **"고칠 셈으로 읽는다"는 뜻이다.** 읽은 값으로 판정해 곧 그 행을 고칠 자리면
            켠다. 끄고 읽으면 두 문장 사이에 남이 그 행을 바꿀 수 있다.
          · **켜면 안 고칠 행도 잠근다.** 판정이 거짓으로 나 쓰기를 안 해도 락은 남는다 —
            읽고 끝낼 자리에는 켜지 마라.
          · **경계 인자와 직교한다.** `ANY_STORE` 와 함께 켜도 잠기는 것은 매치한 그 행이다.

        NOTE **오늘 이 인자는 계약만 열어 둔 것이고, 켜는 호출부가 없다.** 켜도 이
        어댑터에서는 락이 이 슬롯 밖으로 안 이어진다 — 읽기 슬롯이 주변 `UnitOfWork`
        세션에 합류하지 않고 `session_factory()` 를 직접 열어(어느 헬퍼를 쓰는지가 곧
        읽기/쓰기 구분이라는 그 파일의 규율), `with` 가 닫히는 순간 락이 풀린다.
        **이걸로 창이 닫힌다고 쓰지 마라** — 켜서 뜻이 서려면 합류부터 필요하다.

        NOTE **행이 아직 없는 자리는 이 인자로 안 닫힌다.** 0행을 매치한
        `SELECT … FOR UPDATE` 는 아무것도 잠그지 않아 같은 키의 동시 INSERT 가 그대로
        지나간다. 다시 재는 법 — 두 세션으로:

            A: begin; select … where <없는 키> for update;   -- 0행
            B: begin; insert <같은 키>;                       -- 막히지 않는다
        """
        ...
