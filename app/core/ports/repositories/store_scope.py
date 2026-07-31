"""매장 경계 조회 어휘 — 정본 저장소 포트가 공유하는 센티널.

표준 CRUD 의 R 슬롯은 `find(id, *, store_id: UUID | AnyStore)` 하나로 합쳐진다.
합치기 전에는 `find_aircon(store_id, id)` 와 `find_aircon_by_id(id)` 가 **다른
메서드**라, 매장 경계를 빠뜨리는 것이 문법적으로 불가능했다.

**`store_id` 에 기본값을 주지 않는 이유가 여기 있다.** `store_id: UUID | None = None`
로 합치면 `find(id)` 가 조용히 전역 조회가 된다 — fail-closed 가 fail-open 으로
뒤집힌다. 전역 조회를 하려면 `ANY_STORE` 를 **말해야** 하고, 그러면 그 결정이
코드에 남아 grep 된다.

    repo.find(aircon_id, store_id=store_id)   # 매장 경계 안
    repo.find(aircon_id, store_id=ANY_STORE)  # 전역 — 왜 전역인지 옆에 적을 것
    repo.find(aircon_id)                      # TypeError. 이게 강제다.

CI 에 정적 타입체커가 없으므로(dev 의존성은 pytest·import-linter·ruff 뿐) 실제
강제력은 타입힌트가 아니라 **키워드 전용 + 기본값 부재 → 런타임 TypeError** 다.
시그니처 래칫 테스트가 그것을 잰다(tests/unit/test_aircon_repository_contract.py).

쓰기(U)에는 `AnyStore` 를 허용하지 않는다 — 오늘 쓰기 경로에서 경계 없는 갱신을
필요로 하는 호출자가 0건이다.

자리: `app/core/ports/` 아래다. 포트·어댑터·도메인 서비스가 함께 import 하는데
셋 다 이미 `ports.repositories` 를 향한 화살표를 갖고 있어 레이어 계약
(pyproject "헥사고날 레이어")에 새 화살표가 생기지 않는다. stdlib 밖 import 는
0개라 "포트는 구현 기술을 모른다" 도 만족한다.
"""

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
