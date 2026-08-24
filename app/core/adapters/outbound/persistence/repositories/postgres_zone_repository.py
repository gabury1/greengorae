"""adapters/outbound · PostgresRepository — `ZoneRepository` 포트의 Postgres 구현.

존 행의 저장·복원과, 존에 매달린 에어컨 배정을 맡는다. 업무 판정은 지지 않는다 — 값 검사도
전이 판정도 위층이 이미 걸었고, 여기는 Row 와 엔티티 사이를 오가며 문장을 발행할 뿐이다.

- **raw `text()` 가 없다.** 순수 CRUD·단건 SELECT 는 물론 배정 갱신까지 `orm/*` 매핑
  (`__table__`)에 SQLAlchemy Core 표현식을 얹어 짠다.
- **`delete` 가 남의 테이블을 만진다.** 존을 가리키면서 `ondelete` 가 없는(= NO ACTION)
  참조 넷 — `AirconRow.zone_id` · `ComfortFeedbackRow.zone_id` ·
  `ZoneOperationModeRow.zone_id` · `ZoneScheduleChangeRow.zone_id` — 을 자기 트랜잭션 안에서
  함께 푼다. `ZoneScheduleRow.zone_id` 만 CASCADE 라 이 파일에 그 문장이 없다.
  저장소 교차는 아니다 — import-linter 독립성 계약의 노드는
  `postgres_*_repository` 모듈이고 `orm/*` 은 공유 헬퍼라 빠져 있다(선례:
  `postgres_node_repository` 의 `HubRow` 읽기, `postgres_aircon_repository` 의 `NodeRow`
  쓰기). 자리 근거는 그 슬롯 docstring 이다 — FK 가 NO ACTION 이라 해제와 행 삭제를 두
  트랜잭션으로 가르면 그 사이가 양방향으로 깨진다.
  **배정 갱신은 여기 없다.** 존에 에어컨을 붙이고 떼는 것은 `aircons` 정본
  (`AirconRepository.update`)이 진다 — 1:N 이라 UPDATE 한 문장이고, 문장이 하나면 그
  자체로 원자적이라 이 파일에 원자 슬롯을 둘 이유가 없다(포트 docstring).
- **에러 번역이 없다.** `IntegrityError` 를 제약 이름으로 갈라 도메인 예외로 바꾸는 층이
  여기 없고, 부재도 예외가 아니라 `None`/`False` 로 돌려준다. 어휘가 없어서가 아니다 —
  `ZoneErrorCode` 는 이미 섰고, **부재를 그 어휘로 옮기는 자리를 한 층 위(유즈케이스)로
  골랐기 때문이다**(근거의 정본은 포트 docstring). 이 파일을 형제 어댑터
  (`postgres_aircon_repository`)와 같은 모양으로 접는 일은 그 선택을 뒤집는 별건이다.
  `IntegrityError` 만은 여전히 무번역으로 나간다 — 이름 충돌을 흔한 경우에 잡는 것은 창구의
  선판정(`ZoneService.is_name_taken`)이고, 그 선판정과 저장 사이의 경쟁은 안 닫혔다.

## 락 순서 — `zones → aircons → hubs → nodes`

**이 레포의 정본은 `aircons → hubs → nodes` 이고**(셋을 다 잡는 유일한 자리인
`postgres_node_repository.claim_slot` docstring), 존은 그 **바깥**이다. 존이 에어컨을
소유하는 방향이라(`aircons.zone_id`) 존을 만지는 트랜잭션은 반드시 aircons 를 뒤에 잡는다.

    zones → aircons → hubs → nodes

이 파일에서 그 순서를 실제로 쓰는 자리는 `delete` 하나다 — zones 를 `FOR UPDATE` 로 잡고
그 다음 aircons 를 해제한다. 나머지 경로는 전부 이 순서의 부분열이다
(`AirconRepository.update`·`delete` = aircons → nodes, `HubService.unassign` = hubs → nodes).

**존 축의 잎들은 그 사슬을 늘리지 않는다.** `comfort_feedback`·`zone_operation_modes`·
`zone_schedule_changes`·`zone_schedules` 는 존에만 매달린 표라 자기 뒤에 아무것도 없다.
그것들을 만지는 다른 경로도 사슬을 `zones` 머리에서만 만나게 하므로 AB-BA 가 되지 않는다.
경로는 넷이고, `zones` 를 잡는 방식이 갈린다.

- `postgres_zone_schedule_repository` 의 쓰기 셋(`create`·`update`·`delete`) ·
  `postgres_zone_operation_mode_repository.schedule`
  — `zones` 를 `FOR NO KEY UPDATE` 로 **먼저 명시적으로** 잡고 잎을 만진다(강도의 근거는
  앞 파일 모듈 docstring 의 "락 강도").
- **이 파일의 `find(for_update=True)`** — 잎을 하나도 안 만지고 `zones` 만 잠근다. 존을
  고치려는 것이 아니라 자물쇠로 쓰는 자리라(되돌리기), 강도도 위 둘과 같다. 사슬을 늘리지
  않는 것은 여기서 끝나서가 아니라 **그 뒤를 같은 트랜잭션의 위 첫 줄이 잇기 때문**이다 —
  되돌리기는 이 락 뒤에 시간표 쓰기 슬롯을 부르고, 그때 잡히는 것은 방금 잡은 같은 행이다.
- `postgres_feedback_repository.create` — 명시적 락이 없다. `comfort_feedback` INSERT 의
  FK 검사가 `zones` 에 **암묵 락**(`FOR KEY SHARE`)을 잡을 뿐이고, 그 락은 INSERT 문장
  자체가 잡으므로 "먼저"라고 말할 순서도 없다. 그래도 AB-BA 가 안 되는 근거는 **이
  트랜잭션이 기다릴 수 있는 자원이 `zones` 하나뿐**이라는 것이다 — 잎에는 새 행을 넣을
  뿐이라 남이 쥔 잎 행을 기다리는 일이 없고, 그래서 이 경로가 고리의 한 변이 되지 못한다
  (`FOR KEY SHARE` 가 실제로 부딪히는 상대도 이 파일 `delete` 의 `FOR UPDATE` 하나다).
  이 슬롯이 언젠가 `zones` 를 명시적으로 잡게 되면 그 순서는 위 줄과 같아야 한다.

`postgres_zone_schedule_change_repository.record` 는 이 셋에 안 든다 — 자기 경계를 열지
않고 시간표를 고치는 트랜잭션(= 위 첫 줄)에 합류한다(그 파일 docstring).

잎끼리 순서를 정할 필요는 없다 — 잎 둘을 한 트랜잭션에서 함께 잡는 자리가 이 파일의
`delete` 하나뿐이다.

**뒤집으면 무슨 일이 나나.** 한 매장에서 "에어컨 폐기"와 "존 배정 갱신"이 겹치는 것은
설치·정리 SOP 에서 실제로 일어난다. 이 파일이 aircons 를 먼저 잡고 zones 를 나중에 잡으면
그 둘이 AB-BA 가 되고, Postgres 가 한쪽을 죽인다 — `OperationalError: deadlock detected` 이고
번역기가 없으니 **무번역 500** 이다. 그 실패는 재현이 어렵고 로그에 도메인 어휘가 하나도 안
남는다. 그래서 순서를 여기 적어 두고, 존을 만지는 새 경로는 이 순서를 따른다.

주요 협력자:
- `session_factory` — container 소유의 단일 `sessionmaker`. 저장소가 자기 세션을 만들지
  않는다(엔진 주입이 아닌 것은 형제 저장소들과 동형).
"""

from __future__ import annotations

from typing import Callable, Optional
from uuid import UUID

from sqlalchemy import delete, insert, select, update
from sqlalchemy.engine import RowMapping
from sqlalchemy.orm import Session, sessionmaker

from app.core.adapters.outbound.persistence.orm.device import AirconRow
from app.core.adapters.outbound.persistence.orm.feedback import ComfortFeedbackRow
from app.core.adapters.outbound.persistence.orm.zone import ZoneRow
from app.core.adapters.outbound.persistence.orm.zone_operation_mode import ZoneOperationModeRow
from app.core.adapters.outbound.persistence.orm.zone_schedule_change import ZoneScheduleChangeRow
from app.core.adapters.outbound.persistence.support.zone_row_converters import to_zone
from app.core.adapters.outbound.persistence.write_tx import read_tx, write_tx
from app.core.domain.models.zone.zone import Zone
from app.core.ports.repositories.zone_repository import ZoneRepository


class PostgresZoneRepository(ZoneRepository):
    """메서드 하나 = `Session` 하나(open → commit/rollback → close).

    쓰기 메서드는 `write_tx()`(persistence/write_tx.py)로 열어 정상 종료 시 커밋하고,
    읽기 메서드는 `session_factory()` 를 직접 열어 커밋 없이 `with` 종료 시
    `Session.close()` 의 암묵적 rollback 으로 닫는다 — **어느 헬퍼를 쓰는지가 곧 그
    메서드의 읽기/쓰기 구분이다.** 한 슬롯이 여러 문장을 발행해도 그 한 세션 안이라
    쪼개지지 않는다: `delete` 는 락 SELECT → 존을 가리키는 참조 넷의 해제 → 행 삭제를 한
    트랜잭션에서 낸다.

    NOTE 그 읽기/쓰기 구분 규율의 대가: **읽기 슬롯은 주변 `UnitOfWork` 세션에 합류하지
    않는다**(`read_tx()` 를 쓰는 저장소들과 갈리는 자리다).

    ## 그 규율의 예외가 하나다 — `find(for_update=True)`

    **잠그는 갈래만 `read_tx()` 로 연다.** 안 잠그는 `find(for_update=False)` 는 그대로
    `session_factory()` 를 직접 열고, 이 파일의 다른 읽기 슬롯(`find_all`)도 그대로다.

    예외의 근거는 `for_update` 라는 인자의 뜻 그 자체다 — *"고칠 셈으로 읽는다"*(포트
    docstring). 읽은 값으로 판정해 곧 그 행을 고칠 자리라면 판정과 쓰기가 **한 트랜잭션**
    이어야 하고, 그렇지 않으면 이 슬롯이 잡은 락은 `with` 가 닫히는 순간 풀려 아무 창도
    안 닫는다. 락을 켜 놓고 창이 안 닫히는 것이 락을 안 켠 것보다 나쁘다 — 호출부가 닫힌
    줄 알기 때문이다.

    **점유자가 하나다.** `RevertScheduleChangeUsecase` 가 경계 안에서 존을 잠그고, 그
    락 뒤에서 최신 묶음과 시간표를 다시 읽어 되돌릴 값을 세운다. 그 창구가 지는 병
    (판정 재료를 락 밖에서 읽어 낡은 값을 되쓴다)은 이 합류 없이는 못 닫힌다.

    **나머지 읽기 슬롯을 따라 올리지 마라.** 올리면 위 읽기/쓰기 구분이 사라지고, 무엇보다
    `UnitOfWork` 안에서 불린 조회가 조용히 그 트랜잭션의 스냅샷을 보게 된다 — 그 변화는
    호출부 어디에도 안 적힌다.
    """

    def __init__(self, session_factory: sessionmaker[Session]):
        self.session_factory = session_factory

    # ------------------------------------------------------------------ #
    # Helpers                                                              #
    # ------------------------------------------------------------------ #

    @staticmethod
    def _zone(row: RowMapping) -> Zone:
        return to_zone(row)

    # ------------------------------------------------------------------ #
    # Zone CRUD                                                            #
    # ------------------------------------------------------------------ #

    def create(self, zone: Zone) -> Zone:
        zones = ZoneRow.__table__
        with write_tx(self.session_factory) as session:
            row = (
                session.execute(
                    insert(zones)
                    .values(
                        # 식별자와 시각은 엔티티가 들고 온다 — 어댑터가
                        # gen_random_uuid()/now() 로 만들지 않는다(`Zone.provision`).
                        # `status` 도 컬럼 기본값(`server_default 'ACTIVE'`)에 안 맡기고
                        # 엔티티 값을 명시한다: 컬럼을 안 적으면 "DB 가 정하는 칸"이라는
                        # 선언이 되고, 그러면 초기 상태의 단일 진실원이 도메인에서 스키마로
                        # 조용히 옮겨간다.
                        # 컬럼을 전부 이름으로 부르는 것이 C 슬롯의 계약이다 —
                        # tests/unit/test_orm_conventions.py 의 `test_insert_names_every_column`
                        # 이 `.values()` 키 집합을 테이블 컬럼과 통째로 맞댄다.
                        id=zone.id,
                        store_id=zone.store_id,
                        name=zone.name,
                        status=zone.status.value,
                        created_at=zone.created_at,
                        updated_at=zone.updated_at,
                    )
                    .returning(*zones.c)
                )
                .mappings()
                .first()
            )
        # 입력 엔티티가 아니라 RETURNING 행으로 재구성해 돌려준다(포트 docstring).
        return self._zone(row)

    def find(self, *, store_id: UUID, zone_id: UUID, for_update: bool = False) -> Optional[Zone]:
        # 경계 술어가 항상 걸린다 — 이 포트에는 `ANY_STORE` arm 이 없다(포트 docstring).
        zones = ZoneRow.__table__
        statement = select(zones).where(zones.c.id == zone_id, zones.c.store_id == store_id)
        if for_update:
            # 고칠 셈으로 읽는 자리 — 계약은 포트 docstring 이 진다. 매치하는 행이 없으면
            # 잠기는 것도 없다.
            #
            # 강도가 `FOR NO KEY UPDATE` 다(`key_share=True`). 이 락을 켜는 오늘의 유일한
            # 호출부는 존 행을 **고치려는 것이 아니라 자물쇠로 쓴다**(되돌리기) — 그래서
            # 같은 존을 잠그는 형제 슬롯(`postgres_zone_schedule_repository` 의 쓰기 셋 ·
            # `postgres_zone_operation_mode_repository.schedule`)과 같은 강도여야 한다.
            # 직렬화는 그대로 산다(`FOR NO KEY UPDATE` 끼리 충돌한다). `FOR UPDATE` 로
            # 올리면 자식 FK INSERT 가 잡는 `FOR KEY SHARE` 와 부딪혀, 그 INSERT 를 먼저
            # 낸 트랜잭션(`comfort_feedback` → `create_feedback_usecase`)이 존 락으로
            # 올라오는 순간 데드락이 난다 — 번역기가 없어 무번역 500 이다.
            statement = statement.with_for_update(key_share=True)
        # 잠그는 갈래만 `read_tx()` 다 — 주변 `UnitOfWork` 세션이 있으면 빌려 쓴다. 그래야
        # 이 락이 슬롯 밖까지, 즉 그 경계가 커밋할 때까지 산다. 안 잠그는 갈래는 그대로
        # 자기 세션을 연다(클래스 docstring 의 "그 규율의 예외가 하나다").
        opener = read_tx(self.session_factory) if for_update else self.session_factory()
        with opener as session:
            # `.first()` 가 아니라 `.one_or_none()` — 이 슬롯은 "단건"을 반환형(`| None`)으로
            # 주장하고, 그 주장을 지지하는 것은 PK 유일성뿐이다. `.first()` 는 2행이 나와도
            # 첫 번째를 조용히 돌려주므로 주장이 깨져도 아무도 모른다.
            row = session.execute(statement).mappings().one_or_none()
        if row is None:
            return None
        return self._zone(row)

    def find_all(self, *, store_id: UUID) -> list[Zone]:
        # 접힌 존도 포함한다 — 거르는 축은 아직 안 열었다(포트 docstring).
        zones = ZoneRow.__table__
        with self.session_factory() as session:
            rows = (
                session.execute(
                    select(zones).where(zones.c.store_id == store_id).order_by(zones.c.created_at)
                )
                .mappings()
                .all()
            )
        return [self._zone(row) for row in rows]

    def update(self, *, store_id: UUID, zone_id: UUID, mutate: Callable[[Zone], None]) -> Optional[Zone]:
        zones = ZoneRow.__table__
        with write_tx(self.session_factory) as session:
            # (1) 경계 술어를 락 술어에 함께 건다. WHERE 에 store_id 까지 걸려 있어 소유권
            #     경계가 원자적으로 보장된다 — 판정과 갱신 사이에 TOCTOU 창이 없다.
            locked = (
                session.execute(
                    select(zones).where(zones.c.id == zone_id, zones.c.store_id == store_id).with_for_update()
                )
                .mappings()
                .first()
            )
            if locked is None:
                # 부재를 예외가 아니라 값으로 말한다 — 번역은 창구가 진다(포트 docstring).
                return None

            # (2) 잠근 행 → 엔티티 복원. 저장값 그대로 — 표시 판정도 관용 강하도 없다.
            entity = self._zone(locked)
            # (3) 호출자가 준 콜백(= 엔티티 메서드). 예외를 내면 아래 UPDATE 는 발행되지
            #     않고 write_tx 가 커밋 없이 끝나 롤백된다.
            mutate(entity)

            # (4) 통짜 UPDATE. zones 컬럼 집합이 엔티티 필드 집합과 정확히 맞아떨어진다
            #     (엔티티에 없는 컬럼 0). 개수는 여기 안 적는다 — 컬럼이 늘 때 산문만 낡는다.
            #     **드리프트 실패는 한 방향으로만 난다.** `.values()` 에서 빠진 컬럼은
            #     UPDATE 가 아예 건드리지 않으므로 저장값이 그대로 남는다. 위험한 쪽은
            #     반대다 — 마이그레이션이 컬럼을 더하고 엔티티에 (기본값 있는) 필드가
            #     생기면, (2)의 복원이 그 기본값을 집어들고 mutate 가 그 값을 바꿔도 아래
            #     `.values()` 에 없어서 **저장이 조용히 유실**된다(예외 0, 로그 0).
            #     세 집합(테이블 컬럼 · 엔티티 필드 · 아래 `.values()` 키)이 어긋나는
            #     순간은 tests/unit/test_orm_conventions.py 의 드리프트 래칫이 잡는다.
            row = (
                session.execute(
                    update(zones)
                    .where(zones.c.id == zone_id, zones.c.store_id == store_id)
                    .values(
                        store_id=entity.store_id,
                        name=entity.name,
                        status=entity.status.value,
                        created_at=entity.created_at,
                        updated_at=entity.updated_at,
                    )
                    .returning(*zones.c)
                )
                .mappings()
                .first()
            )
            # (4-1) 오늘은 도달 불가다 — (1)의 락 술어와 (4)의 UPDATE 술어가 같은
            #     `id AND store_id` 라 락이 잡힌 행은 반드시 갱신된다. 그래도 막는 이유는
            #     **두 술어 중 한쪽만 손대는 것이 실제로 일어나는 변경**이기 때문이다. 그
            #     순간 여기가 0행이 되고, 방어가 없으면 (5)의 `to_zone(None)` 이 TypeError
            #     로 터져 부재 신호가 무번역 500 으로 열화한다.
            if row is None:
                return None
        # (5) 갱신된 행으로 재구성해 반환.
        return self._zone(row)

    def delete(self, *, store_id: UUID, zone_id: UUID) -> bool:
        """존 삭제 — 존을 가리키는 참조를 전부 풀고 행 삭제까지 한 트랜잭션으로.

        (1) 잠그는 SELECT 에 **경계 술어를 함께 건다**(U 슬롯과 같은 등급). 경계 확인과
            삭제가 다른 세션으로 갈리면 그 사이가 TOCTOU 창이다.
        (2) **락 순서 `zones → aircons → 존 축 잎들`** — 모듈 docstring 의 정본
            `zones → aircons → hubs → nodes` 의 부분열이고, 잎들은 그 뒤에 붙어 사슬을
            늘리지 않는다. 존을 먼저 잡으므로 aircons 를 먼저 잡는 경로들
            (`AirconRepository.update`·`delete`)과 AB-BA 가 되지 않는다. **이 순서를
            뒤집지 마라** — 락이 해제보다 먼저여야 아래 FK 500 이 안 난다.
        (3) 해제 → 삭제(FK 의존 순서). 아래 표의 NO ACTION 넷 중 하나라도 참조를 남긴 채
            DELETE 를 내면 IntegrityError 다.

        **참조 다섯 · 문장 넷.** 존을 가리키는 FK 와 이 슬롯의 처리가 짝을 이룬다.

            aircons.zone_id                NO ACTION → `zone_id` 만 NULL · 행은 남는다
            comfort_feedback.zone_id       NO ACTION → `zone_id` 만 NULL · 행은 남는다
            zone_schedule_changes.zone_id  NO ACTION → `zone_id` 만 NULL · 행은 남는다
            zone_operation_modes.zone_id   NO ACTION → **행을 지운다**
            zone_schedules.zone_id         CASCADE   → 문장 없음 · (6)이 DB 에 맡긴다

        **귀속 해제는 푸는 것이지 지우는 것이 아니다 — 그 행이 존 없이도 읽힐 때만.**
        `comfort_feedback` 과 `zone_schedule_changes` 는 `store_id` 를 NOT NULL 로 들고 있어
        존을 비워도 매장이 행을 계속 진다. 손님이 낸 반응과 시간표가 바뀐 내력은 관리자의
        존 정리로 사라질 값이 아니고, 매장 축으로 읽는 경로들이 그 행을 계속 본다.

        **`zone_operation_modes` 만 행째 지운다 — 판단이다.** 근거 셋:
          · 그 표에는 `store_id` 가 없다. 위 둘에서 해제가 성립하는 근거가 바로 그 칸인데,
            여기서 `zone_id` 를 비우면 **어느 매장 것인지도 말 못 하는 행**이 남는다.
          · 이 표를 읽는 술어가 전부 `zone_id` 로 시작한다. 오늘 실제로 도는 것은
            `PostgresZoneModeQueries.find_modes_by_store` 하나이고(`ListZonesUsecase` 가
            부른다), 그것도 매장의 존 id 를 먼저 뽑아 `modes.zone_id.in_(…)` 로 좁힌다 —
            `zone_id` 가 비면 어느 목록에도 안 걸린다. 포트의 형제 슬롯 `find_effective`
            도 같은 모양이지만 **프로덕션 호출자가 오늘 0 이라 근거로 세지 않는다** —
            그 이름이 `app/` 에서 닿는 자리는 포트·구현·주석뿐이다. 비운 행을 매치하는
            질의가 하나도 없어 남겨도 아무도 못 읽는다.
          · 뜻으로도 그 행은 이력이 아니라 **판정 입력**이다 —
            `zone_mode_service.resolve_mode` 가 읽어 *지금 이 존이 무엇으로 도나* 를 정하는
            값이라, 존이 없으면 판정할 대상이 없다. *"그때 사장님이 수동으로 돌렸다"* 는
            사람이 읽을 기록은 `SetZoneOperationModeUsecase` 가 `store_id` 와 함께 남기는
            감사 이벤트(`zone_operation_mode_set`)가 지므로 존이 사라져도 남는다.
        컬럼을 nullable 로 여는 쪽은 마이그레이션을 하나 더 쓰고 *"모든 지시는 존에
        매인다"* 는 `NOT NULL` 을 영구히 내주는데, 위 셋 때문에 그 대가로 사는 것이 없다.

        NOTE **이 해제 목록이 완전한지는 여기 산문으로 지킬 수 없다.** 존을 참조하는 FK 가
        또 늘면 그때 이 슬롯이 함께 안 바뀌는 것이 실패 지점이다. 짝을 재는 법은 둘이다.

            psql "$TEMPIO_TEST_DATABASE_URL" -c "\\d zones"    # 'Referenced by' 절

          그 절의 줄 수가 위 표의 줄 수와 같아야 하고, 줄마다 대응이 이래야 한다 —
          `ON DELETE CASCADE` 가 붙은 줄만 이 슬롯에 문장이 없고, 나머지는 전부 아래에
          UPDATE 든 DELETE 든 자기 문장이 있다. 산문은 낡으므로 **그 짝을 실제로 붙잡는
          것은 `tests/unit/test_zone_repository_contract.py` 의
          `TestEveryZoneReferenceIsReleased`** 다: `Base.metadata` 에서 zones 를 가리키는
          FK 를 전부 긁어(= 'Referenced by' 절의 ORM 쪽 사본) 이 슬롯이 발행하는 문장
          목록과 맞댄다. FK 가 하나 늘고 이 슬롯이 안 바뀌면 거기서 빨개진다.
        """
        zones = ZoneRow.__table__
        aircons = AirconRow.__table__
        comfort_feedback = ComfortFeedbackRow.__table__
        operation_modes = ZoneOperationModeRow.__table__
        schedule_changes = ZoneScheduleChangeRow.__table__
        with write_tx(self.session_factory) as session:
            # (1) 경계 술어를 락 술어에 함께 건다 — 0행이면 여기서 끝난다(타 매장 부재).
            #     이 락이 잡히기 전에는 아래 어떤 문장도 발행되지 않는다.
            locked = (
                session.execute(
                    select(zones.c.id)
                    .where(zones.c.id == zone_id, zones.c.store_id == store_id)
                    .with_for_update()
                )
                .mappings()
                .one_or_none()
            )
            if locked is None:
                return False

            # (2) 배정 해제. 락을 쥔 뒤에 발행되므로, 락을 기다리는 동안 커밋된 배정도 이
            #     문장이 본다(READ COMMITTED — 문장 시작 시점에 다시 읽는다).
            #     **`aircons.updated_at` 을 안 건드린다 — 결정이다.** 이 경로에는 앱
            #     시계를 내려보낼 인자가 없어 `func.now()` 밖에 못 쓰는데, 같은 컬럼을
            #     `PostgresAirconRepository.update` 가 엔티티 값(앱 시계)으로 쓰므로 찍는
            #     순간 **한 컬럼이 두 시계로 갈린다**(clock 규약 §4 (c)). 뜻으로도 아니다 —
            #     존이 사라져 배정이 풀린 것은 그 에어컨의 프로필이 바뀐 것이 아니다
            #     (`Aircon.leave_zone` 과 마이그레이션 `20260814_0001` 이 같은 선택을 했다).
            session.execute(
                update(aircons)
                .where(aircons.c.zone_id == zone_id, aircons.c.store_id == store_id)
                .values(zone_id=None)
            )
            # (3) 피드백 귀속 해제. 이것도 안 풀면 아래 DELETE 가 FK 로 막힌다
            #     (`fk_comfort_feedback_zone_id_zones`). 행을 지우지 않고 `zone_id` 만 되돌리는 근거는
            #     docstring 에 있다 — 매장 귀속은 `store_id` 가 계속 진다.
            #     `created_at` 은 안 건드린다: DB 시계를 유지해야 하는 컬럼이고, 그 값이
            #     움직이면 자동제어 중지 창 판정과 이벤트 피드 커서가 함께 흔들린다.
            session.execute(
                update(comfort_feedback)
                .where(
                    comfort_feedback.c.zone_id == zone_id,
                    comfort_feedback.c.store_id == store_id,
                )
                .values(zone_id=None)
            )
            # (4) 모드 지시는 행째 지운다. 매장 술어가 없는 것은 이 표에 `store_id` 가
            #     없어서다 — 경계는 (1)의 락이 이미 세웠고, 여기 술어는 그 잠긴 존 하나다.
            #     지우는 근거는 docstring 에 있다: 이 행은 존 없이 읽히지 않는다.
            session.execute(delete(operation_modes).where(operation_modes.c.zone_id == zone_id))
            # (5) 이력 귀속 해제. `comfort_feedback` 과 같은 패턴이다 — `store_id` 가
            #     매장 귀속을 계속 지므로 행이 미아가 되지 않고, 시간표가 왜 그렇게 됐는지를
            #     읽는 추적 창구가 그 행을 계속 본다.
            #     `created_at` 은 안 건드린다: DB 시계를 유지해야 하는 컬럼이고, 그 값이
            #     움직이면 추적 목록의 커서가 흔들린다.
            session.execute(
                update(schedule_changes)
                .where(
                    schedule_changes.c.zone_id == zone_id,
                    schedule_changes.c.store_id == store_id,
                )
                .values(zone_id=None)
            )
            # (6) 삭제 문장에도 매장 술어를 함께 건다. (1)의 락 술어와 같아서 오늘은 결과가
            #     달라질 수 없지만, 두 술어 중 한쪽만 손대는 것이 실제로 일어나는 변경이다.
            #     `zone_schedules` 는 여기서 함께 사라진다 — 그 FK 만 CASCADE 라 문장이 없다.
            session.execute(delete(zones).where(zones.c.id == zone_id, zones.c.store_id == store_id))
        return True
