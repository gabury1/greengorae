"""application · Helper — 토큰 식별자를 감사 로그에 실을 형태로 줄인다.

회전과 로그아웃이 나눠 쓴다. 두 흐름이 같은 토큰을 다루므로 로그에서 이어 보려면 표기가
같아야 하는데, 각자 적으면 자릿수만 달라져도 상관관계가 끊긴다.
"""

import hashlib
from uuid import UUID


def token_id_hash(token_id: UUID) -> str:
    """토큰 id 를 감사 로그용 지문으로 줄인다.

    원문을 남기지 않는 이유는 로그가 토큰 재발급의 재료가 되면 안 되기 때문이다. 앞 16자리만
    쓰는 것은 같은 토큰을 잇기에 충분하고 되돌리기에는 모자란 길이라서다.

    Args:
        token_id: 클레임이나 저장된 행에서 온 토큰 식별자.
    Returns:
        SHA-256 16자리 지문. 같은 id 는 언제나 같은 값이 되고, 역추적은 안 된다.
    """
    return hashlib.sha256(str(token_id).encode()).hexdigest()[:16]
