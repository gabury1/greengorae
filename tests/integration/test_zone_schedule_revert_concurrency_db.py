"""되돌리기의 **최신 묶음 판정이 경계 안인가** — 두 세션으로만 보이는 자리.

단위 테스트(`tests/unit/test_zone_schedule_change_usecases.py`)는 대역이 한 스레드라
*"판정과 저장 사이에 남이 끼어든다"* 를 세울 수 없고, 저장소 계약 테스트는 문장 문자열만
본다. 판정 재료를 읽는 세션과 쓰기를 앉히는 세션이 **같은 트랜잭션인가**는 실 Postgres 의
행 락 위에서만 드러난다.

## 이 파일이 세우는 세상

    G  월 07:00  23 → 26   (되돌리려는 묶음. 이미 앉아 있다)
    H  화 07:00  23 → 30   (운영자 저장. 되돌리기가 도는 **도중에** 커밋된다)

되돌리기 A 가 G 를 무는 사이 저장 B 가 H 를 커밋한다. A 가 판정 재료를 락 **밖에서**
읽으면 락은 쓰기만 줄 세우고, 깨어난 A 는 *"아직 G 가 마지막 묶음"* 이라는 낡은 판정 위에서
역연산을 건다 — H 의 30 위에 `REVERT` 가 앉아 사장님이 방금 누른 저장이 이력에서도 흐려지고,
그 위에 `REVERT` 묶음이 서서 H 를 다시 되돌릴 수도 없다(409).

판정 재료를 락 **안에서** 읽으면 같은 순서가 `ZONE_SCHEDULE_REVERT_STALE`(409)로 접힌다 —
잃는 것은 되돌리기 한 번이고, 그건 사장님이 다시 누르면 된다.

## 저장 단위가 전환점 하나가 된 뒤에도 재는 것은 같다

되돌리기가 통짜 교체 대신 **행 단위 역연산**(`ZoneScheduleWriteService` 의 세 슬롯)을 걸게
됐지만, 이 파일이 노리는 결함은 그대로다 — 낡은 판정 위에서 역연산을 걸면 잃는 것이 목록
전량이 아니라 그 좌표 하나로 줄었을 뿐, *"사장님이 방금 누른 것을 조용히 무른다"* 는 성질은
안 바뀐다. 그래서 여기서 재는 것은 여전히 **판정이 락 뒤인가** 하나다.

대조군(`test_a_revert_without_a_racing_save_actually_undoes_the_group`)이 함께 서는 이유는
그 때문이다. 경합 테스트만 두면 *"되돌리기가 늘 409 를 던진다"* 는 뮤턴트가 초록으로
통과한다 — 무경합에서 역연산이 실제로 앉는 것까지 봐야 409 가 판정의 결과라는 말이 선다.

## 순서를 시계로 만들지 않았다

두 스레드의 차례를 **시간**으로 재면 파이의 부하에 따라 흔들리고, 그 흔들림이 곧 깜빡이는
테스트다. 여기서 차례를 정하는 것은 둘이다.

- 저장 B 는 존 락을 쥔 채 `release` 를 기다린다 — **DB 가** A 를 막는다.
- 되돌리기 A 가 `zones` 를 상대하는 첫 문장을 내려는 순간 `release` 가 풀린다
  (`before_cursor_execute`). 그 문장은 락 SELECT 라, 그 뒤로 A 가 무엇을 읽든 B 의 커밋보다
  **뒤**인 것이 DB 로 보장된다.

매칭을 `"FROM zones"` 로 하는 것이 중요하다. `find_all` 이 경계 조인으로 `zones` 를 읽지만
그 문장은 `FROM zone_schedules JOIN zones` 라 이 부분문자열에 안 걸린다 — 걸리면 A 가 아직
아무 락도 안 잡은 지점에서 B 가 풀려 이 파일이 재려는 순서 자체가 사라진다.

NOTE **`required_tables` 를 반드시 넘긴다.** 마이그레이션이 안 붙은 DB 에서 이 파일이
**조용히 skip** 되면 창이 다시 열려도 초록이 된다.
"""

from __future__ import annotations

import threading
from datetime import datetime, time, timezone
from uuid import UUID

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker
from uuid6 import uuid7

from app.common.error import AppException, ZoneErrorCode
from app.core.adapters.outbound.persistence.repositories.postgres_zone_repository import (
    PostgresZoneRepository,
)
from app.core.adapters.outbound.persistence.repositories.postgres_zone_schedule_change_repository import (
    PostgresZoneScheduleChangeRepository,
)
from app.core.adapters.outbound.persistence.repositories.postgres_zone_schedule_repository import (
    PostgresZoneScheduleRepository,
)
from app.core.adapters.outbound.persistence.sqlalchemy_unit_of_work import SqlAlchemyUnitOfWork
from app.core.application.zone.schedule.revert_schedule_change_usecase import RevertScheduleChangeUsecase
from app.core.domain.models.auth.values.session import MobileSession
from app.core.domain.models.zone.enums.schedule_change_cause import ScheduleChangeCause
from app.core.domain.services.zone.zone_schedule_write_service import ZoneScheduleWriteService

from tests.integration.conftest import DB_URL, make_integration_engine

# 이 파일 전용 id 블록. `_cleanup` 을 이 값들로 좁혀 형제 파일의 행을 안 건드린다
# (`tests/integration/conftest.py` 의 DB_URL 주석 — 병렬의 실제 경계는 DB 다).
STORE_ID = UUID("019701ce-0000-7000-8000-0000000f2a01")
ZONE_ID = UUID("019701ce-0000-7000-8000-0000000f2b01")
MEMBER_ID = UUID("019701ce-0000-7000-8000-0000000f2c01")
# 되돌릴 묶음 G. 값을 고정해 두면 실패한 실행이 남긴 행도 `_cleanup` 이 지운다.
GROUP_G = UUID("019701ce-0000-7000-8000-0000000f2d01")

MON, TUE = 1, 2
OPEN = time(7, 0)
# 엔티티가 aware 를 요구해서 든 값이다. 저장은 이 값을 안 싣는다 —
# `created_at` 은 `server_default now()` 가 정한다(포트 docstring).
NOW = datetime(2026, 8, 22, 9, 0, tzinfo=timezone.utc)

SESSION = MobileSession(member_id=str(MEMBER_ID), store_id=str(STORE_ID), store_role="owner")

# 상대가 안 풀어 줄 때 스레드가 영원히 매달리지 않게 하는 **안전핀**이다. 차례를 정하는
# 값이 아니다 — 차례는 존 락과 `release` 가 정한다(모듈 docstring).
_JOIN_TIMEOUT_SECONDS = 20.0


@pytest.fixture()
def engine():
    engine = make_integration_engine(
        DB_URL,
        required_tables={
            "zone_schedules": "20260821_0001_add_zone_schedules",
            "zone_schedule_changes": "20260821_0003_add_zone_schedule_changes",
        },
    )
    _cleanup(engine)
    _seed(engine)
    yield engine
    _cleanup(engine)
    engine.dispose()


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        # 자식 → 부모 순서다(FK 방향이 그렇다). 앞선 실패가 남긴 잔재 위에서도 픽스처가
        # 서야 하므로 존재 여부를 안 묻고 지운다.
        conn.execute(text("delete from zone_schedule_changes where store_id = :id"), {"id": str(STORE_ID)})
        conn.execute(text("delete from zone_schedules where zone_id = :id"), {"id": str(ZONE_ID)})
        conn.execute(text("delete from zones where store_id = :id"), {"id": str(STORE_ID)})
        conn.execute(text("delete from stores where id = :id"), {"id": str(STORE_ID)})
        conn.execute(text("delete from members where id = :id"), {"id": str(MEMBER_ID)})


def _seed(engine) -> None:
    """G 가 이미 앉은 세상 — 월 07:00 은 26 이고 화 07:00 은 아직 23 이다."""
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into stores (id, name, address, region, store_type, status)
                values (:id, '되돌리기 매장', '주소', '지역', 'CAFE', 'ACTIVE')
                """
            ),
            {"id": str(STORE_ID)},
        )
        conn.execute(
            text(
                "insert into members (id, name, oauth_provider, oauth_subject)"
                " values (:id, '되돌리기 사장', 'kakao', :subject)"
            ),
            {"id": str(MEMBER_ID), "subject": str(MEMBER_ID)},
        )
        conn.execute(
            text("insert into zones (id, store_id, name) values (:id, :store_id, '홀')"),
            {"id": str(ZONE_ID), "store_id": str(STORE_ID)},
        )
        for iso_weekday, setpoint_c in ((MON, 26), (TUE, 23)):
            conn.execute(
                text(
                    "insert into zone_schedules (zone_id, iso_weekday, at, setpoint_c)"
                    " values (:zone_id, :iso_weekday, :at, :setpoint_c)"
                ),
                {
                    "zone_id": str(ZONE_ID),
                    "iso_weekday": iso_weekday,
                    "at": OPEN,
                    "setpoint_c": setpoint_c,
                },
            )
        # G — 월 07:00 을 23 에서 26 으로 조정한 묶음. 이것이 되돌리기의 대상이다.
        # 좌표가 전·후 두 벌이고 **같으므로** `UPDATED` 다 — 자리는 그대로고 값만 바뀌었다.
        conn.execute(
            text(
                """
                insert into zone_schedule_changes
                    (id, group_id, store_id, zone_id,
                     before_iso_weekday, before_at, after_iso_weekday, after_at, kind,
                     before_c, after_c, cause, actor_member_id)
                values (:id, :group_id, :store_id, :zone_id,
                        :iso_weekday, :at, :iso_weekday, :at, 'UPDATED',
                        23, 26, 'OPERATOR', :actor)
                """
            ),
            {
                "id": str(uuid7()),
                "group_id": str(GROUP_G),
                "store_id": str(STORE_ID),
                "zone_id": str(ZONE_ID),
                "iso_weekday": MON,
                "at": OPEN,
                "actor": str(MEMBER_ID),
            },
        )


def _usecase(factory) -> RevertScheduleChangeUsecase:
    """실 배선 그대로 세운다 — 컨테이너와 같은 협력자 다섯이다(`container.py`)."""
    unit_of_work = SqlAlchemyUnitOfWork(factory)
    schedules = PostgresZoneScheduleRepository(factory)
    changes = PostgresZoneScheduleChangeRepository(factory)
    return RevertScheduleChangeUsecase(
        PostgresZoneRepository(factory),
        schedules,
        changes,
        ZoneScheduleWriteService(schedules, changes, unit_of_work),
        unit_of_work,
    )


def _stored_setpoints(engine) -> dict[int, int | None]:
    with engine.connect() as conn:
        return {
            row.iso_weekday: row.setpoint_c
            for row in conn.execute(
                text("select iso_weekday, setpoint_c from zone_schedules where zone_id = :id"),
                {"id": str(ZONE_ID)},
            )
        }


def _causes(engine) -> list[str]:
    with engine.connect() as conn:
        return [
            row.cause
            for row in conn.execute(
                text("select cause from zone_schedule_changes where zone_id = :id order by created_at, id"),
                {"id": str(ZONE_ID)},
            )
        ]


def _operator_save_h(release: threading.Event, held: threading.Event, failure: list) -> None:
    """저장 B — H 를 앉히고 **커밋을 미룬 채 존 락을 쥔다**.

    실 창구(`SaveZoneScheduleUsecase`)가 경계 안에서 하는 한 걸음을 그대로 낸다 — 전환점
    하나를 고치고 그 사실을 이력 한 행으로 남기는 `ZoneScheduleWriteService.update` 다.
    창구를 통째로 부르지 않는 것은 여기서 재려는 것이 그 창구의 판정이 아니라 **락을 쥔
    자**의 존재이기 때문이다.

    바깥 경계를 이 함수가 여는 것이 요점이다. 쓰기 서비스는 이미 열린 경계에 합류하므로
    (`UnitOfWork.__enter__`), 커밋 시점이 이 `with` 의 종료로 미뤄지고 그 사이 존 락이
    풀리지 않는다.
    """
    save_engine = create_engine(DB_URL)
    try:
        factory = sessionmaker(save_engine)
        unit_of_work = SqlAlchemyUnitOfWork(factory)
        write_service = ZoneScheduleWriteService(
            PostgresZoneScheduleRepository(factory),
            PostgresZoneScheduleChangeRepository(factory),
            unit_of_work,
        )
        with unit_of_work:
            write_service.update(
                store_id=STORE_ID,
                zone_id=ZONE_ID,
                iso_weekday=TUE,
                at=OPEN,
                mutate=lambda schedule: setattr(schedule, "setpoint_c", 30),
                group_id=uuid7(),
                cause=ScheduleChangeCause.OPERATOR,
                actor_member_id=MEMBER_ID,
                now=NOW,
            )
            held.set()
            release.wait(timeout=_JOIN_TIMEOUT_SECONDS)
    except BaseException as exc:  # noqa: BLE001 - 스레드 안에서 삼키면 원인이 사라진다
        failure.append(exc)
    finally:
        held.set()  # 락을 잡기 전에 터졌어도 본문이 영원히 기다리지 않게
        save_engine.dispose()


def test_a_revert_racing_an_operator_save_folds_into_409_instead_of_eating_it(engine):
    """저장 B 가 락을 쥔 채 커밋하는 동안 되돌리기 A 가 오면 **409 로 접힌다.**

    창이 열려 있던 시절 이 순서의 결과는 이랬다 — A 가 락 밖에서 *"아직 G 가 마지막
    묶음"* 을 재고, 줄 뒤에서 깨어나 그 낡은 판정 위에 역연산을 걸었다. 사장님이 방금 누른
    저장 위에 `REVERT` 가 앉고, 그 묶음이 마지막이 되어 H 를 다시 되돌릴 길까지 막혔다
    (`ZONE_SCHEDULE_REVERT_STALE`). 잃는 것이 사장님이 방금 누른 저장이라 화면에는 아무
    사고도 안 보인다.
    """
    release = threading.Event()
    held = threading.Event()
    failure: list[BaseException] = []
    holder = threading.Thread(target=_operator_save_h, args=(release, held, failure))
    holder.start()
    assert held.wait(timeout=_JOIN_TIMEOUT_SECONDS), "저장 B 가 존 락을 잡는 데까지 못 갔다"
    assert not failure, f"저장 B 가 터졌다 — {failure[0]!r}"

    revert_engine = create_engine(DB_URL)
    zone_locks: list[str] = []

    @event.listens_for(revert_engine, "before_cursor_execute")
    def _release_the_holder(conn, cursor, statement, params, context, executemany):
        # `zones` 를 상대하는 첫 문장 = 존 락 SELECT. 그 문장을 내려는 순간 B 를 풀면,
        # A 가 그 뒤로 읽는 것은 전부 B 의 커밋보다 뒤다(DB 가 보장한다).
        if "FROM zones" in statement:
            zone_locks.append(statement)
            release.set()

    try:
        usecase = _usecase(sessionmaker(revert_engine))
        with pytest.raises(AppException) as exc:
            usecase.execute(session=SESSION, group_id=GROUP_G)
    finally:
        release.set()
        holder.join(timeout=_JOIN_TIMEOUT_SECONDS)
        revert_engine.dispose()

    assert not failure, f"저장 B 가 터졌다 — {failure[0]!r}"
    assert exc.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_REVERT_STALE
    assert zone_locks, "되돌리기가 `zones` 를 상대하는 문장을 하나도 안 냈다 — 존 락이 없다"
    # 사장님이 누른 저장이 살아 있다. 되돌리기는 아무것도 안 앉혔다.
    assert _stored_setpoints(engine) == {MON: 26, TUE: 30}
    assert _causes(engine) == ["OPERATOR", "OPERATOR"], "되돌리기가 `REVERT` 를 남겼다"


def test_a_revert_without_a_racing_save_actually_undoes_the_group(engine):
    """대조군 — 경합이 없으면 역연산이 **실제로 앉는다**.

    위 테스트만 두면 *"되돌리기가 늘 409 를 던진다"* 는 뮤턴트가 초록으로 통과한다. 그래서
    같은 세상에서 아무도 끼어들지 않을 때 G 가 실제로 물리는지를 함께 못박는다 — 월 07:00
    이 `before_c` 인 23 으로 돌아가고, 무른 사실이 `REVERT` 이력 한 줄로 새로 쌓인다
    (**원행은 안 지운다** — 지우면 *"이건 이미 되돌렸다"* 를 가질 데가 없다).
    """
    revert_engine = create_engine(DB_URL)
    try:
        result = _usecase(sessionmaker(revert_engine)).execute(session=SESSION, group_id=GROUP_G)
    finally:
        revert_engine.dispose()

    assert result.reverted_group_id == GROUP_G
    assert result.group_id != GROUP_G, "무른 사실은 **새 묶음**으로 쌓인다"
    assert _stored_setpoints(engine) == {MON: 23, TUE: 23}
    assert _causes(engine) == ["OPERATOR", "REVERT"], "원행이 사라졌거나 `REVERT` 가 안 쌓였다"
