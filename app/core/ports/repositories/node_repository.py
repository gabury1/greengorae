"""노드(nodes) 영속화를 위한 저장소 포트(계약).

구 `DeviceRepository`(허브·노드·에어컨 20개 메서드)를 엔티티 단위로 가른 셋 중 하나다.
가른 이유: 표준 CRUD 슬롯(find/find_by/find_all/create/update/delete)은 엔티티당 한
세트라, 세 엔티티가 한 클래스에 있으면 이름이 충돌해 슬롯화 자체가 성립하지 않는다.

이 판에서 여는 슬롯은 R 셋(`find`·`find_by`·`find_all`)과 U 하나다. 나머지는 비운다:

- **C 비움** — 노드 행은 사람이 만들지 않는다. 현장 장비가 스스로 리포트할 때
  `announce`(upsert)가 유일 생성 경로다. `create` 를 열면 그 두 번째 생성 경로가
  `uq_nodes_mac_address` 를 두고 경쟁한다(허브와 같은 근거).
- **D 비움** — 노드를 지우는 코드가 0건이다. 에어컨에서 떼는 것은 삭제가 아니라 U 이고,
  부모가 사라질 때의 일괄 해제는 `AirconRepository.delete`(정본 D) 안과 이 포트의
  `unpair_all` 에 있다(후자가 허브 해제 쪽 몫이다 — 아래 그 슬롯 docstring).

**점유자 0인 슬롯을 선언하지 않는다** — 다음 사람이 집어드는 함정이다.

**`nodes` 에 `store_id` 컬럼이 없다.** 그래서 매장 경계는 hubs 조인 한 번이고, 이 포트
안에서 자리가 셋으로 갈린다:

    find_all(*, store_id=…)   hubs 조인 — 구 `find_unassigned_nodes` 의 형태 그대로다
                              (선택 필터 셋은 2026-08-01 에 열렸다. 기본값은 `UNSET` 이고
                               `None` 은 여전히 SQL NULL 이다 — 그 슬롯 docstring 참조)
    claim_slot(...)           **쓰는 문장의 WHERE 에** hubs 조인 + 매장 술어를 넣는다
    find(id) · update(id, …)  경계 인자가 없다 — 미해결 ③ 이 아직 안 닫혔다

마지막 줄은 오늘 상태의 정직한 기록이지 승인이 아니다. 그 둘의 호출자는 페어링 검증
(`node_service.validate_for_pairing`)과 해제(`node_service.unpair`)이고, 라우터가 경로에
받는 `store_id` 는 오늘 어느 쪽에도 전달되지 않는다(`dashboard_router` 의 페어링/해제
두 엔드포인트 — 실측 2026-07-31). 포트에 경계 arm 을 다는 것은 미해결 ③ 의 결정
(`nodes` 에 컬럼을 두느냐, 조인을 포트가 지느냐)이 난 뒤의 별건이다.

**`nodes.aircon_id` 를 지우는 문장 둘이 여기서 사라졌다(2026-07-31).** 한때는 이 포트가
`clear_nodes_by_aircon`·`clear_nodes_aircon_by_hub` 를 함께 들었다 — SQL 이 nodes 단독
(`UPDATE nodes SET aircon_id=NULL WHERE …`)이고 hubs/aircons 는 문장에 등장하지 않으니,
컬럼 쓰기 소유권 기준으로 자리를 고르면 여기가 맞았다.

그 규칙은 **자리를 고를 수 있는 단독 문장**에 대한 것이었다. 그 시점에 둘 다 자리를 고를
수 없었다 — 각각 `AirconRepository.delete`(그때 이름은 원자 `decommission`)와 원자
`HubRepository.release` 안으로 흡수됐다. 둘 중 뒤엣것은 2026-08-02 에 다시 갈려
`unpair_all` 로 돌아왔고(아래 그 슬롯), 앞엣것은 그대로다 — 왜 한쪽만 갈렸는지는
`AirconRepository.delete` docstring 의 락 순서 문단에 있다. 노드 해제와 부모 쪽 쓰기(aircons DELETE · hubs 소속 해제)가 다른 세션이면
그 틈에 페어링이 껴서, 전자는 FK(NO ACTION)가 DELETE 를 막고 후자는 "매장에서 떨어진
허브의 노드가 옛 매장 에어컨을 가리키는" 행을 남긴다. "메서드 하나 = Session 하나" 라
원자성을 지키려면 한 포트 안에서 두 테이블을 써야 했다.

⚠️ **그 전제가 2026-08-02 에 반쪽 사라졌다.** `UnitOfWork`(`ports/unit_of_work.py`)가
트랜잭션 경계를 지므로 "두 포트로 가르면 트랜잭션이 갈린다"가 더 이상 참이 아니다.
그래서 허브 쪽 문장은 **여기로 돌아왔다** — `unpair_all`(아래)이고, hubs 소속 해제와
묶는 것은 `HubService.unregister` 의 UoW 블록이다. 에어컨 쪽(`clear_nodes_by_aircon`)은
안 따라왔다 — `decommission` 은 이 판의 범위 밖이라 재측정을 안 받았다.

그래서 `HubService` 가 `NodeRepository` 를 **다시 받는다**(2026-08-02). 안 받던 기간은
`clear_nodes_aircon_by_hub` 가 `release` 안에 있던 2026-07-31 ~ 08-01 이다.

✅ **그 흡수가 못 닫았던 반대편 쓰기를 `claim_slot` 이 닫는다(2026-07-31).** 구
`update_node_aircon` 은 `UPDATE nodes SET aircon_id=:a WHERE nodes.id=:n` 뿐이라 허브·매장
술어도 hubs 행 락도 없었다. 그래서 위 "옛 매장 에어컨을 가리키는 행"은 페어링 검증 통과
직후 해제가 커밋되는 순서로 계속 생길 수 있었다. `claim_slot` 은 그 UPDATE 의 WHERE 에
hubs 조인 + 매장 술어를 넣고, 같은 트랜잭션에서 hubs 행을 먼저 잠근다 — 아래 docstring 에
두 방향(해제가 먼저 / 페어링이 먼저) 모두의 결말을 적었다.

구현체는 PostgresNodeRepository(outbound 어댑터).
"""

from datetime import datetime
from typing import Callable, Optional, Protocol, runtime_checkable
from uuid import UUID

from app.core.domain.models.device.enums.device_status import DeviceStatus
from app.core.domain.models.device.enums.node_type import NodeType
from app.core.domain.models.device.node import Node
from app.core.ports.repositories.store_scope import UNSET, Unset


# runtime_checkable: 구조적 타이핑(덕 타이핑)이라 어댑터가 명시적 상속 없이도
# 이 계약을 만족하는지 isinstance로 런타임 검증 가능 — DI 배선 시 계약 위반 조기 발견용.
@runtime_checkable
class NodeRepository(Protocol):
    # ------------------------------------------------------------------ #
    # 원자                                                                 #
    # ------------------------------------------------------------------ #

    def announce(self, node: Node) -> Node:
        """노드가 자기를 알린다 — hub_id 아래 노드를 mac_address 기준으로 멱등 생성/갱신한다.

        **왜 C 슬롯이 아니라 원자인가 — 못 쪼개서가 아니라 왕복 때문이다.**
        노드도 자기가 처음인지 모른다. 처음 보는 MAC 이면 최초 등록, 아는 MAC 이면
        살아있음 기록 + 재보고 정정을 한 문장이 함께 진다.

        ⚠️ **쪼갤 수는 있다.** `find_by(mac_address)` → 없으면 `create`, 있으면
        `update` 로 갈리고 동시 리포트 경쟁은 `uq_nodes_mac_address` 가 잡는다.
        그렇게 하면 `ReportingDevice.mark_seen` 이 운영 경로에 서고 아래 INSERT/ON CONFLICT
        비대칭도 코드로 갈린다. **안 쪼개는 이유는 왕복 수다** — MQTT 리포트마다 두드리는
        고빈도 경로라 1회가 2회가 된다. 은수 판단(2026-08-02): 유지.
        `UnitOfWork` 가 생겨도 안 접힌다 — 트랜잭션 경계 문제가 아니다.

        ⚠️ 쪼개든 안 쪼개든 **위반은 조용히 사라진다.** 유일 호출부인
        `report_service.process_report` 가 자동등록 실패를 `warning` 으로 삼키므로
        (치명적이지 않다는 판단) **위반이 곧 센서 리딩 유실**이다. 그 성질은 여기서
        바꾸지 않는다.

        **왜 엔티티를 받는가.** 허브 `announce` 와 같은 근거다 — 전에는 스칼라 다섯을 받아
        `Node.provision` 의 프로덕션 호출부가 0이었다. 여기엔 대가가 하나 더 있었다:
        구 계약의 `node_type` 은 **`str`** 이라 펌웨어 원시값이 어휘 검증 없이 SQL 까지 갔다.
        `Node.provision` 은 `NodeType(node_type)` 으로 거른다.

        **INSERT 와 ON CONFLICT 는 비대칭이다** — 엔티티를 통째로 되쓰지 마라.
        갱신하는 것은 "살아 있음이 바꾸는 것"과 "재보고가 정정하는 것"이다:
        `hub_id`·`node_type`·`firmware_version`·`status`·`last_seen_at`·`updated_at`.
        `aircon_id`(페어링)·`install_location`·`setpoint_offset`·`name`·`created_at` 은
        운영자가 정한 값이라 하트비트가 덮으면 안 된다.

        ⚠️ **엔티티가 들고 온 시각 세 개는 무시된다** — 그 자리는 DB 시계(`now()`)이고
        `app/common/clock.py` §6 판정이 `nodes.updated_at` 을 DB 시계 유지로 못박았다.
        허브 `announce` 와 동형이며, 근거는 그쪽 docstring 에 자세하다.

        Raises:
            ValueError: `node_type` 이 `SENSOR_NODE`/`IR_NODE` 밖이면 **엔티티 생성 시점**에
                터진다(`Node.provision` 의 `NodeType(...)`). 전에는 같은 값이 SQL 까지 가서
                CHECK 위반 `IntegrityError` 가 됐다 — **터지는 자리가 앞당겨졌을 뿐 결과는
                같다**(유일 호출부 `report_service.process_report` 가 둘 다 `warning` 으로
                삼키므로 센서 리딩 유실). 펌웨어 원시값이 그대로 흘러오므로 도달 가능하다.
            sqlalchemy.exc.IntegrityError: `hub_id` 가 실재하지 않는 허브를 가리키면(FK)
                번역되지 않고 전파된다. 정상 경로에서는 호출측(도메인 서비스)이 허브 존재를
                먼저 확인하므로 실질적으로 발생하지 않는다.
        """
        ...

    def claim_slot(self, *, aircon_id: UUID, node_id: UUID, now: datetime) -> Node:
        """에어컨의 (그 노드 타입) 슬롯을 점유한다 — 선점자 축출 + 신규 점유를 **한 트랜잭션**으로.

        인자는 전부 키워드 전용이고 순서는 **경계 → 식별자 → 나머지**다. 여기서 경계는
        `aircon_id` — 매장 술어가 그 값에서 파생되고(아래 스칼라 서브쿼리) 잠그는 순서의
        머리도 aircons 다. 순서 규칙과 "엔티티에도 있는 값을 왜 또 받나"의 정본은
        `ports/repositories/store_scope.py` 다. 이 슬롯에서 그 둘째 근거의 모양:
        `aircon_id` 는 `PATCH /dashboard/stores/{store_id}/aircons/{aircon_id}/nodes` 의
        **경로**에서 오고 `node_id` 는 **요청 본문**에서 온다 — 둘은 각각 클라이언트가
        주장하는 값이라, 슬롯이 그 쌍이 실제로 같은 매장 안인지를 술어로 검증한다.

        **왜 원자인가.** 전에는 usecase 가 `find_node_by_aircon_and_type`(조회) →
        `update_node_aircon(선점자, None)` → `update_node_aircon(신규, aircon)` 을 **세
        트랜잭션**으로 불렀다. 조회와 해제 사이가 TOCTOU 창이고(구 어댑터 주석이 이미
        인정하고 있었다), 그 창에서 둘 다 붙으면 부분 유니크
        `uq_nodes_active_aircon_type` 이 걸린다.

        ⭐ **경계 술어가 쓰는 문장 안에 있다.** 이 자리가 2026-07-31 S4 적대검수가 넘긴
        숙제였다. 읽기(`node_service.validate_for_pairing`)는 락 없는 **별도 트랜잭션
        셋**으로 검증하고, 쓰기는 `UPDATE nodes SET aircon_id=:a WHERE nodes.id=:n` 뿐이라
        허브·매장 술어도 hubs 행 락도 없었다. 그래서 이 순서가 성립했다:

            ① 페어링 검증 통과 (노드 N · 허브 H · 에어컨 A, 모두 매장 S)
            ② 허브 해제(`HubService.unregister`) 커밋 → `hubs.store_id = NULL`
               (N 은 아직 안 물렸으니 `unpair_all` 의 `aircon_id IS NOT NULL` 술어에
                안 걸린다)
            ③ 페어링 커밋 → **매장 없는 허브의 노드가 옛 매장 에어컨을 가리키는 행**
               (조회는 전부 hubs 를 조인하므로 화면에는 안 보인다)

        닫는 방식은 "읽고 비교"가 아니라 **질문을 좁히는 것**이다(설계문서 "경계는
        술어로 친다"). 이 원자는 검증과 **같은 질문**을 쓰는 문장의 WHERE 로 다시 던진다:

            "이 노드의 허브가 **그 에어컨의 매장**에 소속돼 있나"
            = nodes ⋈ hubs, `hubs.store_id = (select store_id from aircons where id = :a)`

        못 찾는 것이 곧 거절이다(`NODE_NOT_IN_STORE`) — 검증이 같은 조건에서 내는 코드와
        같다. 술어만으로는 부족해서 **hubs 행을 함께 잠근다**(`FOR SHARE`). 술어는 문장
        시작 시점의 커밋된 값만 보므로, 락이 없으면 해제와 겹친 트랜잭션이 옛 소속을
        읽고 통과한다. 락이 있으면 두 방향 다 닫힌다:

            해제가 먼저 락을 쥠 → 이 원자가 기다렸다가 **갱신된 행**으로 술어를 다시
                                  평가한다(READ COMMITTED 의 재평가) → 0행 → 거절
            이 원자가 먼저 쥠   → 해제가 기다렸다가 방금 물린 노드까지 보고 푼다
                                  (그 노드가 `unpaired_nodes` 반환 수에도 들어간다)

        `FOR UPDATE` 가 아니라 `FOR SHARE` 인 이유: 이 원자는 hubs 를 **안 바꾼다**.
        필요한 것은 "소속이 내 밑에서 안 바뀐다"뿐이라 동시 페어링끼리는 막지 않는다.

        ⚠️ **락 순서는 `aircons → hubs → nodes` 다. 이 슬롯이 그 순서의 정본이다** — 셋을
        다 잡는 자리가 여기 하나뿐이고, 나머지 경로는 부분열이다(`AirconRepository.delete`
        = aircons → nodes, 허브 해제 = hubs → nodes). 2026-08-02 전에는 이 원자가 nodes 를
        먼저 잡고 aircons 를 나중에(페어링 UPDATE 의 FK `FOR KEY SHARE`) 잡아
        `AirconRepository.delete` 와 **AB-BA** 였고, 매장 하나에서 에어컨 삭제와 페어링이
        겹치면 Postgres 가 한쪽을 죽였다(`deadlock detected` → 번역 없는 500). 지금은
        구현이 aircons 행을 `FOR KEY SHARE` 로 **먼저** 잡아 순서를 맞춘다.

        ⚠️ **그 순서는 결과로 재는 그물이 없다.** 데드락은 두 트랜잭션이 서로의 락을
        기다리는 **찰나**에만 성립해서, 순서를 되돌려도 대부분의 실행에서는 그냥 한쪽이
        기다렸다 성공한다 — 즉 초록으로 지나간다. 재려면 한쪽을 락 사이에서 멈춰 세워야
        하고, 그 자리는 슬롯 안이라 포트로는 못 잡는다. 그래서 그물은 구현 옆
        (`tests/integration/test_postgres_device_repositories_db.py`)에 두고, 여기에는
        **순서 자체를 계약으로 적는다.** 이 슬롯이나 `AirconRepository.delete` 의 문장
        순서를 바꾸는 사람은 이 문단을 먼저 읽어야 한다.

        ⭐ **페어링 축의 TOCTOU 는 2026-08-02 에 닫혔다.** 위 락은 `of=hubs` 라 **노드
        행을 안 잡는다.** 그래서 매장 축을 닫은 뒤에도 같은 모양의 창이 하나 남아 있었다:
        `NODE_ALREADY_PAIRED`(이미 **다른** 에어컨에 물린 노드는 거절)를 판정하는 곳이
        `node_service.validate_for_pairing` 하나뿐인데 그것이 락 없는 별도 트랜잭션이고,
        점유 UPDATE 는 `SET aircon_id=:a` 라 그 사이 바뀐 값을 **안 보고 덮어썼다** —
        즉 그 판정이 운영 경로 어디에서도 안 걸렸다. 지금은 점유 직전에 그 노드 행을
        `FOR UPDATE` 로 잡고 엔티티를 복원해 **`Node.pair_with` 에 묻는다.** 판정은
        엔티티가, 조율은 이 원자가, 저장은 어댑터가 한다.

        **슬롯 타입은 노드 자신이 정한다.** 구 `unpair_slot(aircon_id, node_type)` 은
        요청이 준 `node_type` 으로 슬롯을 비웠고, 그 값이 노드의 실제 타입과 같다는 것은
        앞선 검증(`PairingService.check_node` → NODE_TYPE_MISMATCH)이 보장했다. 여기서는
        잠근 노드 행의 `node_type` 을 그대로 쓰므로 그 보장이 필요 없다.

        **왜 이 원자는 `UnitOfWork` 로 안 접히나**(2026-08-02 판정). 접으려면 위 (1)
        (hubs 행 락 + 매장 경계)을 서비스가 표현할 수 있어야 하는데 그럴 슬롯이 없다.
        `HubRepository.find(store_id=…, hub_id=…)` 는 경계는 지지만 **락을 안 잡고**,
        애초에 R 슬롯은 `write_tx` 를 안 거쳐 UoW 의 주변 세션에 **합류하지 않는다**
        (`adapters/outbound/persistence/write_tx.py` 의 "주변 트랜잭션에 합류한다" 절).
        그 자리를 락 잡는 슬롯으로 새로 여는 것은 이 판의 범위 밖이라, **(3)만 엔티티를
        태웠다** — 위 결함은 그것으로 닫힌다.

        Args:
            now: 엔티티 시계. **`Node.pair_with(now=…)` 가 소비한다**(2026-08-02 전에는
                본문이 안 쓰는 죽은 인자였다). 다만 `nodes.updated_at` 에는 **닿지
                않는다** — 그 컬럼은
                하트비트(`announce`)와 같은 DB 시계여야 해서 저장소가 `now()` 를 찍는다
                (허브 U 와 같은 근거). P1-b 의 clock 규약(`app/common/clock.py` §6)이
                이 컬럼을 **DB 시계 유지**로 판정했다 — 앱 시계로의 "통일"은 예정된
                후속이 아니라 여기가 종착지다. 이 `now` 를 `nodes.updated_at` 까지
                잇지 마라: `announce` 는 계속 `func.now()` 라 한 컬럼이 두 시계로
                갈리고, 그 값은 DTO 없이 wire 로 직행한다(`dashboard_list_hubs.json`).
                (같은 판정이 위 `announce` docstring 에도 있다 — 둘은 같은 문장이다.)

        Returns:
            갱신된 행으로 재구성한 노드. 저장값 그대로다(표시 판정 없음).

        Raises:
            AppException(DeviceErrorCode.NODE_NOT_IN_STORE): 노드가 없거나, 그 허브가
                이 에어컨의 매장 소속이 아닐 때(허브가 미등록 상태로 돌아간 경우 포함).
                에어컨이 없을 때도 같다 — 술어의 스칼라 서브쿼리가 NULL 이 되어 아무 행도
                안 맞는다. 셋을 코드로 가르려면 경계를 읽고 비교해야 하는데, 그러면 이
                원자가 없애려는 창이 다시 열린다.
            AppException(DeviceErrorCode.NODE_ALREADY_PAIRED): 이미 **다른** 에어컨에
                물려 있을 때. `Node.pair_with` 가 낸다(같은 에어컨으로의 재페어링은
                멱등이라 통과한다). 이 예외가 나면 선점자 축출도 함께 롤백된다.
            AppException(DeviceErrorCode.AIRCON_NODE_SLOT_TAKEN): `uq_nodes_active_aircon_type`
                위반. 선점자 축출이 같은 트랜잭션 안으로 들어와 오늘은 **다른 세션과
                겹칠 때만** 도달한다.
        """
        ...

    def unpair_all(self, *, hub_id: UUID) -> int:
        """그 허브 밑 노드의 에어컨 연결을 **한 문장으로** 끊는다. 푼 수를 돌려준다.

        구 `HubRepository.release` 안에 있던 문장이다. 그 슬롯은 허브 한 행의 소속 해제와
        이 다건 해제를 한 메서드에 묶고 있었는데, 트랜잭션 경계가 어댑터에만 있어서 그랬다
        ("두 테이블을 한 트랜잭션" 이 "두 테이블을 한 메서드" 가 됐다). 이제 `UnitOfWork`
        가 그 묶음을 지므로 각자 제자리로 간다 —
        허브 쪽은 `HubRepository.update` + `Hub.release_from_store`, 노드 쪽이 여기다.

        **왜 `Node.unpair` 를 행마다 태우지 않나.** 그 메서드에 **판정이 없어서**다 —
        멱등이고 `aircon_id`·`updated_at` 을 대입할 뿐이라, 한 문장으로 해도 잃는 것이 없다.
        판정이 있는 전이라면 다건이어도 한 행씩 엔티티에 물어야 한다. 실물 반례가 형제
        슬롯에 있다: `claim_slot` 이 `Node.pair_with` 를 안 태우면서 그 판정
        (`NODE_ALREADY_PAIRED` — 이미 다른 에어컨에 물린 노드는 거절)을 **아무 데서도 안
        걸게** 됐다. 다건이냐가 아니라 **판정이 있느냐**가 기준이다.

        ⚠️ **반환값이 wire 계약이다.** 라우터가 `{"unpaired_nodes": n}` 으로 그대로
        내보낸다. 그래서 `-> bool` 이 아니라 `-> int` 이고, 술어에
        `aircon_id IS NOT NULL` 이 **필수**다 — 없으면 이미 풀려 있던 노드까지 세어
        "몇 개를 풀었나" 가 거짓이 된다.

        ⚠️ **잠그는 순서는 hubs → nodes 다.** 이 슬롯을 부르는 자리(허브 해제)는 그 앞에서
        허브 행을 이미 잠근 뒤여야 한다. 반대로 두면 `NodeRepository.claim_slot` 이
        (hubs 를 `FOR SHARE` 로 먼저 잡는다) 과 맞물려 데드락이 난다.

        Args:
            hub_id: 이 허브 밑의 노드가 대상이다. **매장 경계는 여기서 안 진다** —
                부르는 쪽이 허브를 경계와 함께 이미 잠갔다는 전제다.
        Returns:
            실제로 푼 노드 수(이미 풀려 있던 노드는 안 센다).
        """
        ...

    # ------------------------------------------------------------------ #
    # R                                                                    #
    # ------------------------------------------------------------------ #

    def find(self, node_id: UUID) -> Optional[Node]:
        """노드 하나를 찾는다. **매장 경계 인자가 없다** — 위 모듈 docstring(미해결 ③) 참조.

        복원은 **저장값 그대로**다(표시 판정 없음) — 이 결과가 페어링 검증·작업서 생성의
        입력이라, 표시용 `OFFLINE` 이 섞이면 그 판정이 오염된다. 오염이 실제로 무엇을
        깨뜨리는지는 `uq_nodes_active_aircon_type` 의 술어(`status in
        ('ONLINE','PROVISIONING')`)에 적혀 있다.
        """
        ...

    def find_by(self, *, mac_address: str) -> Optional[Node]:
        """MAC 자연키로 찾는다.

        **이 슬롯은 "이 키엔 UNIQUE 제약이 있다"는 주장이다.** 근거는
        `uq_nodes_mac_address` — 조건(`postgresql_where`) 없는 전면 유니크이고
        `mac_address` 는 NOT NULL 이라 `= :mac` 이 최대 1행을 보장한다. 그래서 구현은
        `.first()` 가 아니라 `.one_or_none()` 을 쓴다.

        ⚠️ **`(aircon_id, node_type)` 은 이 슬롯의 후보가 아니다.** 부분 유니크
        (`WHERE aircon_id is not null and status in ('ONLINE','PROVISIONING')`)라 술어
        **밖** 행은 같은 키로 여러 개 존재할 수 있다 — `find_by` 는 그 술어를 키에 담지
        못하므로 단건 보장이 깨진다. 구 `find_node_by_aircon_and_type` 이 그 모양이었고,
        그래서 슬롯이 아니라 원자 `claim_slot` 안으로 들어갔다.

        소비자: `NodeService.resolve_node_on_hub` — 명령을 보내기 전에 "그 MAC 의 노드가
        그 허브에 붙어 있나" 를 묻는다. 2026-08-04 까지는 호출자가 0이었고, 그때 이 슬롯을
        연 근거는 mac 이 이 테이블의 유일한 자연키이고 이 포트가 **이미 그것을 신원으로 쓰고
        있다**는 것이었다 — `announce` 의 충돌 대상(`index_elements=[mac_address]`)이 그 키다.
        (`tests/unit/test_orm_conventions.py` 의 `_EXPECTED_FIND_BY_DEFS` 재고 수를
        올리는 행위가 "유니크 근거를 확인했다"는 서명이다.)
        """
        ...

    def find_all(
        self,
        *,
        store_id: UUID,
        hub_id: UUID | Unset = UNSET,
        aircon_id: UUID | None | Unset = UNSET,
        node_type: NodeType | Unset = UNSET,
    ) -> list[Node]:
        """매장 안의 노드 목록. 구 `find_unassigned_nodes` 가 이 슬롯이다.

            store_id=UUID              그 매장에 소속된 허브의 노드만 (hubs 조인)
            aircon_id=UNSET (기본값)    aircon 술어 없음 — 매장의 노드 전부
            aircon_id=None             `aircon_id IS NULL` — 미배정 풀
            aircon_id=UUID             그 에어컨에 물린 노드
            hub_id=UUID                그 허브 아래 노드
            node_type=NodeType         그 종류만 (SENSOR_NODE / IR_NODE)

        **어휘 셋이 다 다르다** — `UNSET`(술어 없음) · `None`(SQL NULL) ·
        `ANY_STORE`(경계 없음). 근거는 `store_scope.py` 와 설계문서 R 슬롯 절의 3어휘 표.

        ⚠️ **`aircon_id` 의 기본값이 2026-08-01 에 `None` → `UNSET` 으로 바뀌었다.**
        전에는 기본값이 곧 `IS NULL`(미배정 풀)이라 `find_all(store_id=s)` 가 "미배정만"
        이었다. 지금은 "매장 전체"다. 미배정 풀을 원하는 자리는 `aircon_id=None` 을
        **명시**한다(`node_service.list_unassigned`). 이 판에서 유일한 의미 변경이다.

        **`nodes` 에 `store_id` 컬럼이 없어 경계는 hubs 조인 한 번이다.** 구
        `find_unassigned_nodes` 가 그렇게 했고 그 형태를 그대로 보존한다 — 조인을 없애려면
        컬럼을 늘리는 마이그레이션이 필요하고, 그건 미해결 ③ 의 결정 사항이다.

        **`**filters` 가 아니라 명시 키워드 인자다.** 설계문서 29행의 `**filters` 는
        *모양* 의 표기지 리터럴 `**kwargs` 지시가 아니다. kwargs 로 받으면
        `find_all(store_id=s, hub=x)` 오타가 **조용히 매장 전체를 반환**한다 — 경계 걸린
        조회에서 그건 사고다. 명시 인자면 같은 오타가 TypeError 로 즉사한다.

        **연 필터마다 근거(= 이미 그 축으로 거르는 조회 어댑터)**:
          · `aircon_id` — `postgres_device_queries.py:143`(`nodes.c.aircon_id == aircon_id`)
            · `:104`(`nodes.c.aircon_id.in_(aircon_ids)`)
          · `hub_id`   — `postgres_device_queries.py:170`
            (`select(nodes).where(nodes.c.hub_id == hub_id)`)
          · `node_type` — `postgres_control_zone_queries.py:44` ·
            `postgres_store_queries.py:487,620` · `postgres_telemetry_repository.py:243` ·
            `postgres_device_command_queries.py` (전부 `nodes.c.node_type == '…'`)

        **`None` arm 이 있는 것은 `aircon_id` 뿐이다.** 그 컬럼만 nullable 이고
        (`orm/device.py:101`), `hub_id`(`:102`)·`node_type`(`:105`)은 NOT NULL 이라
        `IS NULL` arm 이 **어떤 행에도 안 맞는다** — 항상 빈 목록인 arm 은 점유자 0인
        슬롯과 같은 함정이라 타입에서 뺀다.

        **`status` 축은 열지 않았다** — 수요는 있다(`postgres_device_command_queries` ·
        `postgres_store_queries.py:139`). 막는 것은 아래 표시 변환이다: 이 슬롯이 돌려주는
        `status` 는 lazy 오프라인 판정을 태운 **표시값**인데 술어는 **저장값** 에 걸린다.
        `status=ONLINE` 으로 걸러 놓고 `OFFLINE` 이 섞여 나오는 목록이 된다. 표시 갈래를
        조회 포트로 옮긴 뒤에나 열 수 있다.

        결과는 **표시용**이다 — 이 목록이 DTO 없이 그대로 응답 본문이 된다
        (`GET /dashboard/stores/{id}/nodes/unassigned`). 표시 갈래를 조회 포트로 옮기는
        것은 별건이다.

        **`store_id` 는 여전히 `UUID` 한 arm 뿐이다.** 필터를 여는 이 판에서 경계 arm
        (`None`/`ANY_STORE`)은 건드리지 않았다 — 그건 미해결 ③ 의 결정이고, 슬롯 개명과
        경계 변경을 같은 판에 섞지 않는다. 남은 창: 오늘 이 포트로는 "미등록 허브 아래
        노드"(`hubs.store_id IS NULL`)를 볼 수 없다.
        """
        ...

    # ------------------------------------------------------------------ #
    # U                                                                    #
    # ------------------------------------------------------------------ #

    def update(self, node_id: UUID, mutate: Callable[[Node], None]) -> Node:
        """대상을 잠그고 → 엔티티로 복원해 → `mutate` 를 먹이고 → 통짜로 되쓴다.

        5단계:
          1. `SELECT … WHERE id = :id FOR UPDATE` — 0행이면 즉시 NODE_NOT_FOUND.
          2. 잠근 행 → 엔티티 복원. **저장값 그대로** — 표시 판정 금지.
          3. `mutate(entity)`.
          4. 통짜 UPDATE + `RETURNING *`.
          5. 그 행으로 엔티티를 재구성해 반환.

        **잠정 원자였던 `unpair` 가 여기로 내려왔다.** 설계 배치표는 `unpair(id, *, now)`
        를 "잠정 원자"로 두고 그 이유를 하나만 적었다 — 어댑터의 행→엔티티 변환이 표시용
        `effective_status` 를 `status` 자리에 구워서, 통짜 UPDATE 가 그 표시값을 DB 에
        굳히면 `uq_nodes_active_aircon_type`(술어 `status in ('ONLINE','PROVISIONING')`)
        에서 빠져 같은 슬롯에 노드 둘이 앉는다는 것. **그 전제가 P1-c 로 사라졌다**
        (`b05df23` — `to_node`(복원)와 `to_displayed_node`(표시)가 갈렸고, 정본 복원은
        저장값 그대로다). 남은 것은 단일 행 read-modify-write 뿐이고 그건 U 의 정의다.
        경쟁이 없는데 원자로 두면 "이건 왜 원자지"라는 질문이 영원히 남는다.

        ⚠️ **`updated_at` 만 엔티티 값이 아니라 DB 시계다.** 4단계가 그 컬럼에 `now()` 를
        찍으므로, `mutate` 가 엔티티 메서드에 준 `now` 는 `nodes.updated_at` 에 도달하지
        않는다(반환 엔티티도 `RETURNING` 행이라 DB 시계 값을 든다). 같은 컬럼을
        하트비트(`announce`)가 이미 `now()` 로 찍고 있고 그 값이 DTO 없이 wire 로 나가기
        때문이다 — 한 컬럼이 두 시계로 갈리는 것을 막는다(허브 U 와 같은 결정).

        **매장 경계 인자가 없다** — 위 모듈 docstring(미해결 ③) 참조. 구
        `update_node_aircon(node_id, None)` 도 경계가 없었으므로 이 슬롯화는 그 자리를
        넓히지도 좁히지도 않는다.

        **`mutate` 계약 — 엔티티 메서드만 부른다.** 콜백이 도는 동안 1단계의 행 락이
        유지된다. 콜백 안에서 저장소를 조회하거나 MQTT 를 발행하면 그 왕복·네트워크
        시간만큼 락이 잡힌다. 다만 **콜백이 도메인 예외를 내는 것은 계약 안이다** —
        해제(`node_service.unpair`)가 "이 에어컨에 물려 있나"를 그 자리에서 판정한다.
        그 판정이 락 안으로 들어오면서 구 흐름의 find→update TOCTOU 창이 사라졌다.

        반환형은 `-> Node` 고정이다(`Optional` 금지) — 부재는 None 이 아니라 예외로 말한다.

        Raises:
            AppException(DeviceErrorCode.NODE_NOT_FOUND): 대상 행이 없을 때.
            그 밖: `mutate` 가 던진 도메인 예외는 그대로 올라가고, UPDATE 는 발행되지 않는다.
        """
        ...
