"""ports · Contract — 토큰 발급의 결과로 경계를 건너는 값.

저장소 반환값(`contracts/member.py`)이나 토큰 클레임(`contracts/token.py`)과 같은 자리에 두는
이유는 성격이 같아서다 — 안쪽이 만들고 바깥이 받아 가는 **경계 데이터**다.

`token.py` 와 파일을 가른 것은 방향이 반대이기 때문이다. 거기는 토큰을 **만들어 달라고 넣는**
클레임이고, 여기는 **만들어져 나온** 결과다.

## 두 층으로 갈려 있다

같은 "발급 결과"인데 **누가 만들고 누가 받는지**가 달라 층이 둘이다.

    도메인 → 응용     SessionTokens                      발행된 토큰 문자열만
    응용 → 채널 밖    SessionIssued · StoreJoinRequired  거기에 신원·매장을 얹은 것

도메인 서비스는 **무엇을 줄지 정하고 그것을 만드는 일**만 한다 — 조회도 조립도 하지 않으므로
`store_id`·`store_role` 같은 것을 실을 수 없다(그건 컨텍스트를 쥔 쪽이 안다). 응용층이 자기가
쥔 컨텍스트와 합쳐 아래 층으로 옮겨 담는다.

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
from datetime import datetime
from uuid import UUID

from app.core.domain.models.member.member import MemberStatus, OauthProvider
from app.core.domain.models.member.membership import Membership
from app.core.domain.models.store.enums.store_status import StoreStatus


@dataclass(frozen=True)
class SessionTokens:
    """도메인이 발행한 세션 토큰쌍 — 신원은 담지 않는다(발행자가 컨텍스트를 안 쥔다)."""

    access_token: str
    refresh_token: str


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


@dataclass(frozen=True)
class SessionMemberView:
    """세션을 열어도 되는지 판정하는 데 필요한 회원 값.

    **엔티티가 아닌 이유**: `Member` 는 `Email`·`Phone` 값객체를 세우며 복원한다 — 옛 값
    하나가 지금 규칙을 어기면 **로그인이 통째로 500** 이 된다. 조회 경로는 관대해야 한다.
    """

    id: UUID  # 회원 uuid7
    email: str | None  # 표시용. provider 가 안 주면 None(카카오가 그렇다)
    name: str | None  # 표시 이름
    oauth_provider: OauthProvider  # 로그인 수단
    # `withdrawn` 을 포함한다 — 은수 결정 2026-07-31. 여기를 다시 좁히면 탈퇴 회원 행에서 500 이 난다.
    status: MemberStatus  # 세 값 전부 올 수 있다
    withdrawn_at: datetime | None  # 탈퇴 시각. 안 했으면 None


@dataclass(frozen=True)
class SessionStoreView:
    """같은 판정에 필요한 매장 값.

    **엔티티가 아닌 이유**: `Store` 는 `StoreSchedule`(jsonb)을 파싱한다 — 세션 하나 여는 데
    치를 값이 아니다.
    """

    id: UUID  # 매장 uuid7
    name: str  # 표시 이름
    address: str  # 표시 주소
    status: StoreStatus  # `is_connectable` 로 세션 허용을 가른다


@dataclass(frozen=True)
class SessionContextView:
    """세션 판정의 입력 — (회원, 매장, 소속) 삼중항.

    NOTICE **소속만 엔티티다.** 읽기 모델(`AuthMembership`)이 `Membership` 엔티티와 필드가
    사실상 같아(시각 둘 차이) 2026-08-05 에 걷었다 — 덤으로 `is_active()` 같은 술어를
    그대로 쓴다. 회원·매장은 위 두 이유로 View 로 남는다.

    이름에서 `Auth` 접두를 걷은 것도 같은 날이다 — 그건 **누가 쓰는지**를 말하지 무엇인지를
    말하지 않았다(`AdminQueries`·`DashboardMember` 와 같은 결함).
    """

    member: SessionMemberView
    store: SessionStoreView
    membership: Membership
