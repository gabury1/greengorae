"""매장 경계·선택 필터 어휘 — 정본 저장소 포트가 공유하는 센티널 둘.

표준 CRUD 의 R 슬롯은 `find(*, store_id: UUID | AnyStore, id)` 하나로 합쳐진다.
한 슬롯으로 합치면 매장 경계가 **인자**가 되어, 빼먹는 것이 문법적으로 가능해진다.
그래서 경계 없는 조회는 `AnyStore` 라는 **이름 있는 값**으로만 표현한다 — 생략이 아니라
선언이라야 리뷰에서 보인다.

**`store_id` 에 기본값을 주지 않는 이유가 여기 있다.** `store_id: UUID | None = None`
로 합치면 `find(id)` 가 조용히 전역 조회가 된다 — fail-closed 가 fail-open 으로
뒤집힌다. 전역 조회를 하려면 `ANY_STORE` 를 **말해야** 하고, 그러면 그 결정이
코드에 남아 grep 된다.

    repo.find(store_id=store_id, aircon_id=aircon_id)   # 매장 경계 안
    repo.find(store_id=ANY_STORE, aircon_id=aircon_id)  # 전역 — 왜 전역인지 옆에 적을 것
    repo.find(aircon_id=aircon_id)                      # TypeError. 이게 강제다.

CI 에 정적 타입체커가 없으므로(dev 의존성은 pytest·import-linter·ruff 뿐) 실제
강제력은 타입힌트가 아니라 **키워드 전용 + 기본값 부재 → 런타임 TypeError** 다.
시그니처 래칫 테스트가 그것을 잰다(tests/unit/test_aircon_repository_contract.py).

쓰기(U)에는 `AnyStore` 를 허용하지 않는다 — 오늘 쓰기 경로에서 경계 없는 갱신을
필요로 하는 호출자가 0건이다.

## 인자 순서 — 경계가 맨 앞이다 (2026-08-02)

경계는 "무엇을 좁히나"라서 식별자보다 먼저 읽혀야 하고, 그 순서가 슬롯이 실제로
발행하는 술어 순서(`SELECT … WHERE <경계> AND id = :id FOR UPDATE`)와 같아진다.
파이썬에서 키워드 전용은 위치 인자 뒤에만 올 수 있으므로, 경계를 앞으로 빼면
**그 슬롯의 인자가 전부 키워드 전용**이 된다 — 부작용이 아니라 목적이다. 호출부에서
나란히 선 UUID 둘 중 어느 쪽이 경계인지를 순서로 세지 않아도 된다.

경계 인자를 받는 슬롯은 그래서 전부 이 모양이다 — **경계 → 식별자 → 나머지**:

    aircon_repository.find(*, store_id, aircon_id)
    aircon_repository.update(*, store_id, aircon_id, mutate)
    aircon_repository.delete(*, store_id, aircon_id)
    hub_repository.find(*, store_id, hub_id)
    hub_repository.update(*, store_id, hub_id, mutate)
    membership_repository.update(*, member_id, membership_id, mutate)
    node_repository.claim_slot(*, aircon_id, node_id, now)

경계 인자가 없는 슬롯(`create` · `find_by` · `find_all` 의 일부 · 매장에 안 매달린
엔티티의 `find`/`update`)은 이 규칙 밖이다. 어느 슬롯이 경계를 지는지는 "그 인자가
락·조회 술어로 들어가는가"로 정해지지 인자 개수로 정해지지 않는다.

## 왜 엔티티에도 있는 값을 또 받나

`aircons.store_id` 는 컬럼으로 있고, 복원된 `Aircon` 도 그 값을 들고 있다.
`memberships.member_id` 도 마찬가지다. 그래도 슬롯이 경계를 **인자로** 받는 이유:

  · **엔티티는 이 슬롯의 `SELECT … FOR UPDATE` 의 결과로 세워진다.** 술어를 걸 시점엔
    아직 엔티티가 없다. "잠그고 나서 `entity.store_id != store_id` 를 파이썬으로 비교"
    하는 모양은 **이미 남의 행을 잠근 뒤**이고, 그 잠금과 비교 사이가 창이다. 경계를
    인자로 받아야 그것이 락 술어 안으로 들어가고, 못 찾는 것이 곧 거절이 된다 —
    "경계는 술어로 친다"가 이 뜻이다(설계문서 규칙 2).
  · **경계는 클라이언트가 따로 주는 값이다.** 저장된 행에서 읽어 오는 값이 아니라
    요청이 주장하는 값이고, 슬롯은 그 주장을 검증한다. 라우트를 보면 둘이 각각 온다:

        PATCH  /dashboard/stores/{store_id}/aircons/{aircon_id}
        DELETE /dashboard/stores/{store_id}/aircons/{aircon_id}
        GET    /dashboard/stores/{store_id}/hubs/{hub_id}
        PATCH  /dashboard/users/{member_id}/memberships/{membership_id}
        PATCH  /dashboard/stores/{store_id}/aircons/{aircon_id}/nodes  (node_id 는 본문)

    경계를 안 걸면 `PATCH /users/{A}/memberships/{B 의 소속 id}` 가 통한다 — 인가는
    "관리자인가"까지만 봤고 "이 소속이 A 의 것인가"는 아무도 안 본 채 남의 소속이
    바뀐다. 엔티티가 그 값을 들고 있다는 것은 이 검증을 대신해 주지 않는다: 엔티티가
    손에 들어온 시점에 이미 그 행을 잠갔기 때문이다.

**`ANY_STORE` 와 `UNSET` 은 합치지 않는다.** 둘 다 "이 술어를 안 건다"로 보이지만
지는 위험이 정반대다:

    ANY_STORE   *경계* 를 안 건다      빠뜨리면 남의 매장이 딸려온다 → 명시를 강제한다
    UNSET       *선택 필터* 를 안 건다  생략이 정상이다 → 기본값으로 둔다

그래서 `store_id` 에는 기본값이 없고(생략 = TypeError), 선택 필터에는 `UNSET` 이
기본값이다(생략 = 안 거름). 한 어휘로 합치면 둘 중 하나가 반드시 틀린다 — 합친
어휘에 기본값을 주면 경계가 fail-open 이 되고, 안 주면 노드 목록 하나 뽑는 데
필터 셋을 전부 적어야 한다.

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
