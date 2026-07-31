"""에어컨(aircons) 영속화를 위한 저장소 포트(계약).

구 `DeviceRepository`(허브·노드·에어컨 20개 메서드)를 엔티티 단위로 가른 셋 중 하나다.
가른 이유: 표준 CRUD 슬롯(find/find_by/find_all/create/update/delete)은 엔티티당 한
세트라, 세 엔티티가 한 클래스에 있으면 이름이 충돌해 슬롯화 자체가 성립하지 않는다.

**이 포트는 지금 표준 슬롯(create/find/update)과 구 이름(delete_aircon)이 섞여 있다.**
`delete_aircon` 을 원자 `decommission`(자식 노드 해제까지 흡수, 반환은 해제된 노드 수)
으로 올리는 것이 2단계라 그렇다. 그때까지 구 이름을 그대로 둔다 —
**`delete` 슬롯을 새로 만들지 말 것.** 점유자 0인 슬롯은 다음 사람이 집어드는
함정이다(이 레포에 `_insert` 가 dead code 로 남아 있는 것이 그 실물 사례다).

같은 이유로 `find_by`/`find_all` 도 선언하지 않는다. `uq_aircons_store_id_name` 은
진짜 자연키지만 호출자가 0이고, 목록 조회는 이미 `DeviceQueries` 로 갈렸다.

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

    def delete_aircon(self, aircon_id: UUID) -> bool:
        """에어컨을 관련 제어 흔적(명령/판단/제어요청/정책)과 함께 hard delete한다.

        Returns:
            실제로 삭제된 행이 있으면 True, aircon_id에 해당하는 행이 애초에
            없었으면 False.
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
