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

하나로 합치면 소속이 없는 경우에 매장 필드를 뭐로든 채워야 한다. 형태를 가르면 지어낼
자리 자체가 없어진다.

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

    @classmethod
    def of(cls, context: "SessionContextView", tokens: "SessionTokens") -> "SessionIssued":
        """통과한 컨텍스트와 발행된 토큰쌍을 한 결과로 합친다.

        도메인 발급기는 컨텍스트를 쥐지 않아 토큰 문자열만 돌려준다. 그 두 조각을 합치는 일이
        발급 흐름 셋(소셜 로그인·매장 합류·개발용 발급)에 똑같이 필요하다 — 각자 적으면
        어느 필드를 싣는지가 갈린다. 합치는 자리가 **결과 자신**인 이유는 셋 다 이 파일 안에
        있어 밖을 안 봐도 되기 때문이다.

        판정은 없다 — "이 세션을 열어도 되는가"는 도메인 서비스가 이미 걸렀다.
        """
        return cls(
            member_id=context.member.id,
            store_id=context.store.id,
            store_role=context.membership.store_role,
            membership_status=context.membership.status,
            access_token=tokens.access_token,
            refresh_token=tokens.refresh_token,
        )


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

    NOTE **소속만 엔티티다.** `Membership` 엔티티를 그대로 써 `is_active()` 같은 술어를
    재사용한다. 회원·매장은 위 두 이유로 View 로 남는다.

    이름에 `Auth` 접두를 넣지 않는다 — 그건 **누가 쓰는지**를 말하지 무엇인지를 말하지
    않는다(`AdminQueries`·`DashboardMember` 와 같은 결함).
    """

    member: SessionMemberView
    store: SessionStoreView
    membership: Membership
