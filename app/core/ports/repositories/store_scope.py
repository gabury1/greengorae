"""매장 경계·선택 필터 어휘 — 정본 저장소 포트가 공유하는 센티널 둘."""

from __future__ import annotations

from enum import Enum
from typing import Final


class AnyStore(Enum):
    """ "매장 경계 없이 전역" 을 명시적으로 말하는 센티널 타입.

    `None` 을 쓰지 않는 이유: 필터 자리에서 `None` 은 언제나 SQL NULL(`IS NULL`)
    이어야 한다. 같은 포트 안에서 `None` 이 한 번은 "전역", 한 번은 "IS NULL" 이면
    조용히 틀린 결과를 낸다.
    """

    ANY = "any"


ANY_STORE: Final = AnyStore.ANY


class Unset(Enum):
    """ "이 필터는 술어를 안 건다" 를 말하는 센티널 타입 — `find_all` 의 선택 필터 기본값.

    `None` 을 쓰지 않는 이유는 `AnyStore` 와 같다. 필터 자리에서 `None` 은 언제나
    SQL NULL(`IS NULL`)이어야 한다(설계문서 규칙 3). 실물이 여기 있다 —
    `NodeRepository.find_all(aircon_id=None)` 은 **미배정 풀**(`aircon_id IS NULL`)이고
    "에어컨으로 안 거름"이 아니다. 두 뜻을 한 값에 얹으면 필터를 하나 더 여는 순간
    갈린다: `hub_id=None` 이 "허브 없는 노드"인지 "허브로 안 거름"인지 코드만 봐선
    구별할 수 없다.

        find_all(store_id=s)                    aircon 술어 없음 — 매장 전체
        find_all(store_id=s, aircon_id=None)    aircon_id IS NULL — 미배정 풀
        find_all(store_id=s, aircon_id=a)       그 에어컨에 물린 노드

    **`AnyStore` 와 역할이 다르다 — 합치지 마라.** 위 모듈 docstring 참조:
    `ANY_STORE` 는 경계를 여는 것이라 기본값을 주면 안 되고(fail-open),
    `UNSET` 은 선택 필터라 기본값이어야 한다(생략이 정상).
    """

    UNSET = "unset"


UNSET: Final = Unset.UNSET
