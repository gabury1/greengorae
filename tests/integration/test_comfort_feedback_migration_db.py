"""`comfort_feedback.feedback_type` 어휘 제약 실 DB 통합 테스트.

`20260915_0001` 이 셋짜리 어휘(`TOO_HOT`·`TOO_COLD`·`PAUSE_AUTOMATION`)를 방향 둘
(`STEP_DOWN`·`STEP_UP`)로 좁혔다. 그 좁힘을 재는 자리가 여기다 — 형제 마이그레이션 셋
(`zone_schedules`·`zone_schedule_changes`·`zone_operation_modes`)에는 이런 표가 있는데
이 표에만 없었다(2026-09-16 검수에서 드러났다).

**왜 단위 테스트로 못 가르나.** 저장된 값을 읽는 경로가 값에서 엔티티를 세우므로
(`FeedbackType(row["feedback_type"])`), 옛 값이 한 행이라도 남으면 읽는 순간 터진다. ORM 의
`__table_args__` 선언만 보는 눈은 *"선언은 좁혔는데 DB 제약은 안 섰다"* 를 원리적으로 못
가른다. 마이그레이션과 ORM 이 각자 어휘 리터럴을 들고 있는 구조라 둘이 갈리는 것이 바로 이
표의 실패 모드다.

⚠️ **여기서 안 재는 것 하나** — 행 이관 자체(`PAUSE_AUTOMATION` DELETE ·
`TOO_HOT`→`STEP_DOWN` UPDATE)는 이 표가 안 잰다. 이미 적용된 DB 를 되돌려야 재현되는데,
그 값을 다시 넣는 길을 아래 CHECK 이 막고 있다. 그 삭제는 되돌아오지 않으므로, 적용 전
덤프가 유일한 확인 수단이라고 마이그레이션 docstring 이 적어 뒀다.

로컬 Postgres 가 떠 있을 때만 실행하고, 없으면 skip 한다. 가드 계약(스킵·실패 조건)은
`tests/integration/conftest.py` 한 곳에 있다.
"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.integration.conftest import DB_URL, make_integration_engine


# 이 파일 전용 id 블록. `_cleanup` 을 이 값들로 좁혀 형제 파일의 행을 안 건드린다
# (`tests/integration/conftest.py` 의 DB_URL 주석 — 병렬의 실제 경계는 DB 다).
STORE_ID = UUID("019701ce-0000-7000-8000-0000000f0c01")
MEMBER_ID = UUID("019701ce-0000-7000-8000-0000000f0c02")

CONSTRAINT = "ck_comfort_feedback_feedback_type"


@pytest.fixture()
def engine():
    engine = make_integration_engine(
        DB_URL,
        # 표 자체는 `20260606_0001` 이 세웠고, 어휘를 좁힌 것은 `20260915_0001` 이다. 표만
        # 있고 좁힘이 안 붙은 DB 에서는 이 파일이 skip 이 아니라 **빨갛게** 떨어진다 —
        # 마지막 테스트가 제약 정의문을 직접 찾으므로 못 찾으면 그 자리에서 터진다.
        required_tables={"comfort_feedback": "20260606_0001_mvp_schema"},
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
        conn.execute(text("delete from comfort_feedback where store_id = :id"), {"id": str(STORE_ID)})
        conn.execute(text("delete from stores where id = :id"), {"id": str(STORE_ID)})
        conn.execute(text("delete from members where id = :id"), {"id": str(MEMBER_ID)})


def _seed(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into stores (id, name, address, region, store_type, status)
                values (:id, '피드백 어휘 매장', '주소', '지역', 'CAFE', 'ACTIVE')
                """
            ),
            {"id": str(STORE_ID)},
        )
        conn.execute(
            text(
                """
                insert into members (id, name, oauth_provider, oauth_subject, status)
                values (:id, '사장님', 'kakao', :subject, 'active')
                """
            ),
            {"id": str(MEMBER_ID), "subject": str(MEMBER_ID)},
        )


def _insert(conn, feedback_type: str) -> None:
    conn.execute(
        text(
            """
            insert into comfort_feedback (id, store_id, member_id, feedback_type)
            values (:id, :store_id, :member_id, :feedback_type)
            """
        ),
        {
            "id": str(uuid4()),
            "store_id": str(STORE_ID),
            "member_id": str(MEMBER_ID),
            "feedback_type": feedback_type,
        },
    )


@pytest.mark.parametrize("feedback_type", ["STEP_DOWN", "STEP_UP"])
def test_the_two_direction_words_go_in(engine, feedback_type: str) -> None:
    """방향 어휘 둘은 들어간다 — 좁히다가 같이 막아 버리면 접수 자체가 죽는다."""
    with engine.begin() as conn:
        _insert(conn, feedback_type)

    with engine.connect() as conn:
        stored = conn.execute(
            text("select feedback_type from comfort_feedback where store_id = :id"),
            {"id": str(STORE_ID)},
        ).scalar_one()

    assert stored == feedback_type


@pytest.mark.parametrize("old_word", ["TOO_HOT", "TOO_COLD", "PAUSE_AUTOMATION"])
def test_the_old_vocabulary_is_turned_away(engine, old_word: str) -> None:
    """옛 어휘 셋은 이제 DB 가 거부한다.

    **이것을 재야 좁힘이 증명된다.** 「모르는 값을 거부한다」는 옛 CHECK 도 하던 일이라,
    거기서는 셋짜리와 둘짜리가 구별되지 않는다. 옛 값이 통과하면 읽는 경로가
    `FeedbackType(...)` 에서 터지는데, 그 고장은 값을 넣어 봐야 드러난다.
    """
    with pytest.raises(IntegrityError) as caught:
        with engine.begin() as conn:
            _insert(conn, old_word)

    assert CONSTRAINT in str(caught.value)


def test_an_unknown_word_is_turned_away(engine) -> None:
    """어휘 밖의 값도 그대로 막힌다 — 좁히면서 제약을 통째로 떨어뜨리지 않았다."""
    with pytest.raises(IntegrityError) as caught:
        with engine.begin() as conn:
            _insert(conn, "TOO_LOUD")

    assert CONSTRAINT in str(caught.value)


def test_the_constraint_lists_exactly_the_two_words(engine) -> None:
    """제약의 정의문에 든 어휘가 정확히 둘이다.

    거부·통과만 재면 *"옛 값 셋에 새 값 둘을 더한 다섯짜리"* 같은 어긋난 모양을 못 가른다.
    정의문을 직접 읽으면 그 자리가 닫힌다.
    """
    with engine.connect() as conn:
        definition = conn.execute(
            text("select pg_get_constraintdef(oid) from pg_constraint where conname = :name"),
            {"name": CONSTRAINT},
        ).scalar_one()

    assert "STEP_DOWN" in definition
    assert "STEP_UP" in definition
    for old_word in ("TOO_HOT", "TOO_COLD", "PAUSE_AUTOMATION"):
        assert old_word not in definition
