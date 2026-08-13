"""`CursorCodec.decode_key` — 토큰을 **정렬 키 튜플**로 되돌리는 자리.

전에는 호출부 셋이 각자 같은 여덟 줄을 들고 있었다:

    key = CODEC.decode(cursor)
    try:    dt = datetime.fromisoformat(key["created_at"])
    except ValueError:  raise AppException(CODEC.invalid)
    return (dt, key["id"])

`GetRecentEventsUsecase` 가 그것을 안 묶은 이유를 적어 뒀다 — *"어떤 필드가 시각인지 아는
쪽이 규격을 가진 이쪽뿐"*. 그 근거는 **코덱이 스스로 알 수 없다**는 것이지 **받으면 안
된다**는 것이 아니다. `fields`·`invalid` 처럼 `temporal` 도 쓰는 쪽이 값으로 정한다.
"""

from datetime import datetime, timezone

import pytest

from app.common.error import AppException, DashboardErrorCode
from app.common.pagination import CursorCodec

NOW = datetime(2026, 8, 5, 12, 0, tzinfo=timezone.utc)
CODEC = CursorCodec(
    fields=("created_at", "id"),
    temporal=("created_at",),
    invalid=DashboardErrorCode.INVALID_DASHBOARD_LOG_CURSOR,
)


def test_시각_필드는_datetime_으로_나온다():
    token = CODEC.encode(created_at=NOW.isoformat(), id="row-1")

    key = CODEC.decode_key(token)

    assert key == (NOW, "row-1")


def test_순서는_fields_순서다():
    # keyset 비교가 이 순서를 그대로 쓴다 — 한쪽만 바뀌면 페이지가 조용히 어긋난다.
    token = CODEC.encode(created_at=NOW.isoformat(), id="row-1")

    assert CODEC.decode_key(token)[0] == NOW


def test_시각으로_안_읽히면_도메인_에러다():
    깨진 = CODEC.encode(created_at="어제쯤", id="row-1")

    with pytest.raises(AppException) as caught:
        CODEC.decode_key(깨진)

    assert caught.value.error_code is DashboardErrorCode.INVALID_DASHBOARD_LOG_CURSOR


def test_temporal_이_없으면_전부_문자열이다():
    plain = CursorCodec(fields=("a", "b"), invalid=DashboardErrorCode.INVALID_DASHBOARD_LOG_CURSOR)
    token = plain.encode(a="1", b="2")

    assert plain.decode_key(token) == ("1", "2")


def test_temporal_이_fields_밖이면_만들_때_터진다():
    # 규격이 스스로 어긋난 것은 클라이언트 입력이 아니라 **우리 코드가 틀린 것**이다.
    with pytest.raises(ValueError):
        CursorCodec(
            fields=("a",),
            temporal=("b",),
            invalid=DashboardErrorCode.INVALID_DASHBOARD_LOG_CURSOR,
        )
