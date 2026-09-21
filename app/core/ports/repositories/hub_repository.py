"""ports · Repository — 허브(`hubs`) 한 행의 알림·되찾기·전이 계약.

몸통은 비어 있다. 이 파일이 지는 것은 슬롯 여섯의 계약뿐이고, SQL 은 구현 어댑터
(`adapters/outbound/persistence/repositories/postgres_hub_repository.py`)가 진다.

    원자  announce(hub) -> Hub
    R     find(*, store_id, hub_id, for_update=False) -> Hub | None
    R     find_by(*, mac_address, for_update=False) -> Hub | None
    R     find_all(*, store_id) -> list[Hub]
    U     update(*, store_id, hub_id, mutate) -> Hub
    U     record_whitelist_report(*, hub_id, report, observed_at) -> None

- 향하는 상대는 우리 저장소다. **한 포트가 지는 엔티티는 허브 하나다** — 표준 CRUD
  슬롯(find/find_by/find_all/create/update/delete)은 엔티티당 한 세트라, 허브·노드·
  에어컨을 한 클래스에 담으면 이름이 부딪혀 슬롯화 자체가 성립하지 않는다.
- 트랜잭션 경계는 위층(`ports/unit_of_work.py` 의 `UnitOfWork`)이 열고, 락은 이 계약과
  그 구현이 진다.

## C 와 D 는 비운다

- **C 없음** — 허브 행은 사람이 만들지 않는다. 현장 장비가 스스로 말을 걸 때
  `announce`(upsert)가 유일 생성 경로다. `create` 를 열면 그 두 번째 생성 경로가
  `uq_hubs_mac_address` 를 두고 경쟁한다.
- **D 없음** — 허브를 지우는 코드가 0건이다. 매장에서 떼는 것은 삭제가 아니라
  U(`update` + `Hub.release_from_store`)이고, 자식 노드 정리는 그 옆에서
  `NodeRepository.unpair_all` 이 진다 — 둘을 묶는 것은 `UnitOfWork` 다.

**점유자 0인 슬롯을 선언하지 않는다** — 다음 사람이 집어드는 함정이다.

## `record_whitelist_report` 는 `update(mutate)` 왕복 밖의 전용 원자다

허브 화이트리스트 설계 §3 D3·§4.1(2026-09-21). `hubs.whitelist_report`·
`whitelist_reported_at` 은 `Hub` 엔티티에 **필드로 없다** — 그 값이 서버가 참조하는
정본이 아니라 허브가 마지막으로 뭐라 했는지를 그대로 담는 관측 스냅샷이라서다. 정본
U(`update`)는 "잠근 행 → 엔티티 복원 → mutate → 통짜 UPDATE"인데, 엔티티에 없는
값을 그 왕복에 태우면 복원·되쓰기 어느 쪽도 그 값을 못 나른다. 그래서 이 값만은
엔티티를 거치지 않는 단순 `UPDATE hubs SET … WHERE id = :id` 로 따로 연다.

`test_orm_conventions.py` 의 "저장 컬럼 ↔ 엔티티 필드 1:1" 래칫은 `update(mutate)`
왕복에만 건다 — 이 칼럼은 애초에 그 검사 대상이 아니다.

## `release` 슬롯은 없다 — 하는 일이 둘이고 성격이 다르다

  · hubs 1행 소속 해제  → 단건이고 판정이 없다. 정본 U 가 받는다:
      `update(store_id=…, hub_id=…, mutate=lambda h: h.release_from_store(now=…))`
  · nodes N행 에어컨 해제 → 다건이고 rowcount 가 wire 계약이다.
      `NodeRepository.unpair_all(hub_id=…)` 이 받는다.

둘을 한 메서드에 묶을 이유는 "한 트랜잭션" 하나뿐인데 그 묶음은 `UnitOfWork` 가 지고,
조율은 `HubService.unassign` 가 진다. 한 메서드로 되돌리면 소속 해제 규칙이
`Hub.release_from_store` 를 안 타고 어댑터 SQL 에 따로 살게 된다.

NOTE 잠그는 순서는 hubs -> nodes 를 유지한다(`NodeRepository.claim_slot` 과 맞물린다).

## `find_by` 가 단건을 주장하는 근거

`uq_hubs_mac_address` 는 조건(`postgresql_where`) 없는 전면 유니크이고 `mac_address` 는
NOT NULL 이라 `= :mac` 이 최대 1행을 보장한다. 조회 편의 메서드가 아니라 "이 키 조합엔
DB UNIQUE 제약이 있다"는 주장이며, 근거를 확인했다는 서명은
`tests/unit/test_orm_conventions.py` 의 `_EXPECTED_FIND_BY_DEFS/CALLS` 재고 수로 남는다.
"""

from datetime import datetime
from typing import Callable, Optional, Protocol, runtime_checkable
from uuid import UUID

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

        **왜 C 슬롯이 아니라 원자인가 — 못 쪼개서가 아니라 왕복 때문이다.**
        허브는 자기가 처음인지 모른다. "나 여기 있다"만 보내므로 이 슬롯이 두 도메인 사건을
        하나로 받는다: 처음 보는 MAC 이면 **최초 등록**(`Hub.provision` — 이름은 MAC 자리표시자,
        펌웨어 `unknown`), 아는 MAC 이면 **살아있음 기록**(`status`·`last_seen_at` 만).
        전원만 꽂으면 "미할당 허브 목록"(`store_id IS NULL`)에 뜨는 온보딩이 그 자동 생성에
        기대고 있다(`HUB_NOT_UNREGISTERED` 가 그 흐름의 증거).

        NOTE **쪼갤 수는 있다.** `find_by(mac_address)` → 없으면 `create`, 있으면
        `update(mark_seen)` 로 갈리고, 동시 하트비트 경쟁은 `uq_hubs_mac_address` 가 잡는다 —
        하트비트 한 번 떨어지는 것은 무해하다(다음 주기에 또 온다). 그렇게 하면
        `ReportingDevice.mark_seen` 이 운영 경로에 서고, 아래 "INSERT/ON CONFLICT 비대칭"
        함정도 코드로 갈려 사라진다.
        **안 쪼개는 이유는 왕복 수다** — 이 경로는 허브·노드 전부가 주기적으로 두드리는
        고빈도 자리라 1회가 2회가 된다. 은수 판단: 유지.
        따라서 이 슬롯은 `UnitOfWork` 가 있어도 안 접힌다 — 트랜잭션 경계 문제가 아니다.

        **왜 엔티티를 받는가.** 이름 자리표시자(MAC)·펌웨어 기본값(`unknown`)·`id` 생성
        규칙(`uuid7()`)이 `Hub.provision` 한 자리에서 결정되게 하기 위해서다. 스칼라 넷
        (`mac_address`·`name`·`firmware_version`·`status`)을 받으면 그 판단이 엔티티
        docstring · 도메인 서비스 주석 · 어댑터 SQL 세 곳으로 복제되고, 정본 팩토리는
        프로덕션에서 한 번도 안 불린다.

        **INSERT 와 ON CONFLICT 는 비대칭이다 — 엔티티를 통째로 되쓰지 마라.**
        엔티티는 "새로 태어난 허브"이므로 `store_id` 가 없다. 이미 등록된 허브가
        하트비트를 보냈을 때 그 값을 되쓰면 **매장에서 떨어진다.** 갱신하는 것은
        "살아 있음이 바꾸는 것"뿐이다 — `status`·`last_seen_at`·`updated_at`.
        `store_id`·`name`·`created_at` 은 손대지 않는다.

        NOTE **엔티티가 들고 온 시각 세 개(`last_seen_at`·`created_at`·`updated_at`)는 무시된다.**
        그 자리는 **DB 시계**(`now()`)다 — clock 규약(`app/common/clock.py`) §6 의 판정이
        `hubs.updated_at` 을 DB 시계 유지로 못박았다((c) 위반: 같은 컬럼을 U 슬롯도 `now()`
        로 찍고, 그 값이 DTO 없이 wire 로 나간다).
        엔티티가 시각을 들고 오는 이유는 그것이 엔티티의 불변식이기 때문이지
        저장을 지시하기 위해서가 아니다. **나중에 붙일 자리가 아니다.**
        """
        ...

    def find(
        self,
        *,
        store_id: UUID | AnyStore,
        hub_id: UUID,
        for_update: bool = False,
    ) -> Optional[Hub]:
        """허브 하나를 찾는다.

        `store_id` 에 UUID 를 주면 그 매장 경계 안에서만 찾는다 — 타 매장 자원 접근 차단.
        `ANY_STORE` 를 주면 경계 없이 전역으로 찾는다: 오늘 정당한 호출자는 MQTT 발행
        토픽을 위해 hub_id→MAC 을 푸는 `HubService.resolve_mac` 하나다(허브 명령 발행
        경로에는 매장 맥락 자체가 없다).

        **`store_id` 에 기본값이 없는 것이 계약이다.** 기본값을 주면 경계를 빠뜨린 호출이
        문법적으로 가능해지고, 그 순간 조용히 전역 조회가 된다. 경계가 맨 앞이라 인자가
        전부 키워드 전용이다 — 순서·근거의 정본은 store_scope.py.

        복원은 **저장값 그대로**다(표시 판정 없음) — 이 결과가 페어링 검증·작업서 생성의
        입력이라, 표시용 `OFFLINE` 이 섞이면 그 판정이 오염된다.

        `for_update` — 세 축은 `StoreRepository.find` 와 같다:
          · **`True` 는 "고칠 셈으로 읽는다"는 뜻이다.** 읽은 값으로 판정해 곧 그 행을
            고칠 자리라면 켠다. 끄고 읽으면 두 문장 사이에 남이 그 행을 바꿀 수 있다.
          · **`UnitOfWork` 안에서만 뜻이 있다.** 밖에서 켜면 읽기 세션이 그 자리에서
            끝나며 락이 풀려, 잠근 적 없는 것과 같아진다. 경계를 여는 것은 usecase 다.
          · **켜면 안 고칠 행도 커밋까지 잠근다.** 판정이 거짓으로 나 쓰기를 안 해도 락은
            남는다 — 읽고 끝낼 자리에는 켜지 마라.

        NOTE **오늘 이 인자를 켜는 호출부는 하나도 없고, 켜도 아무것도 안 잠긴다.**
        이 포트의 구현이 R 슬롯에서 `read_tx()` 로 주변 `UnitOfWork` 에 합류하지 않고
        자기 읽기 세션(`session_factory()`)을 열기 때문이다 — 그 세션이 닫히는 순간 락이
        풀린다. 인자를 미리 판 것은 "R 정본이 락 여부를 인자로 받는다"는 레포 전체 결정
        때문이고, 실제로 잠그려면 어댑터의 세션 배선을 먼저 바꿔야 한다(어댑터 docstring).
        """
        ...

    def find_by(self, *, mac_address: str, for_update: bool = False) -> Optional[Hub]:
        """MAC 자연키로 찾는다 — 허브가 스스로 부팅/보고할 때의 신원 진입점.

        **이 슬롯은 "이 키엔 UNIQUE 제약이 있다"는 주장이다.** 근거는
        `uq_hubs_mac_address` — 조건(`postgresql_where`) 없는 전면 유니크이고
        `mac_address` 는 NOT NULL 이라 `= :mac` 이 최대 1행을 보장한다. 그래서 구현은
        `.first()` 가 아니라 `.one_or_none()` 을 쓴다: 두 행이 나오면 그 주장이 무너진
        날이므로 조용히 첫 행을 돌려주면 안 된다.

        소비자는 둘이고 성격이 다르다:
          · `DeviceAssignmentService.upsert_node` — 상위 허브 존재 확인. `hub.id` 만 쓴다.
          · `HubService.assign` — **여기서 읽은 엔티티의 사본이 그대로 등록 응답 본문**이
            된다(DTO 없음). 그래서 어댑터가 이 슬롯에만 표시 판정을 태운다(`find` 는 안
            태운다). 그 갈래를 조회 포트로 옮기는 것은 별건이다.

        `for_update` — 세 축과 오늘의 한계는 `find` 와 같다(그 docstring).

        NOTE **행이 아직 없는 갈래는 이 락으로 안 닫힌다.** 0행을 매치한
        `SELECT … FOR UPDATE` 는 아무것도 잠그지 않는다 — 없는 키를 잠근 뒤 다른 세션이
        같은 키를 INSERT 하면 0.00s 로 통과한다(2026-08-06 실 DB 반증. 행이 있는
        대조군은 5초 대기). 처음 보는 MAC 의 동시 등록을 막는 것은 이 인자가 아니라
        `uq_hubs_mac_address` 다.
        """
        ...

    def find_all(self, *, store_id: UUID | None | AnyStore) -> list[Hub]:
        """허브 목록. 세 arm 을 한 슬롯이 진다.

            store_id=UUID       그 매장 소속
            store_id=None       `store_id IS NULL`
            store_id=ANY_STORE  매장 경계 없이 전체

        **`None` 은 "필터 없음"이 아니라 SQL NULL 이다.** 같은 포트 안에서 `None` 의 뜻이
        갈리면 조용히 틀린 결과가 나온다 — "전역"은 `ANY_STORE` 로만 말한다
        (설계문서 규칙 3, store_scope.py). `ANY_STORE` arm 은 오늘 호출자가 0이지만
        어휘를 반쪽으로 두면 다음 사람이 `None` 을 전역으로 오해한다.

        **선택 필터(`UNSET`)는 여기 없다 — 재 보고 안 연 것이다.** 노드 쪽은
        조회 어댑터가 이미 `hub_id`·`aircon_id`·`node_type` 축으로 거르고 있어 그 셋을
        열었는데(`node_repository.find_all` docstring 의 근거 좌표), 허브를 `store_id`
        밖의 축으로 거르는 문장은 `app/` 어디에도 없다. 후보는 둘이었고 둘 다 뺐다:
          · `mac_address` — 전면 유니크라 목록이 아니라 `find_by` 자리다.
          · `status` — 거르는 문장은 있지만(`postgres_store_queries.py:131` ·
            `postgres_device_command_queries`) 이 슬롯이 돌려주는 `status` 는 lazy
            오프라인 판정을 태운 **표시값**이라 저장값에 거는 술어와 어긋난다
            (노드 쪽과 같은 이유로 보류).
        점유자 0인 필터를 미리 열지 않는다 — 빈 슬롯과 같은 함정이다.

        NOTE **`for_update` 도 여기 없다.** 이 슬롯의 결과는 표시 투영이라 되쓰이지
        않고(어댑터가 lazy 오프라인 판정을 태운다), 잠글 대상이 한 행이 아니라 술어에
        걸리는 전부다 — `store_id=None` arm 을 켜면 **미할당 허브 전체**를 커밋까지
        쥔다. "고칠 셈으로 읽는다"가 성립하는 자리는 단건 R 슬롯(`find`·`find_by`)이다.
        """
        ...

    # ------------------------------------------------------------------ #
    # U                                                                    #
    # ------------------------------------------------------------------ #

    def update(
        self,
        *,
        store_id: UUID | None,
        hub_id: UUID,
        mutate: Callable[[Hub], None],
    ) -> Hub:
        """대상을 잠그고 → 엔티티로 복원해 → `mutate` 를 먹이고 → 통짜로 되쓴다.

        5단계:
          1. `SELECT … WHERE id = :id AND <경계> FOR UPDATE` —
             **경계 술어를 락 술어에 함께 건다.** 0행이면 즉시 HUB_NOT_FOUND.
          2. 잠근 행 → 엔티티 복원. **저장값 그대로** — 표시 판정 금지
             (읽기 전용 관용이 U 밑에서는 쓰기 파괴가 된다. 굳은 `OFFLINE` 이
             `hubs.status` 에 저장되는 것을 막는 것이 이 규율의 목적이다).
          3. `mutate(entity)`.
          4. 통짜 UPDATE + `RETURNING *`.
          5. 그 행으로 엔티티를 재구성해 반환.

        NOTE **`updated_at` 만 엔티티 값이 아니라 DB 시계다.** 4단계가 그 컬럼에
        `now()` 를 찍으므로, `mutate` 가 엔티티 메서드에 준 `now` 는 `hubs.updated_at`
        에 도달하지 않는다(반환 엔티티도 `RETURNING` 행이라 DB 시계 값을 든다).
        같은 컬럼을 하트비트(`announce`)가 이미 `now()` 로 찍고 있고 그 값이 DTO 없이
        wire 로 나가기 때문이다 — 한 컬럼이 두 시계로 갈리는 것을 막는다(위 `announce`
        docstring). clock 규약(`app/common/clock.py` §6)이 이 컬럼을 **DB 시계 유지**로
        판정했다 — 앱 시계로의 "통일"은 예정된 후속이 아니다.

        **`store_id` 의 두 arm.** 맨 앞·키워드 전용·기본값 없음이다(fail-open 금지.
        인자 순서와 "엔티티에도 있는 값을 왜 또 받나"의 정본은 store_scope.py —
        경계가 맨 앞이라 이 슬롯의 인자는 전부 키워드 전용이다).
          · `UUID` — 그 매장 소속 허브만. 이름 변경 등 할당 후 갱신이 여기 온다.
          · `None` — `store_id IS NULL`, 즉 **아직 매장에 없는 허브만**. 할당
            (`assign_to_store`)이 유일한 사용처다: 할당은 정의상 미할당 행을 잡는
            일이고, "이미 할당됐나"라는 판정이 그대로 락 술어가 된다.
        쓰기라서 `ANY_STORE` arm 은 없다(설계문서 규칙 2). 경계 없는 갱신을 열면
        "남의 매장 허브 이름 바꾸기"가 타입체크를 통과한다.

        NOTE **할당 경로의 실패 코드가 경쟁 시에만 달라진다.** `HubService.assign` 은
        먼저 `find_by` 로 읽어 이미 할당된 허브를 HUB_ALREADY_REGISTERED(409)로 거른다.
        그 읽기와 이 락 사이에 다른 매장이 같은 허브를 채가면 여기 1단계가 0행이 되어
        HUB_NOT_FOUND(404)가 나간다 — 같은 사고에 코드가 둘이다.

        **`mutate` 계약 — 엔티티 메서드만 부른다.** 콜백이 도는 동안 1단계의 행 락이
        유지된다. 콜백 안에서 저장소를 조회하거나 MQTT 를 발행하면 그 왕복·네트워크
        시간만큼 락이 잡히고, 콜백이 자기 락을 더 잡으면 호출자별로 락 순서가 갈려
        데드락이 난다.

        반환형은 `-> Hub` 고정이다(`Optional` 금지) — 부재는 None 이 아니라 예외로 말한다.

        **부재는 곧 404 다 — 조용한 성공이 없다.** 잠그는 U 라 대상이 없으면 1단계가
        0행이고 거기서 끝난다. 소비자는 둘이고 양쪽 다 바로 앞에서 존재를 확인한다:
          · `HubService.assign` → `assign_to_store` 콜백. 앞에서 `find_by` 로 존재를
            확인하므로 부재가 도달하는 것은 위 경쟁 창(다른 매장이 채감)뿐이다.
          · `HubService.unassign` → `release_from_store` 콜백. 앞에서
            `find(id, store_id=…)` 로 경계·존재를 확인하므로 마찬가지로 그 사이에 소속이
            바뀌는 창뿐이다.
        즉 404 가 나는 것은 "이미 사라졌거나 이미 남의 것이 된 대상"뿐이다.

        NOTE **되쓰기 범위가 넓다 — 통짜 UPDATE 는 9개 컬럼을 전부 적는다.** 그 사이
        하트비트(`announce`)가 쓴 `status`·`last_seen_at` 을 (2)가 읽은 값으로 **되감을 수
        있는 모양**이다. 실측(2026-08-02, 실 DB): (1)이 그 행을 `FOR UPDATE` 로 잡고 있는
        동안 `announce` 의 `INSERT … ON CONFLICT DO UPDATE` 는 충돌 행의 락을 기다리며
        **막힌다** — 그래서 이 트랜잭션이 읽은 값과 커밋 시점 값 사이에 하트비트가 낄 수
        없다. 재는 명령:
        `uv run pytest tests/integration/test_postgres_device_repositories_db.py -k announce_waits -q`

        Raises:
            AppException(DeviceErrorCode.HUB_NOT_FOUND): 대상이 없거나 경계 밖일 때.
            sqlalchemy.exc.IntegrityError: `store_id` 를 존재하지 않는 매장으로 바꾸면
                FK(fk_hubs_store_id_stores) 위반이 번역 없이 그대로 전파된다. 정상
                등록 흐름(`HubService.assign`)은 호출 전에 매장 존재를 먼저 확인해
                STORE_NOT_FOUND(404)로 승격시키므로 이 경로에 닿지 않는다.
            그 밖: `mutate` 가 던진 도메인 예외는 그대로 올라가고, UPDATE 는 발행되지 않는다.
        """
        ...

    def record_whitelist_report(self, *, hub_id: UUID, report: dict, observed_at: datetime) -> None:
        """허브가 보낸 화이트리스트 상태 원문을 그대로 덮어쓴다.

        **`update(mutate)` 왕복과 다른, 전용 원자다**(위 모듈 docstring). `Hub` 엔티티는
        `whitelist_report` 필드를 안 갖는다 — 정본이 아니라 관측이라서다(§3 D3).
        구현은 단순하다: `UPDATE hubs SET whitelist_report = :report, whitelist_reported_at
        = :observed_at WHERE id = :hub_id`. 행 upsert 가 아니다 — 허브 행 자체는
        `announce` 가 이미 만들어 뒀다는 전제다.

        **강한 스키마 검증을 하지 않는다.** `report` 는 허브가 보낸 `whitelist` 객체를
        그대로 옮긴 dict 다 — 모르는 phase·필드가 와도 이 슬롯은 판정하지 않고 그대로
        적는다. 도메인이 특정 필드를 읽어야 할 때만 `HubWhitelistReport.from_raw` 로
        그 자리에서 느슨하게 복원한다.

        Args:
            hub_id: 대상 허브. 존재하지 않으면(부르는 쪽이 이미 확인했어야 하는 경우)
                0행 UPDATE 로 조용히 끝난다 — 이 슬롯은 U 지만 `update(mutate)` 와 달리
                부재를 예외로 승격하지 않는다. 유일 호출부(MQTT 구독자의 `hub_status`
                콜백)는 이미 그 허브의 존재를 전제로 도는 경로라 이 자리에서 다시
                존재를 확인할 이유가 없다.
            report: 허브가 보낸 `whitelist` 객체 원문(JSON object).
            observed_at: 이 보고를 받은 시각.
        """
        ...

    def get_whitelist_report(self, *, hub_id: UUID) -> tuple[Optional[dict], Optional[datetime]]:
        """`record_whitelist_report` 가 써 둔 원문과 관측 시각을 그대로 읽는다.

        NOTE **3단계에서 새로 연 R 짝이다.** `Hub` 엔티티가 이 값을 필드로 안 가지므로
        (§3 D3 — 정본이 아니라 관측) `find`/`find_by` 로는 이 값을 못 읽는다. 쓰기 전용
        원자(`record_whitelist_report`)를 열 때 그 읽기 짝을 같이 안 열어서 생긴 구멍을
        `HubWhitelistPublishService`(발행 전 capacity 확인)와 `GetHubWhitelistUsecase`
        (조회 응답의 `reported`)가 메운다.

        **판정하지 않는다** — `record_whitelist_report` 와 같은 원칙이다. 원문(dict)을
        그대로 돌려주고, 도메인이 필요한 필드만 `HubWhitelistReport.from_raw` 로 그
        자리에서 느슨하게 복원한다.

        Returns:
            `(report, observed_at)`. 허브가 한 번도 보고하지 않았거나 `hub_id` 가
            없으면 `(None, None)` — 이 슬롯은 U 짝처럼 부재를 예외로 승격하지 않는다.
        """
        ...
