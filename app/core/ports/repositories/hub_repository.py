"""허브(hubs) 영속화를 위한 저장소 포트(계약).

구 `DeviceRepository`(허브·노드·에어컨 20개 메서드)를 엔티티 단위로 가른 셋 중 하나다.
가른 이유: 표준 CRUD 슬롯(find/find_by/find_all/create/update/delete)은 엔티티당 한
세트라, 세 엔티티가 한 클래스에 있으면 이름이 충돌해 슬롯화 자체가 성립하지 않는다.

이 판에서 여는 슬롯은 R 셋(`find`·`find_by`·`find_all`)과 U 하나다. 나머지는 비운다:

- **C 비움** — 허브 행은 사람이 만들지 않는다. 현장 장비가 스스로 말을 걸 때
  `announce`(upsert)가 유일 생성 경로다. `create` 를 열면 그 두 번째 생성 경로가
  `uq_hubs_mac_address` 를 두고 경쟁한다.
- **D 비움** — 허브를 지우는 코드가 0건이다. 매장에서 떼는 것은 삭제가 아니라
  원자 `release`(소속 해제 + 자식 정리)다.

**점유자 0인 슬롯을 선언하지 않는다** — 다음 사람이 집어드는 함정이다.

`find_by` 는 이 레포에서 **처음 열리는 `find_by` 슬롯**이다. 조회 편의 메서드가 아니라
"이 키 조합엔 DB UNIQUE 제약이 있다"는 주장이며, `uq_hubs_mac_address`(조건 없는 전면
유니크, NOT NULL 컬럼) 하나가 그 근거다. 근거 확인은 서명으로 남는다 —
`tests/unit/test_orm_conventions.py` 의 `_EXPECTED_FIND_BY_DEFS/CALLS` 재고 수.

구현체는 PostgresHubRepository(outbound 어댑터).
"""

from typing import Callable, Optional, Protocol, runtime_checkable
from uuid import UUID

from app.core.domain.models.device.enums.device_status import DeviceStatus
from app.core.domain.models.device.hub import Hub
from app.core.ports.repositories.store_scope import AnyStore


# runtime_checkable: 구조적 타이핑(덕 타이핑)이라 어댑터가 명시적 상속 없이도
# 이 계약을 만족하는지 isinstance로 런타임 검증 가능 — DI 배선 시 계약 위반 조기 발견용.
@runtime_checkable
class HubRepository(Protocol):
    # ------------------------------------------------------------------ #
    # 원자                                                                 #
    # ------------------------------------------------------------------ #

    def announce(self, hub: Hub) -> Hub:
        """허브가 자기를 알린다 — MAC 자연키 기준 get-or-create(upsert).

        **왜 C 슬롯이 아니라 원자인가.** 한 문장(`INSERT … ON CONFLICT DO UPDATE`)이
        아니면 두 리포트가 동시에 INSERT 해 `uq_hubs_mac_address` 를 위반한다. 조회 →
        없으면 생성으로 쪼개는 순간 그 창이 열린다.

        **왜 엔티티를 받는가.** 전에는 `mac_address`·`name`·`firmware_version`·`status`
        네 스칼라를 받았고, 그래서 **`Hub.provision` 의 프로덕션 호출부가 0이었다.**
        "이름은 MAC 을 자리표시자로, 펌웨어는 `unknown` 이라고 **적는다**"는 판단이
        엔티티 docstring · 도메인 서비스 주석 · 이 SQL 세 곳에 복제돼 있었고 정본만 안 불렸다
        (2026-07-31 `Aircon.register` 와 같은 병이다 — 그때도 호출부가 0이었다).
        `id` 도 갈려 있었다: 다른 엔티티는 `uuid7()` 인데 이 INSERT 만 DB `gen_random_uuid()`
        (uuid4)를 썼다. 엔티티를 받으면 그 셋이 한 자리에서 결정된다.

        **INSERT 와 ON CONFLICT 는 비대칭이다 — 엔티티를 통째로 되쓰지 마라.**
        엔티티는 "새로 태어난 허브"이므로 `store_id` 가 없다. 이미 등록된 허브가
        하트비트를 보냈을 때 그 값을 되쓰면 **매장에서 떨어진다.** 갱신하는 것은
        "살아 있음이 바꾸는 것"뿐이다 — `status`·`last_seen_at`·`updated_at`.
        `store_id`·`name`·`created_at` 은 손대지 않는다.

        ⚠️ **엔티티가 들고 온 시각 세 개(`last_seen_at`·`created_at`·`updated_at`)는 무시된다.**
        그 자리는 **DB 시계**(`now()`)다 — clock 주입 방식은 P1-b 에서 정해졌고
        (`app/common/clock.py`) 그 §6 판정이 `hubs.updated_at` 을 DB 시계 유지로 못박았다
        ((c) 위반: 같은 컬럼을 U 슬롯도 `now()` 로 찍고, 그 값이 DTO 없이 wire 로 나간다).
        엔티티가 시각을 들고 오는 이유는 그것이 엔티티의 불변식이기 때문이지
        저장을 지시하기 위해서가 아니다. **나중에 붙일 자리가 아니다.**
        """
        ...

    def release(self, hub_id: UUID, *, store_id: UUID) -> int:
        """매장에서 떼어낸다 — 하위 노드↔에어컨 매핑 해제 + 허브 소속 해제를 **한 트랜잭션**으로.

        **왜 원자인가.** 전에는 usecase→서비스가 `clear_nodes_aircon_by_hub`(nodes 다중행)
        와 `update_hub_store(None)`(hubs 1행)을 **두 트랜잭션**으로 불렀다. 그 사이에
        페어링이 끼면 "매장에서 떨어진 허브의 노드가 옛 매장 에어컨을 가리키는" 행이
        남고, 조회는 hubs 를 조인하므로 화면에 안 보인다(설계문서 원자 목록 `Hub.release`).
        여기 흡수하면서 **해제 내부의 그 분할이 사라졌다.**

        ✅ **반대편 쓰기도 2026-07-31 에 닫혔다.** 전에는 `update_node_aircon` 이
        `UPDATE nodes SET aircon_id=:a WHERE nodes.id=:n` 뿐이라 허브·매장 술어도 hubs
        행 락도 없었다. 그래서 아직 안 물린 노드 N 의 페어링 검증이 통과한 **직후** 이
        해제가 커밋되면(N 은 아래 `aircon_id IS NOT NULL` 술어에 안 걸려 반환 수에도 안
        들어간다), 이어서 커밋되는 `update_node_aircon(N, A)` 가 정확히 그 행을 만들었다.
        지금 그 자리는 원자 `NodeRepository.claim_slot` 이고, 그 UPDATE 의 WHERE 에
        hubs 조인 + 매장 술어가 들어갔으며 같은 트랜잭션이 hubs 행을 `FOR SHARE` 로
        먼저 잡는다 — 아래 (1)의 `FOR UPDATE` 와 그것이 서로를 막아 두 방향 모두 닫는다.
        **읽기만 술어로 좁히고 쓰기를 안 센 채 "닫혔다"고 적는 것이 2026-07-31 WorkOrder
        전환의 사고였다**(설계문서 "🔧 함정") — 그래서 이 문장이 참인지를 재는 실 DB
        테스트가 함께 있다(`test_postgres_device_repositories_db.py` 의 claim_slot 절).

        경계 술어는 **잠그는 SELECT 와 hubs UPDATE 양쪽**에 함께 건다. 읽기만 술어로
        바꾸고 쓰기를 놓치는 것이 2026-07-31 WorkOrder 전환에서 실제로 난 사고다
        (설계문서 "🔧 함정"). `store_id` 는 키워드 전용·기본값 없음이고 쓰기라서
        `ANY_STORE` arm 이 없다.

        Returns:
            해제된 노드 수. **wire 계약이다** — 라우터가 `{"unpaired_nodes": n}` 으로
            그대로 내보낸다(dashboard_router 의 허브 DELETE 응답). 그래서 `-> bool` 이
            아니라 `-> int` 이고, nodes UPDATE 에 `aircon_id IS NOT NULL` 술어가
            **필수**다 — 그게 빠지면 rowcount 가 "해제된 수"가 아니라 "허브의 전체
            노드 수"가 되어 응답 숫자가 조용히 틀려진다.

        Raises:
            AppException(DeviceErrorCode.HUB_NOT_FOUND): 대상이 없거나 타 매장 소유일 때.
                잠그는 SELECT 가 0행인 시점에 즉시 나므로 경계 판정과 해제 사이에
                TOCTOU 창이 없다.
        """
        ...

    # ------------------------------------------------------------------ #
    # R                                                                    #
    # ------------------------------------------------------------------ #

    def find(self, hub_id: UUID, *, store_id: UUID | AnyStore) -> Optional[Hub]:
        """허브 하나를 찾는다.

        `store_id` 에 UUID 를 주면 그 매장 경계 안에서만 찾는다 — 타 매장 자원 접근 차단.
        `ANY_STORE` 를 주면 경계 없이 전역으로 찾는다: 오늘 정당한 호출자는 MQTT 발행
        토픽을 위해 hub_id→MAC 을 푸는 `HubService.resolve_mac` 하나다(허브 명령 발행
        경로에는 매장 맥락 자체가 없다).

        **기본값이 없는 것이 계약이다.** 전에는 `find_hub(store_id, hub_id)` 와
        `find_hub_by_id(hub_id)` 가 다른 메서드라 경계를 빠뜨리는 것이 문법적으로
        불가능했다. 합치면서 기본값을 주면 그 강제가 사라진다(store_scope.py 참조).

        복원은 **저장값 그대로**다(표시 판정 없음) — 이 결과가 페어링 검증·작업서 생성의
        입력이라, 표시용 `OFFLINE` 이 섞이면 그 판정이 오염된다.
        """
        ...

    def find_by(self, *, mac_address: str) -> Optional[Hub]:
        """MAC 자연키로 찾는다 — 허브가 스스로 부팅/보고할 때의 신원 진입점.

        **이 슬롯은 "이 키엔 UNIQUE 제약이 있다"는 주장이다.** 근거는
        `uq_hubs_mac_address` — 조건(`postgresql_where`) 없는 전면 유니크이고
        `mac_address` 는 NOT NULL 이라 `= :mac` 이 최대 1행을 보장한다. 그래서 구현은
        `.first()` 가 아니라 `.one_or_none()` 을 쓴다: 두 행이 나오면 그 주장이 무너진
        날이므로 조용히 첫 행을 돌려주면 안 된다.

        소비자는 둘이고 성격이 다르다:
          · `DeviceRegistrationService.upsert_node` — 상위 허브 존재 확인. `hub.id` 만 쓴다.
          · `HubService.register` — **여기서 읽은 엔티티의 사본이 그대로 등록 응답 본문**이
            된다(DTO 없음). 그래서 어댑터가 이 슬롯에만 표시 판정을 태운다(`find` 는 안
            태운다). 그 갈래를 조회 포트로 옮기는 것은 별건이다.
        """
        ...

    def find_all(self, *, store_id: UUID | None | AnyStore) -> list[Hub]:
        """허브 목록. 세 arm 을 한 슬롯이 진다.

            store_id=UUID       그 매장 소속            (구 `find_hubs_by_store`)
            store_id=None       `store_id IS NULL`      (구 `find_unregistered_hubs`)
            store_id=ANY_STORE  매장 경계 없이 전체

        **`None` 은 "필터 없음"이 아니라 SQL NULL 이다.** 같은 포트 안에서 `None` 의 뜻이
        갈리면 조용히 틀린 결과가 나온다 — "전역"은 `ANY_STORE` 로만 말한다
        (설계문서 규칙 3, store_scope.py). `ANY_STORE` arm 은 오늘 호출자가 0이지만
        어휘를 반쪽으로 두면 다음 사람이 `None` 을 전역으로 오해한다.

        **선택 필터(`UNSET`)는 여기 없다 — 재 보고 안 연 것이다(2026-08-01).** 노드 쪽은
        조회 어댑터가 이미 `hub_id`·`aircon_id`·`node_type` 축으로 거르고 있어 그 셋을
        열었는데(`node_repository.find_all` docstring 의 근거 좌표), 허브를 `store_id`
        밖의 축으로 거르는 문장은 `app/` 어디에도 없다. 후보는 둘이었고 둘 다 뺐다:
          · `mac_address` — 전면 유니크라 목록이 아니라 `find_by` 자리다.
          · `status` — 거르는 문장은 있지만(`postgres_store_queries.py:131` ·
            `device_command_projections.py:56`) 이 슬롯이 돌려주는 `status` 는 lazy
            오프라인 판정을 태운 **표시값**이라 저장값에 거는 술어와 어긋난다
            (노드 쪽과 같은 이유로 보류).
        점유자 0인 필터를 미리 열지 않는다 — 빈 슬롯과 같은 함정이다.
        """
        ...

    # ------------------------------------------------------------------ #
    # U                                                                    #
    # ------------------------------------------------------------------ #

    def update(
        self,
        hub_id: UUID,
        mutate: Callable[[Hub], None],
        *,
        store_id: UUID | None,
    ) -> Hub:
        """대상을 잠그고 → 엔티티로 복원해 → `mutate` 를 먹이고 → 통짜로 되쓴다.

        5단계:
          1. `SELECT … WHERE id = :id AND <경계> FOR UPDATE` —
             **경계 술어를 락 술어에 함께 건다.** 0행이면 즉시 HUB_NOT_FOUND.
          2. 잠근 행 → 엔티티 복원. **저장값 그대로** — 표시 판정 금지
             (읽기 전용 관용이 U 밑에서는 쓰기 파괴가 된다. 굳은 `OFFLINE` 이
             `hubs.status` 에 저장되는 것을 막는 것이 P1-c 의 목적이었다).
          3. `mutate(entity)`.
          4. 통짜 UPDATE + `RETURNING *`.
          5. 그 행으로 엔티티를 재구성해 반환.

        ⚠️ **`updated_at` 만 엔티티 값이 아니라 DB 시계다.** 4단계가 그 컬럼에
        `now()` 를 찍으므로, `mutate` 가 엔티티 메서드에 준 `now` 는 `hubs.updated_at`
        에 도달하지 않는다(반환 엔티티도 `RETURNING` 행이라 DB 시계 값을 든다).
        같은 컬럼을 하트비트(`announce`)가 이미 `now()` 로 찍고 있고 그 값이 DTO 없이
        wire 로 나가기 때문이다 — 한 컬럼이 두 시계로 갈리는 것을 막는다(위 `announce`
        docstring). P1-b 의 clock 규약(`app/common/clock.py` §6)이 이 컬럼을 **DB 시계
        유지**로 판정했다 — 앱 시계로의 "통일"은 예정된 후속이 아니다.

        **`store_id` 의 두 arm.** 키워드 전용·기본값 없음이다(fail-open 금지).
          · `UUID` — 그 매장 소속 허브만. 이름 변경 등 등록 후 갱신이 여기 온다.
          · `None` — `store_id IS NULL`, 즉 **아직 미등록인 허브만**. 등록
            (`assign_to_store`)이 유일한 사용처다: 등록은 정의상 미등록 행을 잡는
            일이고, "이미 등록됐나"라는 판정이 그대로 락 술어가 된다.
        쓰기라서 `ANY_STORE` arm 은 없다(설계문서 규칙 2). 경계 없는 갱신을 열면
        "남의 매장 허브 이름 바꾸기"가 타입체크를 통과한다.

        ⚠️ **등록 경로의 실패 코드가 경쟁 시에만 달라진다.** `HubService.register` 는
        먼저 `find_by` 로 읽어 이미 등록된 허브를 HUB_ALREADY_REGISTERED(409)로 거른다.
        그 읽기와 이 락 사이에 다른 매장이 같은 허브를 채가면 여기 1단계가 0행이 되어
        HUB_NOT_FOUND(404)가 나간다. 오늘은 그 창에서 **두 매장 모두 성공**했으므로
        (마지막 쓰기가 이김) 404 는 열화가 아니라 사고의 소멸이다.

        **`mutate` 계약 — 엔티티 메서드만 부른다.** 콜백이 도는 동안 1단계의 행 락이
        유지된다. 콜백 안에서 저장소를 조회하거나 MQTT 를 발행하면 그 왕복·네트워크
        시간만큼 락이 잡히고, 콜백이 자기 락을 더 잡으면 호출자별로 락 순서가 갈려
        데드락이 난다.

        반환형은 `-> Hub` 고정이다(`Optional` 금지) — 부재는 None 이 아니라 예외로 말한다.

        ⚠️ **0행 무음 계약의 소멸.** 구 `update_hub_store`/`update_hub_name` 은 rowcount 를
        보지 않아 대상이 없어도 조용히 성공했다(200 이 나갔다). 잠그는 U·`release` 는
        부재가 곧 404 다. 소비자는 둘이었고 **양쪽 다 바뀐다**:
          · `HubService.register` → 이 U 로 왔다. 바로 앞에서 `find_by` 로 존재를
            확인하므로 부재가 도달하는 것은 위 경쟁 창(다른 매장이 채감)뿐이다.
          · `HubService.unregister` 의 `update_hub_store(id, None)` → 원자 `release` 로
            갔다. 바로 앞에서 `find(id, store_id=…)` 로 경계·존재를 확인하므로 마찬가지로
            그 사이에 소속이 바뀌는 창뿐이고, 그 창에서 전에는 **남의 매장 허브를 조용히
            해제**했다(매장 술어가 쓰기 문장에 없었다).
        즉 새로 404 가 되는 것은 "이미 사라졌거나 이미 남의 것이 된 대상"뿐이고, 전에 그
        경우가 200 이었던 것이 사고였다.

        Raises:
            AppException(DeviceErrorCode.HUB_NOT_FOUND): 대상이 없거나 경계 밖일 때.
            sqlalchemy.exc.IntegrityError: `store_id` 를 존재하지 않는 매장으로 바꾸면
                FK(fk_hubs_store_id_stores) 위반이 번역 없이 그대로 전파된다. 정상
                등록 흐름(`HubService.register`)은 호출 전에 매장 존재를 먼저 확인해
                STORE_NOT_FOUND(404)로 승격시키므로 이 경로에 닿지 않는다.
            그 밖: `mutate` 가 던진 도메인 예외는 그대로 올라가고, UPDATE 는 발행되지 않는다.
        """
        ...
