"""ports · Contract — 토큰 발급의 결과로 경계를 건너는 값.

`auth_service.issue_tokens` 가 만들고 유스케이스·라우터가 소비한다. 저장소 반환값
(`contracts/member.py`)이나 토큰 클레임(`contracts/token.py`)과 같은 자리에 두는 이유는 성격이
같아서다 — 안쪽이 만들고 바깥이 받아 가는 **경계 데이터**다.

`token.py` 와 파일을 가른 것은 방향이 반대이기 때문이다. 거기는 토큰을 **만들어 달라고 넣는**
클레임이고, 여기는 **만들어져 나온** 결과다.

## 왜 하나가 아니라 둘인가

각각은 필드만 든 봉투지만, **둘로 갈려 있다는 사실 자체가 규칙을 표현한다.**

    SessionIssued        매장이 정해졌다  → store_id·store_role·membership_status 가 있다
    StoreJoinRequired    아직 소속이 없다 → 그 필드들이 아예 없다

하나로 합치면 소속이 없는 경우에 매장 필드를 뭐로든 채워야 한다. 실제로 전에는 두 결과가 같은
dict 8키를 공유해서 `membership_status="none"` 이라는 **없는 상태값을 만들어 썼고**, 그 값이
어휘를 갈라놓기까지 했다(`auth_response.py` 만 `Literal["active","none"]`, 나머지 세 곳은
`["active","archived"]`). 형태를 가르면 지어낼 자리 자체가 없어진다.

즉 이 둘은 "둘 중 하나"라는 갈래를 타입으로 만든 것이고, 그래서 봉투이면서 규칙이다.
바깥 응답이 요구하는 `null` 채움과 `requires_store_invite` 플래그는 라우터가 만든다 —
안쪽은 없는 값을 모른다.
"""

from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True)
class SessionIssued:
    """세션이 열렸다 — 매장이 정해진 상태의 결과."""

    member_id: UUID
    store_id: UUID
    store_role: str
    membership_status: str
    access_token: str
    refresh_token: str


@dataclass(frozen=True)
class StoreJoinRequired:
    """아직 매장 소속이 없다 — 세션 대신 가입 토큰을 준다."""

    member_id: UUID
    join_store_token: str


TokenIssueResult = SessionIssued | StoreJoinRequired
