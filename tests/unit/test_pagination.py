"""`CursorCodec` — 커서 토큰 왕복과 **거절**.

이 대역폭의 대부분은 거절 쪽이다. 토큰은 **클라이언트가 되돌려주는 값**이라 신뢰할 수 없고,
막지 못한 모양은 전부 400 이어야 할 자리에서 500 이 된다.

NOTICE 2026-08-03 실측: `isinstance(payload, dict)` 가드를 지우는 뮤테이션이 **아무 테스트도
빨갛게 못 했다.** 그 가드가 막는 것(`"W10"` → `[]`)이 여기 있다.
"""

import pytest

from app.common.error import AppException
from app.common.error.errorcode.mobile_error_code import MobileErrorCode
from app.common.pagination import CursorCodec

CODEC = CursorCodec(
    fields=("created_at", "source_type", "source_id"),
    invalid=MobileErrorCode.INVALID_MOBILE_RECENT_EVENTS_CURSOR,
)

KEY = {
    "created_at": "2026-07-12T14:19:00+00:00",
    "source_type": "device_commands",
    "source_id": "cmd-1",
}


def test_round_trip_returns_the_same_key():
    assert CODEC.decode(CODEC.encode(**KEY)) == KEY


def test_token_is_url_safe_and_unpadded():
    """URL·쿼리에 그대로 실린다 — `+`/`/`/`=` 가 있으면 인코딩 없이는 못 싣는다."""
    token = CODEC.encode(**KEY)

    assert "=" not in token
    assert "+" not in token and "/" not in token


def test_same_key_gives_the_same_token_regardless_of_kwarg_order():
    """같은 지점이면 토큰도 같아야 한다 — 아니면 한 지점에 토큰이 여럿 생긴다.

    `json.dumps(sort_keys=True)` 가 그 성질을 준다. 없으면 dict 삽입 순서가 토큰에 샌다.
    """
    a = CODEC.encode(created_at=KEY["created_at"], source_type=KEY["source_type"], source_id=KEY["source_id"])
    b = CODEC.encode(source_id=KEY["source_id"], created_at=KEY["created_at"], source_type=KEY["source_type"])

    assert a == b


def test_encode_rejects_a_key_that_does_not_match_the_spec():
    """규격 불일치는 **프로그래밍 오류**라 도메인 예외로 안 감싼다 — 400 으로 내보내면
    우리 코드가 틀렸다는 사실이 클라이언트 입력 오류로 숨는다."""
    with pytest.raises(ValueError):
        CODEC.encode(created_at=KEY["created_at"])


@pytest.mark.parametrize(
    ("token", "왜"),
    [
        ("not-a-server-cursor", "base64 가 아니다"),
        ("", "빈 문자열"),
        ("W10", "유효한 base64 인데 JSON 이 배열(`[]`)이다 — `.get` 이 없어 500 이 될 자리"),
        ("Ig", "JSON 이 문자열 조각이라 dict 가 아니다"),
        ("eyJjcmVhdGVkX2F0IjoieCJ9", '키가 모자란다({"created_at": "x"})'),
        ("eyJjcmVhdGVkX2F0IjoxLCJzb3VyY2VfdHlwZSI6ImEiLCJzb3VyY2VfaWQiOiJiIn0", "created_at 이 숫자다"),
    ],
)
def test_decode_rejects_broken_or_forged_tokens(token, 왜):
    """전부 400 이어야 한다. 하나라도 새면 그 모양이 그대로 500 이 된다 — {왜}"""
    with pytest.raises(AppException) as exc_info:
        CODEC.decode(token)

    assert exc_info.value.error_code == MobileErrorCode.INVALID_MOBILE_RECENT_EVENTS_CURSOR


def test_unknown_extra_fields_are_dropped_not_rejected():
    """토큰에 옛 필드가 남아 있어도 새 코드가 안 깨진다 — 배포 중 진행 중인 세션을 위해."""
    older = CursorCodec(fields=(*CODEC.fields, "legacy"), invalid=CODEC.invalid)

    assert CODEC.decode(older.encode(**KEY, legacy="x")) == KEY
