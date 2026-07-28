"""domain/models — 세션을 열 수 있는가에 대한 도메인의 답.

세션은 (회원, 매장, 역할) 삼중항이다 — `AccessTokenClaims` 가 `store_id`·`store_role` 을 필수로
요구한다. 그래서 **매장 소속이 없으면 세션은 성립하지 않는다.** 그건 제품이 정한 정책이 아니라
세션의 정의다.

그런데 "소속이 없다"와 "소속이 잘못됐다"는 다르다.

    아직 없다      가입하면 풀린다        → 오류가 아니라 다음 단계가 있다
    잘못됐다       정지·보관·비활성 매장   → 거부다

전에는 도메인이 둘을 구별하지 않고 `AUTH_MEMBERSHIP_NOT_FOUND` 하나로 뭉갰다. 그래서 소셜 로그인
유스케이스가 도메인을 부르기 *전에* `context is None` 을 자기가 먼저 검사하고 다른 답(가입 토큰
발급)을 냈다 — 같은 상태를 도메인은 오류, 유스케이스는 정상이라고 부르는 자기모순이었다.

이 타입이 그 갈래를 도메인 어휘로 만든다. 판정은 여기, 실행(어떤 토큰을 발급할지)은 응용이다.
"""

from dataclasses import dataclass

from app.core.domain.models.auth.read_models import AuthMembershipContext


@dataclass(frozen=True)
class SessionAllowed:
    """세션을 열 수 있다. 검증을 통과한 컨텍스트를 그대로 실어 보낸다."""

    context: AuthMembershipContext


@dataclass(frozen=True)
class NeedsStoreJoin:
    """아직 매장 소속이 없다 — 오류가 아니라 가입 전 단계다.

    필드가 없는 것은 의도다. 소속이 없다는 사실 외에 실어 보낼 것이 없고, 여기에 매장 관련
    필드를 두면 "없는 매장"의 값을 지어내야 한다(전에 응답이 `membership_status="none"` 이라는
    없는 상태값을 만들어낸 것이 정확히 그 증상이었다).
    """


SessionAccess = SessionAllowed | NeedsStoreJoin
