"""ports · Repository — 노드(`nodes`) 한 행의 알림·슬롯 점유·되찾기·전이 계약.

몸통은 비어 있다. 이 파일이 지는 것은 슬롯의 계약뿐이고 SQL 은 구현 어댑터
(`adapters/outbound/persistence/repositories/postgres_node_repository.py`)가 진다. 허브·에어컨은
포트를 따로 진다 — 표준 CRUD 슬롯(find/find_by/find_all/create/update/delete)은 엔티티당
한 세트라, 셋이 한 클래스에 있으면 이름이 충돌해 슬롯화 자체가 성립하지 않는다.

여는 자리는 원자 다섯(`announce`·`claim_slot`·`unpair_all`·`attach`·
`delete_if_unreported`), R 넷(`find`·`find_by`·`find_all`·`list_member_macs`), U
하나다. `create`·`delete` 슬롯은 없다:

- **C 없음** — 노드 행은 사람이 만들지 않는다. 현장 장비가 스스로 리포트할 때
  `announce`(upsert)가 유일 생성 경로다. `create` 를 열면 그 두 번째 생성 경로가
  `uq_nodes_mac_address` 를 두고 경쟁한다(허브와 같은 근거). NOTE(2026-09-21) 사람이
  만드는 경로가 하나 더 생겼다 — `attach` 다. 이름을 `create` 로 두지 않은 이유는
  단순 삽입이 아니라 "이미 있으면 판정해서 갈래를 고르는" 원자라서다(아래 그 슬롯
  docstring — 허브 화이트리스트 설계 §6).
- **D 없음** — 노드를 지우는 사람의 창구가 없었다. 에어컨에서 떼는 것은 삭제가 아니라
  U 이고, 부모가 사라질 때의 일괄 해제는 `AirconRepository.delete`(정본 D) 안과 이
  포트의 `unpair_all` 에 있다(후자가 허브 해제 쪽 몫이다 — 아래 그 슬롯 docstring).
  NOTE(2026-09-21) `delete_if_unreported` 가 첫 사람 창구 D 다 — 배치 실수를 되돌리는
  좁은 문(미보고 행만)이라 일반 삭제와 성격이 달라 이름을 `delete` 로 통일하지 않았다.

**점유자 0인 슬롯을 선언하지 않는다** — 다음 사람이 집어드는 함정이다.

**`nodes` 에 `store_id` 컬럼이 없다.** 그래서 매장 경계는 hubs 조인 한 번이고, 이 포트
안에서 자리가 셋으로 갈린다:

    find_all(*, store_id=…)   hubs 조인으로 경계를 건다 (선택 필터 기본값은 `UNSET` 이고
                              `None` 은 SQL NULL 이다 — 그 슬롯 docstring 참조)
    claim_slot(...)           **쓰는 문장의 WHERE 에** hubs 조인 + 매장 술어를 넣는다
    find(id) · update(id, …)  경계 인자가 없다 — 미해결 ③ 이 아직 안 닫혔다

마지막 줄은 오늘 상태의 정직한 기록이지 승인이 아니다. 그 둘의 호출자는 페어링 검증
(`node_service.validate_for_pairing`)과 해제(`node_service.unpair`)이고, 라우터가 경로에
받는 `store_id` 는 어느 쪽에도 전달되지 않는다(`dashboard_router` 의 페어링·해제 두
엔드포인트). 포트에 경계 arm 을 다는 것은 미해결 ③ 의 결정(`nodes` 에 컬럼을 두느냐,
조인을 포트가 지느냐)이 난 뒤의 별건이다.

**부모가 사라질 때의 노드 해제는 부모 쪽 쓰기와 같은 트랜잭션이어야 한다.** 갈리면 그
틈에 페어링이 껴서, 에어컨 쪽은 FK(NO ACTION)가 DELETE 를 막고(번역 없는 500) 허브 쪽은
"매장에서 떨어진 허브의 노드가 옛 매장 에어컨을 가리키는" 행이 남는다(조회가 전부 hubs
를 조인하므로 화면에는 안 보인다). 그 트랜잭션을 지는 자리는 둘로 갈린다 — 허브 쪽은
`HubService.unassign` 의 `UnitOfWork` 블록이 지고 노드 문장이 이 포트의 `unpair_all`
이며(그래서 `HubService` 가 이 포트를 받는다), 에어컨 쪽은 `AirconRepository.delete` 가
자기 안에 들고 있다. 그 비대칭의 근거는 그쪽 docstring 의 락 순서 문단이다.

NOTE **R 단건 슬롯의 `for_update` 는 계약만 열려 있다.** 켜는 호출부가 없고, 이 포트의
구현은 R 슬롯이 `UnitOfWork` 의 주변 세션에 합류하지 않아 오늘은 켜도 락이 슬롯 밖으로
살아남지 않는다 — 근거는 `find` docstring.
"""

from datetime import datetime
from typing import Callable, Optional, Protocol, runtime_checkable
from uuid import UUID

from app.core.domain.models.device.enums.node_type import NodeType
from app.core.domain.models.device.node import Node
from app.core.ports.contracts.hub_whitelist import NodeAttachFacts, NodeMacView, NodeUnplacement
from app.core.ports.repositories.store_scope import UNSET, Unset


# runtime_checkable: 구조적 타이핑(덕 타이핑)이라 어댑터가 명시적 상속 없이도
# 이 계약을 만족하는지 isinstance로 런타임 검증 가능 — DI 배선 시 계약 위반 조기 발견용.
@runtime_checkable
class NodeRepository(Protocol):
    # ------------------------------------------------------------------ #
    # 원자                                                                 #
    # ------------------------------------------------------------------ #

    def announce(self, node: Node) -> Optional[Node]:
        """노드가 자기를 알린다 — hub_id 아래 노드를 mac_address 기준으로 멱등 생성/갱신한다.

        **계약 변경(허브 화이트리스트 설계 §3 D8).** 기존 행의 허브가 다르거나
        (사람이 이미 다른 허브 밑에 배치해 뒀다면) 이 반환이 `None` 이다 — **존재
        보장(get-or-create)이 소속(hub_id)까지 덮지는 않는다.** 이 예외는 어댑터 SQL
        에 사는 규칙이다: 포트를 보는 사람이 SQL 을 안 열어 봐도 이 사실을 알아야
        한다. 그 판정을 번역하는 것은 호출부(`DeviceAssignmentService.upsert_node`)의
        몫이다 — `NODE_HUB_MISMATCH` 로 옮기고 `node_report_hub_mismatch` 로그를
        남긴다(§8.4). 다른 허브가 이미 주인이 아니면(처음 보는 MAC, 또는 같은 허브가
        보낸 재보고) 지금까지처럼 `Node` 를 돌려준다.

        **왜 C 슬롯이 아니라 원자인가 — 못 쪼개서가 아니라 왕복 때문이다.**
        노드도 자기가 처음인지 모른다. 처음 보는 MAC 이면 최초 등록, 아는 MAC 이면
        살아있음 기록 + 재보고 정정을 한 문장이 함께 진다.

        NOTE **쪼갤 수는 있다.** `find_by(mac_address)` → 없으면 `create`, 있으면
        `update` 로 갈리고 동시 리포트 경쟁은 `uq_nodes_mac_address` 가 잡는다.
        그렇게 하면 `ReportingDevice.mark_seen` 이 운영 경로에 서고 아래 INSERT/ON CONFLICT
        비대칭도 코드로 갈린다. **안 쪼개는 이유는 왕복 수다** — MQTT 리포트마다 두드리는
        고빈도 경로라 1회가 2회가 된다. 은수 판단: 유지.
        `UnitOfWork` 로도 안 접힌다 — 트랜잭션 경계 문제가 아니다.

        NOTE 쪼개든 안 쪼개든 **위반은 조용히 사라진다.** 유일 호출부인
        `report_service.process_report` 가 자동등록 실패를 `warning` 으로 삼키므로
        (치명적이지 않다는 판단) **위반이 곧 센서 리딩 유실**이다. 그 성질은 여기서
        바꾸지 않는다.

        **엔티티를 받는다** — 허브 `announce` 와 같은 근거다. 스칼라를 받으면
        `Node.provision` 이 운영 경로에 서지 못하고, 그러면 펌웨어가 보낸 `node_type`
        원시값이 어휘 검증 없이 SQL 까지 간다. 그 팩토리의 `NodeType(node_type)` 이
        거르는 자리다.

        **INSERT 와 ON CONFLICT 는 비대칭이다** — 엔티티를 통째로 되쓰지 마라.
        갱신하는 것은 "살아 있음이 바꾸는 것"과 "재보고가 정정하는 것"이다:
        `hub_id`·`node_type`·`firmware_version`·`status`·`last_seen_at`·`updated_at`.
        `aircon_id`(페어링)·`install_location`·`setpoint_offset`·`name`·`created_at` 은
        운영자가 정한 값이라 하트비트가 덮으면 안 된다.

        NOTE **엔티티가 들고 온 시각 세 개는 무시된다** — 그 자리는 DB 시계(`now()`)이고
        `app/common/clock.py` §6 판정이 `nodes.updated_at` 을 DB 시계 유지로 못박았다.
        허브 `announce` 와 동형이며, 근거는 그쪽 docstring 에 자세하다.

        Returns:
            갱신·생성된 노드. **다른 허브가 이미 주인이면 `None`**(위 계약 변경).

        Raises:
            ValueError: `node_type` 이 `SENSOR_NODE`/`IR_NODE` 밖이면 **엔티티 생성 시점**에
                터진다(`Node.provision` 의 `NodeType(...)`) — SQL 까지 가지 않는다. 펌웨어
                원시값이 그대로 흘러오므로 도달 가능하고, 유일 호출부
                `report_service.process_report` 가 `warning` 으로 삼키므로 결과는 센서
                리딩 유실이다.
            sqlalchemy.exc.IntegrityError: `hub_id` 가 실재하지 않는 허브를 가리키면(FK)
                번역되지 않고 전파된다. 정상 경로에서는 호출측(도메인 서비스)이 허브 존재를
                먼저 확인하므로 실질적으로 발생하지 않는다.
        """
        ...

    def attach(
        self,
        *,
        store_id: UUID,
        hub_id: UUID,
        mac_address: str,
        decide: Callable[[NodeAttachFacts], Node],
    ) -> Node:
        """관리자가 노드를 이 허브 밑에 배치한다 — 판정은 콜백에 맡기는 원자.

        **왜 원자인가.** 배치는 사실을 락 안에서 함께 봐야 한다 — 그 MAC 의 기존
        행(있다면 어느 허브 것인지), 그리고 이 허브 밑 멤버 전체. 조회와 판정을 갈라
        두 왕복으로 하면 그 사이에 다른 배치가 끼어 한도를 두 배로 넘길 수 있다
        (허브 화이트리스트 설계 §12 "동시 배치 경합").

        NOTE **최종 검수 정정(B) — 매장 경계를 이 원자 안에서 닫는다.** 처음엔
        `store_id` 를 안 받고 "호출부(usecase)가 `hub_repository.find(store_id, hub_id)`
        로 이미 확인했다"는 전제로만 지었는데, 그 확인과 이 원자의 락 획득 사이에
        다른 트랜잭션이 허브를 다른 매장으로 옮기면(`HubService.assign`/`unassign`)
        옛 `store_id` 요청이 다른 매장의 허브 상태를 바꾸는 창이 있었다. 그래서 이제
        `hubs` 락 술어에 `store_id` 를 함께 건다 — `HubService.unassign`/`assign` 도
        같은 `hubs` 행을 `FOR UPDATE` 로 잠그므로 두 경로가 직렬화된다.

        NOTE **최종 검수 결정(C) — 같은 매장 안의 이동을 지원한다.** 대상 MAC 이 이미
        다른 허브에 있으면, 그 다른 허브도 함께(`id` 오름차순으로) 잠그고 그 허브의
        `store_id` 를 `NodeAttachFacts.existing_hub_store_id` 로 `decide` 에 실어
        넘긴다. `decide` 가 "같은 매장이니 옮긴다"고 판단하면(같은 `id`, 다른
        `hub_id` 를 돌려주면) 이 원자는 `INSERT` 대신 `UPDATE` 한 문장으로 `hub_id`
        만 바꾼다 — 행·이력·에어컨 페어링은 그대로다. 자세한 락 순서·낡은-엿봄 처리는
        구현 파일의 docstring 이 진다.

        구현 순서(설계 §6, 2단계 정리 + 검수 정정 #2·최종 검수 정정 B·최종 검수 결정 C):
        대상 MAC 의 기존 `hub_id` 를 잠금 없이 엿본다 → target(과 다르면 엿본 허브도)
        `id` 오름차순 `FOR UPDATE`(`id`·`store_id` 술어) → 대장 존재 확인 → 그 MAC 의
        `devices` 행 `FOR SHARE`(재판정용 재잠금) → 그 MAC 의 `nodes` 행 `FOR UPDATE`
        → 이 허브 밑 멤버 전체(대장 조인, 폐기 포함 — **안 거른다**) → `decide(facts)`
        → 그 결과로 멱등이면 무시, 이동이면 `UPDATE`, 신규면
        `INSERT … ON CONFLICT (mac_address) DO NOTHING`.
        **판정은 이 포트가 안 진다** — `decide` 콜백(정본은 `NodePlacementService.attach`)이
        사실을 보고 반환할 `Node` 를 정하거나 도메인 예외를 던진다. "몇 명이 활성인가"도
        이 포트가 안 센다 — `HubWhitelistService.addresses_of(facts.members)` 의 길이가
        유일한 셈법이고, 그 계산은 `decide` 콜백 쪽(도메인)에 산다(포트 `NodeAttachFacts`
        docstring — 셈법이 포트와 도메인 두 곳에 갈리지 않게 하는 2단계 정리).

        **`devices` 행 재잠금(검수 #2, 2단계 검수 정정).** 배치 앞단의 `RegistryGate`
        가 이 원자보다 먼저, 잠금 없는 별도 트랜잭션에서 폐기 여부를 읽는다 — 그 판정과
        이 원자의 락 획득 사이에 다른 트랜잭션이 같은 물건을 폐기하면 이미 폐기된 물건이
        배치될 수 있는 창이 있었다. 이 슬롯은 대장 행을 `FOR SHARE` 로 **다시** 잠그고
        그 자리에서 읽은 `retired_at` 을 `NodeAttachFacts.device_retired` 에 실어
        `decide` 콜백에 넘긴다 — 폐기 판정 자체는 여전히 도메인(`decide`)이 진다, 이
        슬롯은 잠근 사실만 나른다. `FOR SHARE` 를 고른 이유는 폐기 쪽
        (`RetireDeviceUsecase` → `DeviceRepository.update`)이 같은 행을 `FOR UPDATE`
        로 잠그므로 그것과는 충돌해 직렬화되면서(원하는 것), 서로 다른 MAC 을 동시에
        배치하는 흔한 경로끼리는 충돌하지 않기 때문이다. 폐기 쪽 코드는 고칠 필요가
        없다 — 이 슬롯의 락이 두 경로를 직렬화하므로 어느 쪽이 먼저 커밋해도 그 뒤
        커밋되는 트랜잭션은 갱신된 값을 본다.

        **`ON CONFLICT DO NOTHING` 이고 0행이면 `NODE_PLACEMENT_CONFLICT` 다.** 그 MAC 이
        아직 어디에도 없다고 두 트랜잭션이 동시에 판단해 각자 새 행을 `INSERT` 하려는
        경합(0행 락 반증 — 없는 키를 잠가도 잠기지 않는다는 것이 포트 전반의 실측이다)을
        `uq_nodes_mac_address` 가 막고, 진 쪽의 INSERT 는 조용히 0행이 된다. 그 0행을
        번역하는 것은 이 슬롯이다 — 도메인은 "경합에서 졌다"만 알면 된다.

        Args:
            store_id: 그 허브가 속해야 하는 매장 — 경계. 락 술어에 직접 걸려 이 원자
                자신이 재확인한다(위 NOTE B).
            hub_id: 배치 대상 허브.
            mac_address: 배치할 노드의 MAC(대장 표기 그대로).
            decide: `NodeAttachFacts` (기존 행·허브 멤버 전체)를 보고 저장할 `Node` 를
                정하는 콜백. 도메인 예외를 던지면 이 원자는 아무것도 안 쓰고 롤백한다.

        Returns:
            `decide` 가 돌려준 `Node` — 새로 배치됐거나, 이미 그 허브 밑이라 그대로
            돌아온 기존 행(멱등)이거나, 같은 매장의 다른 허브에서 옮겨진 행(최종 검수
            결정 C)이다. 이동 여부·옛 허브는 이 포트가 아니라
            `NodePlacementService.attach` 의 반환값(`NodePlacementOutcome`)이 싣는다 —
            이 포트는 `decide` 콜백과의 계약(`Node` 하나)을 그대로 지킨다.

        Raises:
            AppException(DeviceErrorCode.HUB_NOT_FOUND): `hub_id` 가 실재하지 않거나
                `store_id` 가 안 맞으면(락이 0행) — 호출측 usecase 가 먼저 확인하지만,
                그 확인과 이 락 사이의 경합(허브가 다른 매장으로 옮겨짐)은 이 재확인만
                잡는다.
            AppException(DeviceErrorCode.NODE_PLACEMENT_CONFLICT): 같은 MAC 을 두 허브가
                동시에 배치해 이 트랜잭션의 INSERT 가 0행일 때(위 문단), 또는 엿본
                기존 허브가 낡아 우리가 안 잠근 허브를 가리킬 때(구현 파일 docstring).
            그 밖: `decide` 가 던진 도메인 예외가 그대로 올라간다(예: **다른 매장**의
                다른 허브에 이미 있으면 `NODE_PLACED_ON_OTHER_HUB`·
                `HUB_NODE_LIMIT_EXCEEDED`).
        """
        ...

    def delete_if_unreported(
        self, *, store_id: UUID, hub_id: UUID, node_id: UUID
    ) -> Optional[NodeUnplacement]:
        """배치 실수를 되돌린다 — **한 번도 보고하지 않은 행에 한해서만** 지운다.

        구현 순서(설계 §6, 2단계 검수 정정 #3·최종 검수 정정 B): `hubs` 행
        `id`·`store_id` 술어로 `FOR UPDATE`(0행이면 `HUB_NOT_FOUND`) → 대상 `nodes` 행
        `FOR UPDATE` → `last_seen_at IS NULL` 이고 `sensor_readings`·`device_commands`·
        `work_order_devices` 에 그 `node_id` 참조가 없으면 DELETE, 아니면 아무것도 안
        바꾸고 `None`. 셋은 `nodes.id` 를 참조하는 FK 전부다(`work_order_devices.node_id`
        는 `ON DELETE SET NULL` 이라 DB 는 삭제를 막지 않지만, 그러면 작업서의 노드
        연결 이력이 조용히 사라진다). "지워도 되나"(이력 있음/없음) 판정은 이 슬롯이
        지는 이유는 그것이 곧 "그 행이 흔적을 남겼나"라는 저장소 상태 질문이라서다 —
        도메인은 그 답(있다/없다)만 받아 `NODE_ALREADY_REPORTED` 로 번역한다
        (`NodePlacementService.unplace`). **매장 경계 실패는 다르다** — `None` 이 아니라
        `AppException(HUB_NOT_FOUND)` 를 그 자리에서 던진다(아래 NOTE).

        NOTE **최종 검수 정정(B) — 매장 경계를 이 원자 안에서 닫는다.** 처음엔 `hub_id`
        하나만 받고 "그 노드가 이 허브 밑에 있다는 것과 매장 경계는 호출부(usecase)가
        이미 확인했다"는 전제로 `hubs` 행을 아예 안 잠갔는데, 그 확인과 `nodes` 행
        삭제 사이에 다른 트랜잭션이 허브를 다른 매장으로 옮기면 옛 `store_id` 요청이
        다른 매장의 노드를 지울 수 있는 창이 있었다. 이제 `hubs` 행을 먼저
        `id`·`store_id` 술어로 `FOR UPDATE` 잠근다 — 락 순서는 `claim_slot`(정본,
        aircons → hubs → nodes)의 부분열(hubs → nodes)이라 데드락 방향이 안 바뀐다.

        Args:
            store_id: 그 허브가 속해야 하는 매장 — 경계. 이 원자 자신이 락 술어로
                재확인한다(위 NOTE B) — 부르는 쪽이 먼저 확인했어도 다시 잰다.
            hub_id: 그 노드가 있어야 하는 허브.
            node_id: 지울 대상.

        Returns:
            지웠으면 그 행의 `NodeUnplacement`(끊긴 `aircon_id` 포함), 이력이 있어 못
            지웠으면 `None`.

        Raises:
            AppException(DeviceErrorCode.HUB_NOT_FOUND): `hub_id` 가 실재하지 않거나
                `store_id` 가 안 맞으면.
        """
        ...

    def list_member_macs(self, hub_id: UUID) -> tuple[NodeMacView, ...]:
        """이 허브 밑의 노드 전체 — MAC 과 폐기 여부(대장 조인). **판정하지 않는다.**

        NOTE **2026-09-21 정정 — 폐기 제외를 여기서 하지 않는다.** 처음엔 이 슬롯이
        `devices.retired_at IS NULL` 로 미리 걸러 `tuple[str, ...]` 을 돌려주게 했는데,
        그러면 "폐기 제외" 규칙이 이 SQL 과 `HubWhitelistService.addresses_of` 두 곳에
        갈린다 — 한쪽만 고치는 사고가 나는 자리다(`registry_gate` 가 이미 겪은 것과 같은
        모양). 그래서 이 슬롯은 **원문 그대로**(폐기 포함) `NodeMacView` 로 돌려주고,
        폐기 제외·canonical 소문자·정렬은 전부 `addresses_of` 한 곳에서만 한다. 대장
        조인은 여전히 필요하다 — `retired` 필드를 채우려면 `devices.retired_at` 을 봐야
        하기 때문이다.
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

        **왜 원자인가.** 슬롯 조회(선점자 찾기) → 선점자 해제 → 신규 점유가 갈리면 조회와
        해제 사이가 TOCTOU 창이고, 그 창에서 둘 다 붙으면 부분 유니크
        `uq_nodes_active_aircon_type` 이 걸린다.

        **경계 술어가 쓰는 문장 안에 있다.** 페어링 검증
        (`node_service.validate_for_pairing`)은 락 없는 **별도 트랜잭션 셋**이라, 쓰기가
        `UPDATE nodes SET aircon_id=:a WHERE nodes.id=:n` 뿐이면 허브·매장 술어도 hubs 행
        락도 없어 이 순서가 성립한다:

            ① 페어링 검증 통과 (노드 N · 허브 H · 에어컨 A, 모두 매장 S)
            ② 허브 해제(`HubService.unassign`) 커밋 → `hubs.store_id = NULL`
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

        NOTE **락 순서는 `aircons → hubs → nodes` 다. 이 슬롯이 그 순서의 정본이다** — 셋을
        다 잡는 자리가 여기 하나뿐이고, 나머지 경로는 부분열이다(`AirconRepository.delete`
        = aircons → nodes, 허브 해제 = hubs → nodes). 구현이 aircons 행을 `FOR KEY SHARE`
        로 **먼저** 잡아 순서를 맞춘다. nodes 를 먼저 잡고 aircons 를 나중에(페어링
        UPDATE 의 FK `FOR KEY SHARE`) 잡으면 `AirconRepository.delete` 와 **AB-BA** 이고,
        매장 하나에서 에어컨 삭제와 페어링이 겹치면 Postgres 가 한쪽을 죽인다
        (`deadlock detected` → 번역 없는 500. 2026-08-02 실측으로 확인한 실패다).

        NOTE **그 순서는 결과로 재는 그물이 없다.** 데드락은 두 트랜잭션이 서로의 락을
        기다리는 **찰나**에만 성립해서, 순서를 되돌려도 대부분의 실행에서는 그냥 한쪽이
        기다렸다 성공한다 — 즉 초록으로 지나간다. 재려면 한쪽을 락 사이에서 멈춰 세워야
        하고, 그 자리는 슬롯 안이라 포트로는 못 잡는다. 그래서 그물은 구현 옆
        (`tests/integration/test_postgres_device_repositories_db.py`)에 두고, 여기에는
        **순서 자체를 계약으로 적는다.** 이 슬롯이나 `AirconRepository.delete` 의 문장
        순서를 바꾸는 사람은 이 문단을 먼저 읽어야 한다.

        **점유 판정은 엔티티가 진다.** 위 (1)의 락은 `of=hubs` 라 **노드 행을 안 잡으므로**,
        점유 직전에 그 노드 행을 `FOR UPDATE` 로 다시 잠그고 엔티티를 복원해
        `Node.pair_with` 에 묻는다. 그 잠금이 없으면 매장 축과 같은 모양의 창이 페어링 축에
        남는다 — `NODE_ALREADY_PAIRED`(이미 **다른** 에어컨에 물린 노드는 거절)를 판정하는
        곳이 락 없는 별도 트랜잭션(`node_service.validate_for_pairing`) 하나뿐이고, 점유
        UPDATE 가 `SET aircon_id=:a` 면 그 사이 바뀐 값을 안 보고 덮어써서 그 판정이 운영
        경로 어디에서도 안 걸린다. 판정은 엔티티가, 조율은 이 원자가, 저장은 어댑터가 한다.

        **슬롯 타입은 노드 자신이 정한다.** 요청이 준 `node_type` 으로 슬롯을 비우면 그
        값이 노드의 실제 타입과 같다는 것을 앞선 검증
        (`PairingService.check_node` → NODE_TYPE_MISMATCH)에 기대게 된다. 여기서는 잠근
        노드 행의 `node_type` 을 그대로 쓰므로 그 보장이 필요 없다.

        **왜 이 원자는 `UnitOfWork` 로 안 접히나.** 접으려면 위 (1)
        (hubs 행 락 + 매장 경계)을 서비스가 표현할 수 있어야 하는데 그럴 슬롯이 없다.
        `HubRepository.find(store_id=…, hub_id=…)` 는 경계는 지지만 **락을 안 잡고**,
        애초에 R 슬롯은 `write_tx` 를 안 거쳐 UoW 의 주변 세션에 **합류하지 않는다**
        (`adapters/outbound/persistence/write_tx.py` 의 "주변 트랜잭션에 합류한다" 절).
        접으려면 먼저 락 잡는 허브 슬롯이 있어야 하고, 그때까지 경계 락은 이 원자 안에
        남는다.

        Args:
            now: 엔티티 시계. **`Node.pair_with(now=…)` 가 소비한다.** 다만
                `nodes.updated_at` 에는 **닿지 않는다** — 그 컬럼은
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
                이 에어컨의 매장 소속이 아닐 때(허브가 미할당 상태로 돌아간 경우 포함).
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

        허브 해제의 노드 쪽 문장이다. 허브 한 행의 소속 해제는
        `HubRepository.update` + `Hub.release_from_store` 가 지고, 둘을 한 트랜잭션으로
        묶는 것은 `HubService.unassign` 의 `UnitOfWork` 블록이다 — 저장소가 두 테이블을
        한 메서드에 들지 않아도 되는 이유다.

        **왜 `Node.unpair` 를 행마다 태우지 않나.** 그 메서드에 **판정이 없어서**다 —
        멱등이고 `aircon_id`·`updated_at` 을 대입할 뿐이라, 한 문장으로 해도 잃는 것이 없다.
        판정이 있는 전이라면 다건이어도 한 행씩 엔티티에 물어야 한다. 형제 슬롯이 그 반례를
        든다: `claim_slot` 이 `Node.pair_with` 를 안 태우면 그 판정
        (`NODE_ALREADY_PAIRED` — 이미 다른 에어컨에 물린 노드는 거절)이 **아무 데서도 안
        걸린다.** 다건이냐가 아니라 **판정이 있느냐**가 기준이다.

        NOTE **반환값이 wire 계약이다.** 라우터가 `{"unpaired_nodes": n}` 으로 그대로
        내보낸다. 그래서 `-> bool` 이 아니라 `-> int` 이고, 술어에
        `aircon_id IS NOT NULL` 이 **필수**다 — 없으면 이미 풀려 있던 노드까지 세어
        "몇 개를 풀었나" 가 거짓이 된다.

        NOTE **잠그는 순서는 hubs → nodes 다.** 이 슬롯을 부르는 자리(허브 해제)는 그 앞에서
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

    def find(self, node_id: UUID, *, for_update: bool = False) -> Optional[Node]:
        """노드 하나를 찾는다. **매장 경계 인자가 없다** — 위 모듈 docstring(미해결 ③) 참조.

        복원은 **저장값 그대로**다(표시 판정 없음) — 이 결과가 페어링 검증·작업서 생성의
        입력이라, 표시용 `OFFLINE` 이 섞이면 그 판정이 오염된다. 오염이 실제로 무엇을
        깨뜨리는지는 `uq_nodes_active_aircon_type` 의 술어(`status in
        ('ONLINE','PROVISIONING')`)에 적혀 있다.

        `for_update` — 축은 `StoreRepository.find` 와 같다:
          · **`True` 는 "고칠 셈으로 읽는다"는 뜻이다.** 읽은 값으로 판정해 곧 그 행을
            고칠 자리라면 켠다. 끄고 읽으면 두 문장 사이에 남이 그 행을 바꿀 수 있다.
          · **`UnitOfWork` 안에서만 뜻이 있다.** 밖에서 켜면 읽기 세션이 그 자리에서
            끝나며 락이 풀려, 잠근 적 없는 것과 같아진다. 경계를 여는 것은 usecase 다.
          · **켜면 안 고칠 행도 커밋까지 잠근다.** 판정이 거짓으로 나 쓰기를 안 해도 락은
            남는다 — 읽고 끝낼 자리에는 켜지 마라.

        NOTE **오늘 켜는 호출부가 없고, 켜도 락이 이 슬롯 밖으로 살아남지 않는다.** 이
        포트의 구현은 R 슬롯을 `session_factory()` 로 직접 열어 `UnitOfWork` 의 주변
        세션에 **합류하지 않는다**(`adapters/outbound/persistence/write_tx.py` 의 "주변
        트랜잭션에 합류한다" 절 — 합류는 `read_tx`·`write_tx` 를 거치는 슬롯에서
        일어난다). 즉 두 번째 축이 오늘은 어느 호출부에서도 만족되지 않는다. 인자는
        계약을 먼저 열어 둔 것이고, 켜기 전에 고칠 것은 호출부가 아니라 그 세션 배선이다.

        NOTE **행이 아직 없는 자리는 이 인자로 안 닫힌다.** 0행을 매치한
        `SELECT … FOR UPDATE` 는 아무것도 잠그지 않는다(2026-08-06 실 DB 반증 — A 가 없는
        키를 `FOR UPDATE` 로 잡은 뒤 B 가 같은 키를 INSERT 해도 막히지 않는다. 0.00s,
        대조군은 5초 대기). 노드의 생성 경로는 `announce` 하나뿐이고 그 경쟁을 하나로
        고정하는 것은 이 인자가 아니라 `uq_nodes_mac_address` 다.
        """
        ...

    def find_by(self, *, mac_address: str, for_update: bool = False) -> Optional[Node]:
        """MAC 자연키로 찾는다.

        **이 슬롯은 "이 키엔 UNIQUE 제약이 있다"는 주장이다.** 근거는
        `uq_nodes_mac_address` — 조건(`postgresql_where`) 없는 전면 유니크이고
        `mac_address` 는 NOT NULL 이라 `= :mac` 이 최대 1행을 보장한다. 그래서 구현은
        `.first()` 가 아니라 `.one_or_none()` 을 쓴다.

        NOTE **`(aircon_id, node_type)` 은 이 슬롯의 후보가 아니다.** 부분 유니크
        (`WHERE aircon_id is not null and status in ('ONLINE','PROVISIONING')`)라 술어
        **밖** 행은 같은 키로 여러 개 존재할 수 있다 — `find_by` 는 그 술어를 키에 담지
        못하므로 단건 보장이 깨진다. 그 축의 조회가 슬롯이 아니라 원자 `claim_slot` 안에
        있는 이유다.

        소비자: `NodeService.resolve_node_on_hub` — 명령을 보내기 전에 "그 MAC 의 노드가
        그 허브에 붙어 있나" 를 묻는다. mac 은 이 테이블의 유일한 자연키이고 이 포트가
        **이미 그것을 신원으로 쓴다** — `announce` 의 충돌 대상
        (`index_elements=[mac_address]`)이 그 키다.
        (`tests/unit/test_orm_conventions.py` 의 `_EXPECTED_FIND_BY_DEFS` 재고 수를
        올리는 행위가 "유니크 근거를 확인했다"는 서명이다.)

        `for_update` — 계약과 세 축, 그리고 오늘 켜도 락이 안 남는 이유는 위 `find`
        docstring 과 같다. 이 슬롯에는 축 하나가 더 붙는다: **없는 MAC 을 잠가도
        `announce` 의 신규 삽입은 안 막힌다**(0행 락 — 위 실측). 그 경쟁을 하나로 고정하는
        것은 `uq_nodes_mac_address` 다.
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
        """매장 안의 노드 목록.

            store_id=UUID              그 매장에 소속된 허브의 노드만 (hubs 조인)
            aircon_id=UNSET (기본값)    aircon 술어 없음 — 매장의 노드 전부
            aircon_id=None             `aircon_id IS NULL` — 미배정 풀
            aircon_id=UUID             그 에어컨에 물린 노드
            hub_id=UUID                그 허브 아래 노드
            node_type=NodeType         그 종류만 (SENSOR_NODE / IR_NODE)

        **어휘 셋이 다 다르다** — `UNSET`(술어 없음) · `None`(SQL NULL) ·
        `ANY_STORE`(경계 없음). 근거는 `store_scope.py` 와 설계문서 R 슬롯 절의 3어휘 표.

        NOTE **`aircon_id` 의 기본값은 `UNSET` 이라 `find_all(store_id=s)` 는 "매장 전체"
        다.** 기본값을 `None` 으로 되돌리면 그것이 곧 `IS NULL` 이라 이 슬롯이 조용히
        "미배정만"으로 좁아진다. 미배정 풀을 원하는 자리는 `aircon_id=None` 을 **명시**
        한다(`node_service.list_unassigned`).

        **`nodes` 에 `store_id` 컬럼이 없어 경계는 hubs 조인 한 번이다.** 조인을 없애려면
        컬럼을 늘리는 마이그레이션이 필요하고, 그건 미해결 ③ 의 결정 사항이다.

        **`**filters` 가 아니라 명시 키워드 인자다.** 설계문서 29행의 `**filters` 는
        *모양* 의 표기지 리터럴 `**kwargs` 지시가 아니다. kwargs 로 받으면
        `find_all(store_id=s, hub=x)` 오타가 **조용히 매장 전체를 반환**한다 — 경계 걸린
        조회에서 그건 사고다. 명시 인자면 같은 오타가 TypeError 로 즉사한다.

        **연 필터마다 근거(= 이미 그 축으로 거르는 조회 어댑터)**. 좌표를 줄 번호로 안 적는다 —
        슬롯이 옮겨 저장될 때 산문만 낡고, 그 자리를 아무도 안 잰다. 슬롯 이름으로 적는다:
          · `aircon_id` — `PostgresDeviceQueries.find_aircon_with_nodes`
            (`nodes.c.aircon_id == aircon_id`) · `.find_aircons_with_nodes`
            (`nodes.c.aircon_id.in_(aircon_ids)`)
          · `hub_id`   — `PostgresDeviceQueries.find_hub_with_nodes`
            (`select(nodes).where(nodes.c.hub_id == hub_id)`)
          · `node_type` — `PostgresControlAirconQueries.get_store_aircon_temperatures` ·
            `PostgresStoreQueries.get_store_status_snapshot`·`.list_store_aircon_snapshots` ·
            `PostgresTelemetryRepository.find_sensor_readings` ·
            `PostgresDeviceCommandQueries.get_manual_control_target`
            (전부 `nodes.c.node_type == '…'`)

        **`None` arm 이 있는 것은 `aircon_id` 뿐이다.** `NodeRow` 에서 그 컬럼만 nullable 이고
        (`Mapped[Optional[uuid.UUID]]`, `default=None`), `hub_id`·`node_type` 은 NOT NULL 이라
        `IS NULL` arm 이 **어떤 행에도 안 맞는다** — 항상 빈 목록인 arm 은 점유자 0인
        슬롯과 같은 함정이라 타입에서 뺀다.

        **`status` 축은 열지 않았다** — 수요는 있다(`postgres_device_command_queries` ·
        `postgres_store_queries.py:139`). 막는 것은 아래 표시 변환이다: 이 슬롯이 돌려주는
        `status` 는 lazy 오프라인 판정을 태운 **표시값**인데 술어는 **저장값** 에 걸린다.
        `status=ONLINE` 으로 걸러 놓고 `OFFLINE` 이 섞여 나오는 목록이 된다. 표시 갈래를
        조회 포트로 옮긴 뒤에나 열 수 있다.

        결과는 **표시용**이다 — 이 목록이 DTO 없이 그대로 응답 본문이 된다
        (`GET /dashboard/stores/{id}/nodes/unassigned`). 표시 갈래를 조회 포트로 옮기는
        것은 별건이다. 잠글 대상도 아니라 `for_update` 를 받지 않는다(단건 R 둘만 받는다).

        **`store_id` 는 `UUID` 한 arm 뿐이다.** 경계 arm(`None`/`ANY_STORE`)은 미해결 ③ 의
        결정 사항이다. 남은 창: 이 포트로는 "미할당 허브 아래 노드"
        (`hubs.store_id IS NULL`)를 볼 수 없다.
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

        **노드 해제(`unpair`)도 이 슬롯을 탄다 — 별도 원자가 아니다.** 원자로 둘 근거는
        하나뿐이었고 그것이 성립하지 않는다: 행→엔티티 변환이 표시용 `effective_status` 를
        `status` 자리에 구우면 통짜 UPDATE 가 그 표시값을 DB 에 굳혀
        `uq_nodes_active_aircon_type`(술어 `status in ('ONLINE','PROVISIONING')`)에서 빠져
        같은 슬롯에 노드 둘이 저장된다 — 그런데 정본 복원(`to_node`)과 표시
        (`to_displayed_node`)가 갈려 있어 2단계가 저장값 그대로다. 남은 것은 단일 행
        read-modify-write 뿐이고 그건 U 의 정의다. 경쟁이 없는데 원자로 두면 "이건 왜
        원자지"라는 질문이 영원히 남는다.

        NOTE **`updated_at` 만 엔티티 값이 아니라 DB 시계다.** 4단계가 그 컬럼에 `now()` 를
        찍으므로, `mutate` 가 엔티티 메서드에 준 `now` 는 `nodes.updated_at` 에 도달하지
        않는다(반환 엔티티도 `RETURNING` 행이라 DB 시계 값을 든다). 같은 컬럼을
        하트비트(`announce`)가 이미 `now()` 로 찍고 있고 그 값이 DTO 없이 wire 로 나가기
        때문이다 — 한 컬럼이 두 시계로 갈리는 것을 막는다(허브 U 와 같은 결정).

        **매장 경계 인자가 없다** — 위 모듈 docstring(미해결 ③) 참조.

        **`mutate` 계약 — 엔티티 메서드만 부른다.** 콜백이 도는 동안 1단계의 행 락이
        유지된다. 콜백 안에서 저장소를 조회하거나 MQTT 를 발행하면 그 왕복·네트워크
        시간만큼 락이 잡힌다. 다만 **콜백이 도메인 예외를 내는 것은 계약 안이다** —
        해제(`node_service.unpair`)가 "이 에어컨에 물려 있나"를 그 자리에서 판정한다.
        그 판정이 락 안에 있어야 find→update 사이의 TOCTOU 창이 안 열린다.

        반환형은 `-> Node` 고정이다(`Optional` 금지) — 부재는 None 이 아니라 예외로 말한다.

        Raises:
            AppException(DeviceErrorCode.NODE_NOT_FOUND): 대상 행이 없을 때.
            그 밖: `mutate` 가 던진 도메인 예외는 그대로 올라가고, UPDATE 는 발행되지 않는다.
        """
        ...
