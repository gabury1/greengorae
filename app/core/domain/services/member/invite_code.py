"""domain · Service — 연결 키(초대코드)의 대조 형태.

원본 연결 키는 **저장하지 않는다.** 저장되는 것은 이 함수가 만든 해시 하나이고,
`store_invitations.code_hash` 의 UNIQUE 가 그 값으로 대조한다.

여기가 도메인인 이유는 `strip().lower()` 때문이다. 연결 키는 사람이 전화로 받아치는
값이라(대소문자·앞뒤 공백이 흔들린다) "같은 키인가"의 판정이 곧 업무 규칙이다. 그 규칙이
발급 쪽(usecase)과 소비 쪽(어댑터)에 따로 적히면 한쪽만 고치는 순간 **발급한 키로 합류가
안 된다** — 예외도 로그도 없이 AUTH_INVITE_INVALID 만 나온다.

시크릿은 도메인이 아니다. 그래서 값을 여기 두지 않고 **인자로 받는다** — 소유자는
`Settings.invite_code_hash_secret` 이고 배선은 container 가 진다.

**만드는 규칙과 대조하는 규칙이 같은 파일에 산다**(2026-08-05). 전에는 생성이 응용층
(`store_invitation_issuing`)에, 대조가 여기에 있었다. 둘은 짝이다 — 알파벳에 `I`·`O` 를
넣으면 아래 `strip().lower()` 로는 못 막는 혼동이 생긴다. 한쪽만 고치면 그 결합이 조용히
깨지므로 같은 자리에 둔다.
"""

import hmac
import secrets

# Crockford Base32 에서 헷갈리는 문자(I·L·O·U)와 0·1 을 뺀 30자.
# 전화기로 받아치기 쉽고 대소문자·혼동 오타에 강하다 — 위 `strip().lower()` 와 짝이다.
_ALPHABET = "ABCDEFGHJKMNPQRSTVWXYZ23456789"
_LENGTH = 8


def generate_invite_code() -> str:
    """점주에게 전화로 불러 줄 원본 연결 키를 만든다 — 저장은 이 값의 해시로 한다.

    Returns:
        혼동 문자를 뺀 30자 알파벳에서 고른 8자.
    """
    # secrets.choice = CSPRNG. 초대코드는 추측 시 매장 탈취로 이어지므로 random 대신 필수.
    return "".join(secrets.choice(_ALPHABET) for _ in range(_LENGTH))


def hash_invite_code(invite_code: str, *, secret: str) -> str:
    """연결 키를 저장·대조 형태로 옮긴다.

    Args:
        invite_code: 사람이 받아치는 원본 키. 앞뒤 공백·대소문자는 무시한다.
        secret: HMAC 키. 빈 값이면 그 자체가 설정 오류라 호출자가 먼저 막는다.
    Returns:
        소문자 16진 문자열(sha256, 64자).
    """
    normalized = invite_code.strip().lower()
    return hmac.digest(
        secret.encode("utf-8"),
        normalized.encode("utf-8"),
        "sha256",
    ).hex()
