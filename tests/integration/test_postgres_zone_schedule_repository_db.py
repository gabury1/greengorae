"""존 시간표(`zone_schedules`) 저장소 실 DB 통합 테스트.

단위 계약 테스트(`tests/unit/test_zone_schedule_repository_contract.py`)는 세션 대역이라
SQL 문자열과 시그니처만 본다 — 삭제가 실제로 이전 행을 걷어내는지, 경계 조인이 진짜로 남의
매장을 막는지, 다건 INSERT 가 PK 에 걸리는지는 그 그물 밖이다. 이 파일이 그 자리를 맡는다.
로컬 Postgres 가 떠 있을 때만 실행 — 없으면 skip.
가드 계약(스킵/실패 조건)은 `tests/integration/conftest.py` 한 곳에 있다.

이 저장소에서만 재야 하는 것이 셋이다.

- **전체 교체가 진짜 교체다.** 이전 행이 남으면 시간표에 유령 전환점이 서고, 발행이 붙는
  날(축 3) 그것이 사장님이 지운 시각에 에어컨을 켠다. 대역으로는 DELETE 문장이 나갔다는
  것까지만 보이고, 그 문장이 무엇을 지웠는지는 DB 만 안다.
- **경계가 조인으로만 걸린다.** `zone_schedules` 에 `store_id` 컬럼이 없어서(D3) 매장
  술어가 `zones` 를 지난다 — 조인이 빠져도 SQL 은 유효하고 결과만 틀린다.
- **다건 INSERT 가 PK 에 걸린다.** 목록 안에 같은 `(iso_weekday, at)` 이 둘이면
  `pk_zone_schedules` 가 문장 중간에 막고, 그때 앞선 DELETE 까지 함께 되감기는지는 실제
  트랜잭션이라야 보인다. 이 레포의 **첫 다건 쓰기**라 그 성질이 검증돼 있어야 한다.
- **존 락의 강도가 뜻대로 작동한다.** `FOR NO KEY UPDATE` 가 무엇을 막고 무엇을 안 막는지는
  Postgres 의 행 락 충돌표에 있는 사실이고 SQL 문자열로는 안 보인다. 단위 계약 테스트는
  *"그 강도가 렌더된다"* 까지만 재고, *"그 강도가 존 삭제는 막고 자식 FK INSERT 는 안
  막는다"* 는 실 DB 만 안다. 아래 `TestTheZoneLockStrength` 가 그 셋을 잰다.

NOTE **`required_tables` 를 반드시 넘긴다.** 마이그레이션이 안 붙은 DB 에서 이 파일이
**조용히 skip** 되면 새 저장소가 검증 0 인 채로 초록이 된다.
"""

from __future__ import annotations

import threading
from contextlib import contextmanager
from datetime import time
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import sessionmaker

from app.core.adapters.outbound.persistence.repositories.postgres_zone_schedule_repository import (
    PostgresZoneScheduleRepository,
)
from app.core.domain.models.zone.schedule import ZoneSchedule

from tests.integration.conftest import DB_URL, make_integration_engine


# 이 파일 전용 id 블록. `_cleanup` 을 이 값들로 좁혀 형제 파일의 행을 안 건드린다
# (`tests/integration/conftest.py` 의 DB_URL 주석 — 병렬의 실제 경계는 DB 다).
STORE_ID = UUID("019701ce-0000-7000-8000-0000000f1a01")
OTHER_STORE_ID = UUID("019701ce-0000-7000-8000-0000000f1a02")
ZONE_ID = UUID("019701ce-0000-7000-8000-0000000f1b01")
OTHER_ZONE_ID = UUID("019701ce-0000-7000-8000-0000000f1b02")
# 남의 매장 존. 경계가 조인으로 걸리는지를 재는 유일한 재료다.
FOREIGN_ZONE_ID = UUID("019701ce-0000-7000-8000-0000000f1b03")
# 자식 FK INSERT 재료. `comfort_feedback` 이 존을 가리키는 다섯 표 중 하나이고, 피드백
# 경로(`create_feedback_usecase`)가 그 INSERT 와 `replace_all` 을 한 트랜잭션에 담는다.
MEMBER_ID = UUID("019701ce-0000-7000-8000-0000000f1c01")


@pytest.fixture()
def engine():
    engine = make_integration_engine(
        DB_URL,
        required_tables={"zone_schedules": "20260821_0001_add_zone_schedules"},
    )
    _cleanup(engine)
    _seed(engine)
    yield engine
    _cleanup(engine)
    engine.dispose()


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        # 자식 → 부모 순서다(FK 방향이 그렇다). 앞선 실패가 남긴 잔재 위에서도 픽스처가
        # 서야 하므로 존재 여부를 안 묻고 지운다. `zone_schedules` 는 CASCADE 라 존을
        # 지우면 함께 사라지지만, 그 사실에 기대지 않고 명시로 지운다 — CASCADE 가 이
        # 파일의 검사 대상이 아니라 전제이기 때문이다.
        conn.execute(
            text("delete from zone_schedules where zone_id = any(:ids)"),
            {"ids": [str(ZONE_ID), str(OTHER_ZONE_ID), str(FOREIGN_ZONE_ID)]},
        )
        # 피드백은 존이 아니라 **매장**으로 지운다 — 이 표의 `zone_id` 는 nullable 이라
        # 존 축으로만 지우면 존이 풀린 행이 남아 아래 매장 DELETE 가 FK 로 막힌다.
        conn.execute(
            text("delete from comfort_feedback where store_id = any(:ids)"),
            {"ids": [str(STORE_ID), str(OTHER_STORE_ID)]},
        )
        conn.execute(
            text("delete from zones where store_id = any(:ids)"),
            {"ids": [str(STORE_ID), str(OTHER_STORE_ID)]},
        )
        conn.execute(
            text("delete from stores where id = any(:ids)"),
            {"ids": [str(STORE_ID), str(OTHER_STORE_ID)]},
        )
        conn.execute(text("delete from members where id = :id"), {"id": str(MEMBER_ID)})


def _seed(engine) -> None:
    with engine.begin() as conn:
        for store_id, name in ((STORE_ID, "시간표 매장"), (OTHER_STORE_ID, "시간표 남의 매장")):
            conn.execute(
                text(
                    """
                    insert into stores (id, name, address, region, store_type, status)
                    values (:id, :name, '주소', '지역', 'CAFE', 'ACTIVE')
                    """
                ),
                {"id": str(store_id), "name": name},
            )
        for zone_id, store_id, name in (
            (ZONE_ID, STORE_ID, "홀"),
            (OTHER_ZONE_ID, STORE_ID, "주방"),
            (FOREIGN_ZONE_ID, OTHER_STORE_ID, "남의 홀"),
        ):
            conn.execute(
                text("insert into zones (id, store_id, name) values (:id, :store_id, :name)"),
                {"id": str(zone_id), "store_id": str(store_id), "name": name},
            )
        # 자식 FK INSERT 를 낼 손님 한 명. `oauth_provider` 는 CHECK 어휘 안에서 고른다.
        conn.execute(
            text(
                "insert into members (id, name, oauth_provider, oauth_subject)"
                " values (:id, :name, 'kakao', :subject)"
            ),
            {"id": str(MEMBER_ID), "name": "시간표 손님", "subject": str(MEMBER_ID)},
        )


def _repo(engine) -> PostgresZoneScheduleRepository:
    return PostgresZoneScheduleRepository(sessionmaker(engine))


def _schedule(iso_weekday: int, at: time, setpoint_c: int | None, *, zone_id: UUID = ZONE_ID):
    return ZoneSchedule(zone_id=zone_id, iso_weekday=iso_weekday, at=at, setpoint_c=setpoint_c)


def _rows(engine, zone_id: UUID) -> list[tuple]:
    with engine.connect() as conn:
        return [
            (row.iso_weekday, row.at, row.setpoint_c)
            for row in conn.execute(
                text(
                    """
                    select iso_weekday, at, setpoint_c from zone_schedules
                    where zone_id = :zone_id order by iso_weekday, at
                    """
                ),
                {"zone_id": str(zone_id)},
            )
        ]


# ---------------------------------------------------------------------------- #
# 왕복                                                                           #
# ---------------------------------------------------------------------------- #


def test_replace_all_then_find_all_round_trips_every_field(engine):
    """넣은 좌표·값이 그대로 돌아온다 — `06:50` 도 반올림 없이 앉는다.

    30분 격자였다면 표현할 수 없던 시각이라(사장님의 *"오픈 10분 전"* 이 30분으로 밀렸던
    자리다) 여기서 명시로 잰다.
    """
    repo = _repo(engine)
    saved = repo.replace_all(
        store_id=STORE_ID,
        zone_id=ZONE_ID,
        schedules=[
            _schedule(1, time(6, 50), 23),
            _schedule(1, time(14, 30), None),
            _schedule(6, time(10, 0), 23),
        ],
    )

    assert [(s.iso_weekday, s.at, s.setpoint_c) for s in saved] == [
        (1, time(6, 50), 23),
        (1, time(14, 30), None),
        (6, time(10, 0), 23),
    ]
    assert repo.find_all(store_id=STORE_ID, zone_id=ZONE_ID) == saved


def test_the_returned_entities_come_from_the_stored_rows(engine):
    """좌표의 존 축은 **인자**가 정한다 — 엔티티가 든 `zone_id` 가 아니다.

    엔티티 값을 쓰면 경계 술어를 통과한 호출이 잠근 존 밖에 행을 앉힌다.
    """
    repo = _repo(engine)
    saved = repo.replace_all(
        store_id=STORE_ID,
        zone_id=ZONE_ID,
        schedules=[_schedule(1, time(7, 0), 23, zone_id=OTHER_ZONE_ID)],
    )

    assert [s.zone_id for s in saved] == [ZONE_ID]
    assert _rows(engine, ZONE_ID) == [(1, time(7, 0), 23)]
    assert _rows(engine, OTHER_ZONE_ID) == []


def test_find_all_orders_by_the_coordinate_not_by_insertion(engine):
    """정렬을 저장소가 진다 — 넣은 차례가 뒤죽박죽이어도 좌표 순으로 돌아온다."""
    repo = _repo(engine)
    repo.replace_all(
        store_id=STORE_ID,
        zone_id=ZONE_ID,
        schedules=[
            _schedule(7, time(9, 0), 23),
            _schedule(1, time(20, 0), None),
            _schedule(1, time(7, 0), 23),
        ],
    )

    listed = repo.find_all(store_id=STORE_ID, zone_id=ZONE_ID)
    assert [(s.iso_weekday, s.at) for s in listed] == [
        (1, time(7, 0)),
        (1, time(20, 0)),
        (7, time(9, 0)),
    ]


# ---------------------------------------------------------------------------- #
# 전체 교체 — 이전 행이 실제로 사라지는가                                          #
# ---------------------------------------------------------------------------- #


def test_replace_all_removes_the_previous_rows(engine):
    """두 번째 저장이 첫 번째를 **지운다**. 남으면 유령 전환점이 시간표에 선다."""
    repo = _repo(engine)
    repo.replace_all(
        store_id=STORE_ID,
        zone_id=ZONE_ID,
        schedules=[
            _schedule(1, time(7, 0), 23),
            _schedule(1, time(14, 30), None),
            _schedule(1, time(16, 0), 23),
        ],
    )

    repo.replace_all(store_id=STORE_ID, zone_id=ZONE_ID, schedules=[_schedule(1, time(9, 0), 24)])

    assert _rows(engine, ZONE_ID) == [(1, time(9, 0), 24)]


def test_replacing_with_an_empty_list_clears_the_zone(engine):
    """빈 목록은 "전부 지운다" 다 — INSERT 가 없어도 DELETE 는 나간다."""
    repo = _repo(engine)
    repo.replace_all(store_id=STORE_ID, zone_id=ZONE_ID, schedules=[_schedule(1, time(7, 0), 23)])

    assert repo.replace_all(store_id=STORE_ID, zone_id=ZONE_ID, schedules=[]) == []
    assert _rows(engine, ZONE_ID) == []


def test_replace_all_touches_only_the_target_zone(engine):
    """같은 매장의 형제 존은 안 건드린다 — 삭제 술어가 존 축 하나다."""
    repo = _repo(engine)
    repo.replace_all(store_id=STORE_ID, zone_id=OTHER_ZONE_ID, schedules=[_schedule(2, time(8, 0), 22)])

    repo.replace_all(store_id=STORE_ID, zone_id=ZONE_ID, schedules=[_schedule(1, time(7, 0), 23)])

    assert _rows(engine, OTHER_ZONE_ID) == [(2, time(8, 0), 22)]


# ---------------------------------------------------------------------------- #
# 매장 경계 — `zones` 조인으로만 걸린다                                            #
# ---------------------------------------------------------------------------- #


def test_find_all_does_not_cross_the_store_boundary(engine):
    """남의 매장 존의 시간표는 0행이다 — 그 존에 행이 실재해도 그렇다."""
    repo = _repo(engine)
    repo.replace_all(
        store_id=OTHER_STORE_ID, zone_id=FOREIGN_ZONE_ID, schedules=[_schedule(1, time(7, 0), 23)]
    )

    assert repo.find_all(store_id=STORE_ID, zone_id=FOREIGN_ZONE_ID) == []
    # 대조군 — 제 매장으로 물으면 보인다. 없어야 할 것이 없는 게 아니라 경계가 막은 것이다.
    assert len(repo.find_all(store_id=OTHER_STORE_ID, zone_id=FOREIGN_ZONE_ID)) == 1


def test_replace_all_on_a_foreign_zone_writes_nothing_and_deletes_nothing(engine):
    """남의 매장 존이면 **아무것도 지우지 않고** 빈 목록이다 — 락 SELECT 가 0행이라서다.

    락이 DELETE 뒤에 있었다면 여기서 남의 시간표가 먼저 사라진 뒤에 거절이 나갔을 것이다.
    """
    repo = _repo(engine)
    repo.replace_all(
        store_id=OTHER_STORE_ID, zone_id=FOREIGN_ZONE_ID, schedules=[_schedule(1, time(7, 0), 23)]
    )

    assert (
        repo.replace_all(
            store_id=STORE_ID, zone_id=FOREIGN_ZONE_ID, schedules=[_schedule(3, time(12, 0), 25)]
        )
        == []
    )
    assert _rows(engine, FOREIGN_ZONE_ID) == [(1, time(7, 0), 23)]


def test_replace_all_on_a_missing_zone_writes_nothing(engine):
    """없는 존도 같은 결과다 — 부재와 타 매장을 가르지 않는 것이 이 층의 계약이다."""
    repo = _repo(engine)
    absent = UUID("019701ce-0000-7000-8000-0000000f1bff")

    assert repo.replace_all(store_id=STORE_ID, zone_id=absent, schedules=[_schedule(1, time(7, 0), 23)]) == []
    assert _rows(engine, absent) == []


# ---------------------------------------------------------------------------- #
# PK 가 막는 자리 — DB 를 만나야 드러난다                                          #
# ---------------------------------------------------------------------------- #


def test_a_duplicate_coordinate_in_the_list_is_rejected_by_the_primary_key(engine):
    """같은 `(요일, 시각)` 이 목록에 둘이면 `pk_zone_schedules` 가 막는다.

    번역하지 않는다 — 흔한 경우를 그 앞에서 잡는 것은 도메인 선판정
    (`zone_schedule_service.validate_no_conflict`)이고, 여기까지 온 것은 무번역으로 나간다
    (포트 docstring).
    """
    repo = _repo(engine)

    with pytest.raises(IntegrityError):
        repo.replace_all(
            store_id=STORE_ID,
            zone_id=ZONE_ID,
            schedules=[_schedule(1, time(7, 0), 23), _schedule(1, time(7, 0), 25)],
        )


def test_a_failed_insert_rolls_back_the_delete_that_preceded_it(engine):
    """삽입이 터지면 **앞선 삭제까지 되감긴다** — 둘이 한 트랜잭션이라는 증거다.

    갈려 있으면 사장님의 시간표가 저장 실패 한 번에 통째로 사라진다.
    """
    repo = _repo(engine)
    repo.replace_all(store_id=STORE_ID, zone_id=ZONE_ID, schedules=[_schedule(1, time(7, 0), 23)])

    with pytest.raises(IntegrityError):
        repo.replace_all(
            store_id=STORE_ID,
            zone_id=ZONE_ID,
            schedules=[_schedule(2, time(8, 0), 22), _schedule(2, time(8, 0), 24)],
        )

    assert _rows(engine, ZONE_ID) == [(1, time(7, 0), 23)]


# --------------------------------------------------------------------------- #
# 존 락 강도                                                                    #
# --------------------------------------------------------------------------- #

# 락을 쥔 쪽이 커밋을 미루는 시간의 상한. 실제로는 아래 `release` 가 훨씬 먼저 풀어서
# 여기까지 안 간다 — 프로브가 터져 `release` 를 못 놓는 경우의 안전핀이다.
_HOLD_TIMEOUT_SECONDS = 10.0
# 프로브가 "막혔다" 를 말하는 방식. 대기 시간을 재는 대신 **막히면 즉시 에러**로 만든다 —
# 시간을 재면 파이의 부하에 따라 임계값이 흔들리고, 그 흔들림이 곧 깜빡이는 테스트다.
_PROBE_LOCK_TIMEOUT = "400ms"


@contextmanager
def _replace_all_holding_the_zone_lock():
    """`replace_all` 을 **존 락을 쥔 지점에서 멈춰 세운 채** 본문을 돌린다.

    지연을 거는 자리는 락 SELECT 직후다. 매칭을 `"FROM zones"` 로 하는 것이 중요하다 —
    `FOR NO KEY UPDATE` 로 매칭하면 강도를 `FOR UPDATE` 로 되돌린 뮤턴트가 지연을 안 받아
    그냥 지나가고, 아래 세 검사가 전부 초록으로 통과한다(형제 파일
    `test_work_order_repository_db.py` 의 `test_w12_...` 가 적어 둔 뮤테이션 규율).
    `replace_all` 이 `zones` 를 읽는 문장은 그 락 SELECT 하나뿐이다.
    """
    lag_engine = create_engine(DB_URL)
    locked = threading.Event()
    release = threading.Event()

    @event.listens_for(lag_engine, "after_cursor_execute")
    def _hold_after_the_zone_lock(conn, cursor, statement, params, context, executemany):
        if "FROM zones" in statement:
            locked.set()
            release.wait(timeout=_HOLD_TIMEOUT_SECONDS)

    failure: list[BaseException] = []

    def _run():
        try:
            PostgresZoneScheduleRepository(sessionmaker(lag_engine)).replace_all(
                store_id=STORE_ID, zone_id=ZONE_ID, schedules=[_schedule(1, time(7, 0), 23)]
            )
        except BaseException as exc:  # noqa: BLE001 - 스레드 안에서 삼키면 원인이 사라진다
            failure.append(exc)
        finally:
            locked.set()  # 락 SELECT 전에 터졌어도 본문이 영원히 기다리지 않게

    holder = threading.Thread(target=_run)
    holder.start()
    assert locked.wait(timeout=_HOLD_TIMEOUT_SECONDS), "존 락을 잡는 SELECT 가 안 나갔다"
    try:
        yield
    finally:
        release.set()
        holder.join(timeout=_HOLD_TIMEOUT_SECONDS)
        lag_engine.dispose()
    assert not failure, f"락을 쥔 쪽이 터졌다 — {failure[0]!r}"


@contextmanager
def _probe_engine():
    """막히면 기다리지 않고 바로 에러를 내는 엔진 — "줄 섰나" 를 결정적으로 가른다."""
    probe = create_engine(DB_URL, connect_args={"options": f"-c lock_timeout={_PROBE_LOCK_TIMEOUT}"})
    try:
        yield probe
    finally:
        probe.dispose()


class TestTheZoneLockStrength:
    """`FOR NO KEY UPDATE` 가 무엇을 막고 무엇을 안 막는지 — 실 Postgres 로만 보이는 자리.

    단위 계약 테스트는 *"그 강도가 렌더된다"* 까지만 잰다. 강도를 바꾸는 변경이 안전한지는
    행 락 충돌표가 정하고, 그 표를 여기서 실물로 확인한다. 셋 중 하나라도 뒤집히면 강도
    선택의 근거(두 저장소 모듈 docstring 의 "락 강도" 절)가 거짓이 된다.
    """

    def test_it_does_not_block_a_child_foreign_key_insert(self, engine):
        """같은 존 자식 INSERT 가 **안 막힌다** — 강도를 낮춘 이유 그 자체다.

        `FOR UPDATE` 였을 때 이 INSERT 는 교체가 커밋될 때까지 줄을 섰고, 그 대기가
        피드백 경로(`create_feedback_usecase`: `comfort_feedback` INSERT → 같은
        `UnitOfWork` 안의 `replace_all`)에서 KEY SHARE 승격끼리 맞물려 `DeadlockDetected`
        → 무번역 500 이 됐다.
        """
        with _replace_all_holding_the_zone_lock():
            with _probe_engine() as probe, probe.begin() as conn:
                conn.execute(
                    text(
                        "insert into comfort_feedback (id, store_id, member_id, feedback_type, zone_id)"
                        " values (:id, :store_id, :member_id, 'TOO_HOT', :zone_id)"
                    ),
                    {
                        "id": str(uuid4()),
                        "store_id": str(STORE_ID),
                        "member_id": str(MEMBER_ID),
                        "zone_id": str(ZONE_ID),
                    },
                )

    def test_it_still_serializes_a_concurrent_whole_list_replacement(self, engine):
        """통짜 교체 둘은 **여전히 줄 선다** — `FOR NO KEY UPDATE` 끼리는 충돌한다.

        안 서면 뒤엣것의 DELETE 가 문장 스냅샷 탓에 앞엣것의 새 행을 못 보고, 이어지는
        INSERT 가 PK 충돌로 무번역 500 이 된다.
        """
        with _replace_all_holding_the_zone_lock():
            with _probe_engine() as probe:
                with pytest.raises(OperationalError) as exc:
                    PostgresZoneScheduleRepository(sessionmaker(probe)).replace_all(
                        store_id=STORE_ID, zone_id=ZONE_ID, schedules=[_schedule(2, time(9, 0), 24)]
                    )
        assert "lock timeout" in str(exc.value).lower(), (
            f"줄을 선 것이 아니라 다른 이유로 터졌다 — {exc.value}"
        )

    def test_it_still_blocks_a_concurrent_zone_delete(self, engine):
        """존 삭제는 **여전히 막힌다** — `DELETE` 가 그 행에 잡는 강도가 `FOR UPDATE` 라서다.

        안 막히면 잠긴 존이 교체 도중에 사라지고, 뒤따르는 INSERT 가 FK 위반으로 무번역
        500 이 된다.
        """
        with _replace_all_holding_the_zone_lock():
            with _probe_engine() as probe:
                with pytest.raises(OperationalError) as exc:
                    with probe.begin() as conn:
                        conn.execute(text("delete from zones where id = :id"), {"id": str(ZONE_ID)})
        assert "lock timeout" in str(exc.value).lower(), f"막힌 것이 아니라 다른 이유로 터졌다 — {exc.value}"
        assert _rows(engine, ZONE_ID) == [(1, time(7, 0), 23)], (
            "존이 지워졌거나 교체가 되감겼다 — 락을 쥔 쪽이 이겨야 한다"
        )
