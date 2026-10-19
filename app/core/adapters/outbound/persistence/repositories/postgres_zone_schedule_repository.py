"""adapters/outbound · PostgresRepository — `ZoneScheduleRepository` 포트의 Postgres 구현."""

from __future__ import annotations

from datetime import time
from typing import Callable
from uuid import UUID

from sqlalchemy import delete, select, update as sa_update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import RowMapping
from sqlalchemy.orm import Session, sessionmaker

from app.core.adapters.outbound.persistence.orm.zone import ZoneRow
from app.core.adapters.outbound.persistence.orm.zone_schedule import ZoneScheduleRow
from app.core.adapters.outbound.persistence.write_tx import read_tx, write_tx
from app.core.domain.models.zone.schedule import ZoneSchedule
from app.core.ports.repositories.zone_schedule_repository import ZoneScheduleRepository


class PostgresZoneScheduleRepository(ZoneScheduleRepository):
    """메서드 하나 = `Session` 하나(open → commit/rollback → close).

    쓰기 메서드는 `write_tx()`(persistence/write_tx.py)로 열어 정상 종료 시 커밋하고,
    읽기 메서드는 `session_factory()` 를 직접 열어 커밋 없이 `with` 종료 시
    `Session.close()` 의 암묵적 rollback 으로 닫는다 — **어느 헬퍼를 쓰는지가 곧 그
    메서드의 읽기/쓰기 구분이다**(형제 어댑터 `PostgresZoneRepository` 와 같은 규율).
    쓰기 셋(`create`·`update`·`delete`)은 존 락 SELECT 로 시작해 자기 문장을 그 한 세션
    안에서 낸다.

    NOTE 그 읽기/쓰기 구분 규율의 대가: 한 트랜잭션 안에서 저장한 뒤 같은 값을 다시 읽어
    응답에 싣는 창구는 쓰기 슬롯의 반환값을 쓰면 되고, 그래서 `create`·`update` 가
    `RETURNING` 행으로 엔티티를 재구성해 돌려준다.

    ## 그 규율의 예외가 하나다 — `find_all` 은 `read_tx()` 로 연다

    **주변 `UnitOfWork` 세션이 있으면 빌려 쓴다.** 없으면 자기 세션을 여니, 경계 **밖**에서
    부르는 호출자(`GetZoneScheduleUsecase` · `SaveZoneScheduleUsecase` ·
    `CreateFeedbackUsecase` · `ExpandFeedbackUsecase`)의 동작은 한 톨도 안 바뀐다.

    예외의 근거는 **경계 안에서 방금 쓴 것을 되읽는 호출자**다. 시간표 편집
    (`SaveZoneScheduleUsecase`)은 편집을 전부 적용한 뒤 같은 경계 안에서 그 존의 전량을 읽어
    응답에 싣는다 — 자기 세션을 열면 아직 커밋되지 않은 자기 편집을 못 봐서 응답이 저장 전
    시간표를 말한다.

    NOTE **합류가 존 락을 주지는 않는다.** 락은 이 파일의 쓰기 셋이 각자 첫 단계로 잡지 경계가
    잡는 것이 아니다. 그래서 이 목록으로 *"무엇을 고칠지"* 를 정하는 호출자
    (`ExpandFeedbackUsecase`)는 경계 안에서 읽어도 그 선정이 락 밖이고, 그 창은 `update` 의
    콜백에서 **락이 잡은 값을 다시 보는 것**으로 닫는다(그 창구가 실제로 그렇게 한다).

    **쓰기 셋은 그대로 `write_tx()` 다.** 어느 헬퍼를 쓰는지로 읽기/쓰기를 가르는 규율은
    이 예외 뒤에도 산다 — `read_tx` 는 커밋하지 않는다.
    """

    def __init__(self, session_factory: sessionmaker[Session]):
        self.session_factory = session_factory

    # ------------------------------------------------------------------ #
    # Helpers                                                              #
    # ------------------------------------------------------------------ #

    @staticmethod
    def _schedule(row: RowMapping) -> ZoneSchedule:
        """행 → `ZoneSchedule` **정본 복원**. 저장값 그대로 세운다.

        `support/zone_row_converters.py` 로 올리지 않는다 — 그 파일이 존재하는 이유는
        같은 행 모양을 **두 갈래**(정본 저장소·조회 구현)가 세워서인데, `zone_schedules`
        에는 오늘 조회 갈래가 없다(이 판이 여는 Queries 는 모드와 이력 축이다). 둘째
        갈래가 서는 날 그때 올린다.

        `updated_at` 은 엔티티에 없어 버려진다 — 그 컬럼은 "언제 저장됐나" 라는 저장
        메타이고, 업무 판정이 읽는 값이 아니다(전환점의 뜻은 좌표와 `setpoint_c`·`rule`·
        `memo` 가 전부다).

        **S3 전환: `row["kind"]`·`row["rule"]` 을 읽는다.** `ZoneSchedule.kind` 가 계산
        속성이던 S1 때는 여기서 안 읽었다(읽어도 실을 데가 없었다 — 세터가 없고 생성자
        키워드로 넘길 통로가 없었다). `kind` 가 독립 필드로 승격한 지금은 저장값을 그대로
        실어야 한다 — 안 읽으면 `RULE` 행(그 값도 `setpoint_c IS NULL`)이 기본값 `OFF` 로
        조용히 복원되고, 그 값을 실은 발사기가 규칙 구간에 끄기를 쏜다. `row["rule"]` 은
        `JSONB(none_as_null=True)` 라 파이썬에 dict 또는 `None` 으로 온다 — `ZoneSchedule`
        생성자가 dict 를 `ZoneScheduleRule` 로 그대로 코어싱한다.
        """
        return ZoneSchedule(
            zone_id=row["zone_id"],
            iso_weekday=row["iso_weekday"],
            at=row["at"],
            kind=row["kind"],
            setpoint_c=row["setpoint_c"],
            rule=row["rule"],
            memo=row["memo"],
        )

    # ------------------------------------------------------------------ #
    # 조회                                                                 #
    # ------------------------------------------------------------------ #

    def find_all(self, *, store_id: UUID, zone_id: UUID) -> list[ZoneSchedule]:
        schedules = ZoneScheduleRow.__table__
        zones = ZoneRow.__table__
        # 경계 술어가 `zones` 를 지나서 걸린다 — 이 테이블에는 `store_id` 가 없다(D3).
        # 조인을 빼면 남의 매장 존의 시간표가 그대로 딸려 나온다.
        statement = (
            select(schedules)
            .join(zones, zones.c.id == schedules.c.zone_id)
            .where(schedules.c.zone_id == zone_id, zones.c.store_id == store_id)
            # 정렬을 저장소가 진다 — 호출자마다 다시 정렬하면 화면과 판정의 순서가 갈린다.
            .order_by(schedules.c.iso_weekday, schedules.c.at)
        )
        # `read_tx()` 다 — 주변 `UnitOfWork` 세션이 있으면 빌린다(클래스 docstring 의
        # "그 규율의 예외"). 없으면 자기 세션을 여니 경계 밖 호출자의 동작은 안 바뀐다.
        with read_tx(self.session_factory) as session:
            rows = session.execute(statement).mappings().all()
        return [self._schedule(row) for row in rows]

    def find_on_weekday_for_stores(self, *, store_ids: list[UUID], iso_weekday: int) -> list[ZoneSchedule]:
        if not store_ids:
            return []
        schedules = ZoneScheduleRow.__table__
        zones = ZoneRow.__table__
        # 경계는 `find_all` 과 같이 `zones` 조인으로 건다. 요일로만 좁히고 "앞선 마지막
        # 전환점" 은 도메인이 고른다(포트 docstring).
        statement = (
            select(schedules)
            .join(zones, zones.c.id == schedules.c.zone_id)
            .where(zones.c.store_id.in_(store_ids), schedules.c.iso_weekday == iso_weekday)
            .order_by(schedules.c.zone_id, schedules.c.at)
        )
        # 틱은 경계 밖에서 부른다 — 읽기 규율대로 자기 세션을 연다.
        with self.session_factory() as session:
            rows = session.execute(statement).mappings().all()
        return [self._schedule(row) for row in rows]

    # ------------------------------------------------------------------ #
    # 행 단위 쓰기 — 셋 다 존 락을 먼저 잡는다                              #
    # ------------------------------------------------------------------ #

    def _lock_zone(self, session: Session, *, store_id: UUID, zone_id: UUID) -> bool:
        """쓰기 셋이 공유하는 첫 단계 — 경계 술어를 락 SELECT 에 함께 건다.

        **락 순서 `zones → zone_schedules`** 를 이 이 단계가 진다(모듈 docstring 의 정본).
        존을 먼저 잡는 경로(`PostgresZoneRepository.delete`)와 순서가 같다.

        `store_id` 를 술어에 같이 거는 이유는 남의 매장 존을 잠그지 않기 위해서다 —
        *"잠그는 사이에 이 존이 남의 매장 것이 된다"* 는 아니다: 존은 매장을 옮기지 않는다
        (`Zone` 에 그 전이가 없고, `zones.store_id` 를 적는 문장은
        `PostgresZoneRepository.update` 의 통짜 되쓰기 하나뿐인데 그것도 방금 잠근 행에서
        복원한 같은 값을 되쓴다).

        락이 실제로 사는 이유는 둘이다.
          · **존이 중간에 사라지는 것을 막는다.** 없으면 `create` 의 INSERT 가 FK 위반으로
            무번역 500 이 되는데, 락이 있으면 여기서 0행이라 부재를 값으로 접는다.
          · **같은 존의 동시 편집을 줄 세운다.** 좌표 충돌 선판정(`_taken`)이 이 락 안이라야
            판정과 쓰기 사이에 창이 없다.

        강도는 `FOR NO KEY UPDATE` 다(`key_share=True`). `FOR UPDATE` 로 잡으면 같은 존을
        가리키는 자식 FK INSERT 가 커밋까지 줄을 서고, 그 INSERT 를 먼저 낸 트랜잭션이 이
        락으로 올라오는 경로(`comfort_feedback` → `create_feedback_usecase`)에서 KEY SHARE
        승격이 겹쳐 데드락이 난다. 낮춰도 존 삭제 차단과 직렬화는 그대로다 — 근거와 실측은
        모듈 docstring 의 "락 강도" 절에 있다.

        Returns:
            잠갔으면 `True`. 존이 없거나 남의 매장 것이면 `False` — 그때 부르는 쪽은 어떤
            문장도 발행하지 않고 부재를 값으로 돌린다(포트 docstring).
        """
        zones = ZoneRow.__table__
        locked = (
            session.execute(
                select(zones.c.id)
                .where(zones.c.id == zone_id, zones.c.store_id == store_id)
                .with_for_update(key_share=True)
            )
            .mappings()
            .one_or_none()
        )
        return locked is not None

    @staticmethod
    def _taken(session: Session, *, zone_id: UUID, iso_weekday: int, at: time) -> bool:
        """그 좌표에 전환점이 이미 있나 — **존 락을 잡은 뒤에만 부른다.**

        `IntegrityError` 를 잡는 대신 미리 보는 이유는 트랜잭션이다. PK 위반이 나면 그
        트랜잭션은 그 자리에서 못 쓰게 되고(주변 `UnitOfWork` 경계까지 함께), 잡아서
        `ValueError` 로 옮겨 봐야 되살아나지 않는다. 존 락 안에서는 이 존의 전환점을 쓰는
        다른 트랜잭션이 없으므로(쓰기 셋이 전부 그 락을 먼저 잡는다) 이 판정과 뒤따르는
        문장 사이에 창이 없다.

        경계 술어를 안 건다 — 부르는 쪽이 방금 그 존을 경계와 함께 잠갔다.
        """
        rows = ZoneScheduleRow.__table__
        found = (
            session.execute(
                select(rows.c.zone_id).where(
                    rows.c.zone_id == zone_id,
                    rows.c.iso_weekday == iso_weekday,
                    rows.c.at == at,
                )
            )
            .mappings()
            .one_or_none()
        )
        return found is not None

    @staticmethod
    def _rule_json(schedule: ZoneSchedule) -> dict | None:
        """엔티티의 `rule` 값객체를 jsonb 에 실을 평 dict 로 편다.

        `JSONB(none_as_null=True)` 컬럼은 파이썬 dict 나 `None` 을 받는다 — pydantic
        모델 인스턴스를 그대로 넘기면 드라이버가 못 직렬화한다.

        `mode="json"` 을 쓰는 것은 기본 `model_dump()` 가 중첩 enum(`RuleComparison`·
        `RuleAction`) 자리에 **enum 멤버 객체**를 남기기 때문이다 — 다만 (정정, S5 검수
        5번, 2026-09-21) 그 값이 드라이버를 "터뜨린다" 는 옛 표현은 과장이었다.
        `RuleComparison`·`RuleAction` 이 `StrEnum` 이라 멤버 자체가 `str` 서브클래스라서,
        기본 덤프로 바꿔도(`schedule.rule.model_dump()`) 전량 초록인 것이 실측됐다 —
        `json.dumps` 도 psycopg 의 jsonb 바인딩도 `str` 서브클래스를 그냥 문자열로 받는다.
        **그래도 `mode="json"` 을 쓰는 이유는 조건이 하나 걸려서다**: 두 enum 이 언젠가
        `StrEnum` 이 아니게 되는 날(예: 값이 문자열이 아닌 enum 으로 바뀌거나 plain
        `Enum` 으로 되돌아가는 날) 기본 덤프는 그 순간부터 다시 깨진다 — `mode="json"`
        은 그 전제가 깨져도 안전한 쪽이라 미리 골라 둔 것이지, 지금 당장 안 쓰면 터지는
        것이 아니다.
        """
        return None if schedule.rule is None else schedule.rule.model_dump(mode="json")

    def create(
        self,
        *,
        store_id: UUID,
        zone_id: UUID,
        schedule: ZoneSchedule,
        mutate: Callable[[ZoneSchedule], ZoneSchedule] | None = None,
    ) -> ZoneSchedule | None:
        rows = ZoneScheduleRow.__table__
        with write_tx(self.session_factory) as session:
            if not self._lock_zone(session, store_id=store_id, zone_id=zone_id):
                return None
            if self._taken(session, zone_id=zone_id, iso_weekday=schedule.iso_weekday, at=schedule.at):
                raise ValueError(
                    f"그 좌표에 전환점이 이미 있습니다: {schedule.iso_weekday}요일 {schedule.at}"
                )
            # 존 락 뒤다 — 세울 값이 지금 시간표에 달린 호출자가 여기서 그것을 정한다.
            # 콜백이 예외를 내면 아래 INSERT 는 발행되지 않는다(`update` 의 3단계와 같다).
            # 콜백은 **검증을 마친 새 인스턴스**를 돌려준다(S3 — `ZoneSchedule` 이
            # `frozen=True` 라 제자리 대입이 없다. 근거는 `ZoneSchedule` 모듈 docstring).
            if mutate is not None:
                schedule = mutate(schedule)
            # `zone_id` 는 **인자**에서 온다: 엔티티가 든 값을 쓰면 방금 잠근 존 밖으로
            # 행이 저장돼, 경계를 통과한 호출이 남의 존 시간표를 덮는다(포트 docstring).
            # `updated_at` 은 넣지 않는다 — `server_default now()` 가 정하는 저장 메타이고,
            # 엔티티에 그 필드가 없어 내려보낼 앱 시계 자체가 없다. `memo`·`rule` 은 반대로
            # **넣는다**: 안 적은 전환점의 `None` 과 적은 문장이 여기서 갈린다.
            inserted = (
                session.execute(
                    pg_insert(rows)
                    .values(
                        zone_id=zone_id,
                        iso_weekday=schedule.iso_weekday,
                        at=schedule.at,
                        setpoint_c=schedule.setpoint_c,
                        # 엔티티가 든 값을 그대로 싣는다 — 손으로 다시 안 잰다(D25 이
                        # 상수·값의 정본이 도메인이라는 규약과 같은 이유). NOT NULL
                        # 칼럼이라 빠지면 IntegrityError 로 곧장 터진다.
                        kind=schedule.kind,
                        rule=self._rule_json(schedule),
                        memo=schedule.memo,
                    )
                    .returning(*rows.c)
                )
                .mappings()
                .one()
            )
        return self._schedule(inserted)

    def update(
        self,
        *,
        store_id: UUID,
        zone_id: UUID,
        iso_weekday: int,
        at: time,
        mutate: Callable[[ZoneSchedule], ZoneSchedule],
    ) -> ZoneSchedule | None:
        rows = ZoneScheduleRow.__table__
        with write_tx(self.session_factory) as session:
            if not self._lock_zone(session, store_id=store_id, zone_id=zone_id):
                return None

            # (1) 대상 행을 잠근다. 경계는 위에서 이미 걸렸으므로 좌표만 본다.
            locked = (
                session.execute(
                    select(rows)
                    .where(
                        rows.c.zone_id == zone_id,
                        rows.c.iso_weekday == iso_weekday,
                        rows.c.at == at,
                    )
                    .with_for_update()
                )
                .mappings()
                .one_or_none()
            )
            if locked is None:
                return None

            # (2) 저장값 그대로 복원한다 — 표시 판정 금지.
            entity = self._schedule(locked)
            # (3) 무엇이 옳은지는 새 인스턴스 구성이 판정한다. 범위 밖 값이나 kind/setpoint_c/
            #     rule 짝이 어긋난 값은 콜백 안에서 거절되고(`ZoneSchedule` 생성자), UPDATE
            #     는 발행되지 않는다 — `frozen=True` 라 제자리 대입이 없어(S3) 콜백이
            #     반환한 **새 인스턴스**로 갈아 끼운다.
            entity = mutate(entity)

            # (4) 좌표를 옮기는 콜백이 정상이므로, 옮긴 자리가 비었는지 먼저 본다.
            moved = (entity.iso_weekday, entity.at) != (iso_weekday, at)
            if moved and self._taken(session, zone_id=zone_id, iso_weekday=entity.iso_weekday, at=entity.at):
                raise ValueError(f"옮길 좌표에 전환점이 이미 있습니다: {entity.iso_weekday}요일 {entity.at}")

            # (5) 통짜 UPDATE — **좌표 컬럼까지 SET 한다.** WHERE 는 옛 좌표다. `memo`·`rule`
            #     도 SET 절에 선다: 콜백이 지운 값(`None`)이 빠지면 옛 문장이 그대로 남는다.
            updated = (
                session.execute(
                    sa_update(rows)
                    .where(
                        rows.c.zone_id == zone_id,
                        rows.c.iso_weekday == iso_weekday,
                        rows.c.at == at,
                    )
                    .values(
                        iso_weekday=entity.iso_weekday,
                        at=entity.at,
                        setpoint_c=entity.setpoint_c,
                        # 콜백이 돌려준 새 인스턴스의 값을 그대로 싣는다 — 계산으로 되짚지
                        # 않는다(`kind` 가 S3 부터 독립 필드라서다).
                        kind=entity.kind,
                        rule=self._rule_json(entity),
                        memo=entity.memo,
                    )
                    .returning(*rows.c)
                )
                .mappings()
                .one()
            )
        return self._schedule(updated)

    def delete(self, *, store_id: UUID, zone_id: UUID, iso_weekday: int, at: time) -> ZoneSchedule | None:
        rows = ZoneScheduleRow.__table__
        with write_tx(self.session_factory) as session:
            if not self._lock_zone(session, store_id=store_id, zone_id=zone_id):
                return None
            # 지운 행을 같은 문장이 되읽는다 — 이력의 `before_c` 가 그 값이라야 정직하다.
            # 미리 SELECT 하면 그 읽기가 존 락 **앞**일 수 있어(지우기가 요청의 첫 편집인
            # 경우) 읽은 값과 지운 값이 갈린다. `RETURNING` 은 지운 행 그 자체다.
            removed = (
                session.execute(
                    delete(rows)
                    .where(
                        rows.c.zone_id == zone_id,
                        rows.c.iso_weekday == iso_weekday,
                        rows.c.at == at,
                    )
                    .returning(*rows.c)
                )
                .mappings()
                .one_or_none()
            )
        return None if removed is None else self._schedule(removed)
