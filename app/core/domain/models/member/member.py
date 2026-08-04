"""회원 도메인 모델 — Member."""

from __future__ import annotations

import re
from datetime import date, datetime
from enum import StrEnum
from typing import ClassVar, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, field_validator, model_validator
from uuid6 import uuid7

from app.common.error import AppException, MemberErrorCode


# provider 가 표시 이름을 안 줄 때 쓰는 기본 이름. 회원에게 이름이 없는 상태를 만들지 않는
# 것이 규칙이라(컬럼도 NOT NULL) 이 값은 엔티티가 쥔다 — 전에는 도메인 서비스가 미리 계산해
# 넘겼고, 그래서 "이름이 어떻게 정해지는가"가 회원 밖에 있었다.
DEFAULT_MEMBER_NAME = "사용자"


class Member(BaseModel):
    # 둘 다 pydantic 기본이 off다. 끄면 기본값과 대입이 검증을 건너뛴다.
    model_config = ConfigDict(validate_default=True, validate_assignment=True)

    # 스칼라 입력 필드의 길이 범위 (최소, 최대). 값객체를 가진 필드(`email`·`phone`)는 각자
    # 자기 불변식으로 지므로 여기 없다 — 값 제약의 소유자는 그 값객체다.
    #
    # 최소를 1 로 두는 이유: 이름은 provider 가 주는 값이라 사용자 오타가 아니고, 한 글자
    # 이름이 실제로 있을 수 있다. 막아서 얻는 것보다 정상 입력을 막아 잃는 것이 크다.
    #
    # **필드 제약이 아니라 쓰기 경로 검사다.** 필드에 걸면 저장소 복원 경로에도 걸려,
    # 범위 밖 옛 행 하나가 그 회원 조회를 통째로 터뜨린다(저장 컬럼이 `Text` 라 지금까지
    # 제한이 없었다). 새로 들어오는 값만 막고 옛 값은 읽힌다.
    #
    # (2026-07-30 프로덕션 실측: 회원 7명의 이름이 3~19자, 빈 값 0 — 이 범위는 여유롭다.
    #  같은 실측에서 `stores.address` 는 3행 중 2행이 빈 값이었다. 테이블마다 다르므로
    #  범위를 조일 때는 그 테이블을 직접 잰다.)
    LENGTH_LIMITS: ClassVar[dict[str, tuple[int, int]]] = {
        "name": (1, 40),  # 영문 풀네임까지 담을 여유
    }

    # 멤버 정보
    id: UUID
    email: Optional[Email] = None
    name: str
    phone: Optional[Phone] = None
    birthdate: Optional[date] = None
    gender: Optional[str] = None
    region: Optional[str] = None

    # 인증 정보
    oauth_provider: OauthProvider
    oauth_subject: str

    is_platform_admin: bool = False

    # 상태 정보
    status: MemberStatus = "active"  # 기본값은 enum 멤버가 아닌 문자열 — 아래 정의를 아직 못 본다
    withdrawn_at: Optional[datetime] = None

    # 동의 정보
    # TODO : 동의정보는 필수적으로 입력받아야 함. 현재 nullable
    terms_agreed_at: Optional[datetime] = None
    privacy_agreed_at: Optional[datetime] = None
    marketing_opt_in: bool = False

    # 메타 정보
    created_at: datetime
    updated_at: datetime

    @classmethod
    def register(
        cls,
        *,
        oauth_provider: OauthProvider | str,
        oauth_subject: str,
        now: datetime,
        name: str | None = None,
        email: Email | str | None = None,
        phone: Phone | str | None = None,
    ) -> Member:
        """소셜 신원으로 회원을 세운다.

        `name` 이 없으면 기본 이름으로 채운다 — provider 가 표시 이름을 안 주는 경우가 있고,
        이름 없는 회원은 만들지 않는다. 이 판정이 엔티티에 있는 이유는 "회원이 어떻게 생기는가"의
        일부이기 때문이다(전에는 도메인 서비스가 미리 계산해 넘겨서, 저장소를 부르는 쪽마다
        같은 규칙을 기억해야 했다).

        식별자는 여기서 만든다 — 내부 PK 라 밖에서 정해 줄 이유가 없고, 인자로 받으면 엉뚱한
        id 를 넣는 사고를 타입이 막지 못한다. `RefreshToken` 만 예외로 id 를 받는데, 그 값이
        JWT 페이로드의 `jti` 로 나가 토큰과 같아야 하기 때문이다.
        """
        return cls(
            id=uuid7(),
            name=cls._clean_name(name),
            oauth_provider=oauth_provider,
            oauth_subject=oauth_subject,
            email=email,
            phone=phone,
            created_at=now,
            updated_at=now,
        )

    @classmethod
    def _clean_name(cls, value: str | None) -> str:
        """이름을 다듬고 길이를 검사한다 — 생성·수정이 같은 규칙을 쓰게 하는 자리.

        비어 있으면 기본 이름으로 채운다. provider 가 표시 이름을 안 주는 경우가 있고,
        이름 없는 회원은 만들지 않는다(컬럼도 NOT NULL). 그래서 빈 값은 실패가 아니라 대체다.

        공백을 먼저 다듬은 뒤 길이를 잰다 — 같은 이름이 표기만 달라 검색에서 갈리지 않게.

        Args:
            value: 사용자·provider 가 준 이름. 없거나 공백뿐이면 기본 이름을 쓴다.
        Returns:
            앞뒤 공백을 다듬은 이름.
        Raises:
            AppException: 길이 범위를 벗어나면
                MemberErrorCode.MEMBER_PROFILE_FIELD_TOO_SHORT / …_TOO_LONG.
        """
        cleaned = (value or "").strip() or DEFAULT_MEMBER_NAME
        minimum, maximum = cls.LENGTH_LIMITS["name"]
        if len(cleaned) < minimum:
            raise AppException(MemberErrorCode.MEMBER_PROFILE_FIELD_TOO_SHORT)
        if len(cleaned) > maximum:
            raise AppException(MemberErrorCode.MEMBER_PROFILE_FIELD_TOO_LONG)
        return cleaned

    # ── 프로필 수정 — `None` 의 뜻이 다른 필드는 메서드를 가른다 ────────────
    #
    # `change_profile`(name·email)에서 `None` 은 "이번에 안 바꿈"이고, `change_phone` 에서는
    # "지움"이다. 한 메서드에 몰면 두 뜻이 한 인자에 겹쳐, `{"phone": null}` 이 거부도 반영도
    # 아닌 **조용한 no-op** 이 된다 — 전화번호가 안 지워지는데 200 이 나간다.
    # (`Store.change_floor_area` · `Aircon.change_model` 이 같은 판례다)
    #
    # 비울 수 있는 것이 phone 뿐인 근거: 채널의 비우기 금지 목록
    # (`UpdateDashboardMemberRequest.validate_partial`)에 phone 만 빠져 있고, 저장 컬럼
    # `members.phone` 도 nullable 이다. `name` 은 NOT NULL 이고 `email` 은 로그인 신원이다.
    #
    # **값이 그대로면 조용한 no-op 이다** — 예외가 아니다(은수 결정, 2026-07-31.
    # `Aircon.change_profile` 과 같은 근거: "보냈는데 값이 같다"는 정상 사용이고, 부분 PATCH 가
    # 200 이어야 한다). `updated_at` 도 안 움직인다. 빈 요청 거부는 응용 층이 진다 —
    # `application/member/member_mutations.member_mutation` 이 `touched` 로 세어 아무 갈래도
    # 안 서면 DASHBOARD_INVALID_USER_PAYLOAD 를 낸다(2026-08-01 전에는 저장소 안이었다).

    def change_profile(
        self,
        *,
        now: datetime,
        name: str | None = None,
        email: Email | str | None = None,
    ) -> None:
        """이름·이메일을 바꾼다. **비울 수 없다** — `None` 은 "이번에 안 바꿈"이다.

        비울 수 있는 필드(전화번호)는 `change_phone` 으로 갈라 뒀다.

        Args:
            now: 수정 시각.
            name: 새 이름. 생략하면 안 바꾼다. 공백뿐이면 기본 이름으로 대체된다.
            email: 새 이메일. 생략하면 안 바꾼다.
        Raises:
            AppException: 탈퇴한 회원이면 MemberErrorCode.MEMBER_STATUS_TRANSITION_FORBIDDEN.
                이름 길이가 범위 밖이면 MEMBER_PROFILE_FIELD_TOO_SHORT / …_TOO_LONG.
            ValidationError: 이메일 형식이 아니면 — 판정 소유자는 `Email` 값객체다.
        """
        self._ensure_profile_editable()

        requested = {
            "name": self._clean_name(name) if name is not None else None,
            "email": Email.model_validate(email) if email is not None else None,
        }
        changed = {
            field: value
            for field, value in requested.items()
            if value is not None and value != getattr(self, field)
        }
        if not changed:
            return

        for field, value in changed.items():
            setattr(self, field, value)
        # `oauth_subject` 는 provider 가 정한 고유 id 라 프로필 수정과 무관하다.
        self.updated_at = now

    def change_phone(self, phone: Phone | str | None, *, now: datetime) -> None:
        """전화번호를 바꾼다. **비울 수 있다** — `None`·공백뿐인 값은 "지움"이다.

        공백을 지움으로 읽는 것은 프론트가 `trim() || null` 로 보내는 것과 뜻을 맞추기
        위해서다(`Aircon._clean_optional` 과 같은 근거). 값이 지금과 같으면 조용한 no-op 이고
        `updated_at` 도 안 움직인다 — 이미 비어 있는데 또 비우는 `{"phone": null}` 이 그 경우다.

        Args:
            phone: 새 전화번호. `None` 이거나 공백뿐이면 지운다.
            now: 수정 시각.
        Raises:
            AppException: 탈퇴한 회원이면 MemberErrorCode.MEMBER_STATUS_TRANSITION_FORBIDDEN.
            ValidationError: 전화번호 형식이 아니면 — 판정 소유자는 `Phone` 값객체다.
        """
        self._ensure_profile_editable()

        blank = phone is None or (isinstance(phone, str) and not phone.strip())
        narrowed = None if blank else Phone.model_validate(phone)
        if narrowed == self.phone:
            return
        self.phone = narrowed
        self.updated_at = now

    def _ensure_profile_editable(self) -> None:
        """프로필을 고칠 수 있는 상태인지 본다 — 갈라진 수정 메서드들이 공유하는 문턱.

        탈퇴는 종착역이라 그 뒤의 수정은 되살리기의 뒷문이 된다. 메서드를 가른 뒤 이 검사를
        한쪽만 갖고 있으면 다른 쪽이 그 뒷문이 되므로 자리를 하나로 모은다.

        Raises:
            AppException: 탈퇴한 회원이면 MemberErrorCode.MEMBER_STATUS_TRANSITION_FORBIDDEN.
        """
        if self.status is MemberStatus.WITHDRAWN:
            raise AppException(MemberErrorCode.MEMBER_STATUS_TRANSITION_FORBIDDEN)

    def grant_platform_admin(self, *, now: datetime) -> None:
        self._set_platform_admin(True, now=now)

    def revoke_platform_admin(self, *, now: datetime) -> None:
        self._set_platform_admin(False, now=now)

    def _set_platform_admin(self, granted: bool, *, now: datetime) -> None:
        # 승격·회수는 프로필 수정이 아니라 별도 행위다(change_profile 에 자리를 두지 않은 이유).
        if self.status is MemberStatus.WITHDRAWN:
            raise AppException(MemberErrorCode.MEMBER_STATUS_TRANSITION_FORBIDDEN)
        if self.is_platform_admin is granted:
            raise AppException(MemberErrorCode.DASHBOARD_INVALID_USER_PAYLOAD)
        self.is_platform_admin = granted
        self.updated_at = now

    def suspend(self, *, now: datetime) -> None:
        self._transition_to(MemberStatus.SUSPENDED, now=now)

    def reinstate(self, *, now: datetime) -> None:
        self._transition_to(MemberStatus.ACTIVE, now=now)

    def _transition_to(self, target: MemberStatus, *, now: datetime) -> None:
        # 탈퇴는 종착역이고, 같은 상태로 다시 가는 것은 전이가 아니다.
        if self.status is MemberStatus.WITHDRAWN or target is self.status:
            raise AppException(MemberErrorCode.MEMBER_STATUS_TRANSITION_FORBIDDEN)
        self.status = target
        self.updated_at = now

    def is_usable(self) -> bool:
        # TODO: 상태 이관 마이그레이션 후 `status is MemberStatus.ACTIVE` 한 줄로 축소.
        return is_usable_state(self.status, self.withdrawn_at)


def is_usable_state(status: MemberStatus | str, withdrawn_at: datetime | None) -> bool:
    """상태 두 값만으로 "이 회원을 쓸 수 있나"를 판정한다.

    엔티티가 있으면 `Member.is_usable()` 을 쓴다. 이 함수는 **엔티티를 못 세우는 자리**를 위한
    것이다 — 읽기 투영(`AuthMember`)만 손에 쥔 곳, 원시값 두 개만 받는 도메인 서비스, 두 컬럼만
    조회한 어댑터. 그 자리들이 같은 조건을 각자 적고 있으면 정책이 바뀔 때 한쪽만 고치는 사고가 난다.

    SQL 단계에서 거르는 자리는 또 다르다 — 아직 읽지 않은 행이라 파이썬 판정을 못 쓴다.
    그쪽 소유자는 `persistence/member_clauses.usable_member()` 이고, 이 함수와 같은 뜻이다.
    한쪽을 고치면 다른 쪽도 따라가야 한다.
    """
    return status == MemberStatus.ACTIVE and withdrawn_at is None


class Email(BaseModel):
    model_config = ConfigDict(frozen=True)

    # RFC 5321 이 정한 주소 상한. 우리가 고른 값이 아니라 표준이라, 저장된 옛 값이 이걸
    # 어길 가능성이 사실상 없다 — 그래서 값객체가 생성 시점에 걸어도 복원이 안 터진다.
    # (2026-07-30 실측: 저장된 이메일 6개가 17~26자로 상한의 10분의 1도 안 쓴다)
    MAX_LENGTH: ClassVar[int] = 254

    value: str

    @model_validator(mode="before")
    @classmethod
    def _accept_plain_string(cls, data):
        return {"value": data} if isinstance(data, str) else data

    @field_validator("value")
    @classmethod
    def _normalize(cls, value: str) -> str:
        # 제어문자는 **strip 전 원문**에서 본다 — 양끝 CRLF 를 strip 이 먼저 떼어내면 검사가
        # 통과해 버리고, 그 값이 에러 detail·로그로 echo 될 때 로그 인젝션 방벽이 뚫린다(B-2).
        if any(ord(char) < 0x20 or ord(char) == 0x7F for char in value):
            raise ValueError("이메일에 제어 문자를 쓸 수 없다")
        normalized = value.strip().lower()
        local, sep, domain = normalized.partition("@")
        if not sep or not local or not domain:
            raise ValueError("이메일은 '@' 앞뒤에 값이 있어야 한다")
        if len(normalized) > Email.MAX_LENGTH:
            raise ValueError(f"이메일은 {Email.MAX_LENGTH}자를 넘을 수 없다")
        return normalized


class Phone(BaseModel):
    model_config = ConfigDict(frozen=True)

    value: str

    @model_validator(mode="before")
    @classmethod
    def _accept_plain_string(cls, data):
        return {"value": data} if isinstance(data, str) else data

    @field_validator("value")
    @classmethod
    def _normalize(cls, value: str) -> str:
        # 매장 유선(지역번호 포함 9~10)과 휴대폰(10~11)이 함께 들어온다.
        digits = re.sub(r"[\s\-()]", "", value.strip())
        digits = re.sub(r"^\+82", "0", digits)
        if not digits.isdigit():
            raise ValueError("전화번호는 숫자와 구분자(-, 공백, 괄호)만 담을 수 있다")
        if not 9 <= len(digits) <= 11:
            raise ValueError("전화번호는 숫자 9~11자리여야 한다")
        return digits


class MemberStatus(StrEnum):
    ACTIVE = "active"  # 기본값. 회원이 정상적으로 이용 가능한 상태.
    SUSPENDED = "suspended"  # 운영자가 정지시킨 상태. 로그인은 되지만 서비스 이용이 제한된다.
    # 도달 경로가 아직 없다 — 탈퇴 엔드포인트가 없어 `withdraw()` 전이 메서드를 걷었다
    # (2026-07-28). 상태를 남기는 이유는 DB CHECK(20260728_0002)가 이 값을 허용하고,
    # `is_usable_state` 가 "탈퇴한 회원은 못 쓴다"를 이 값으로 판정하기 때문이다.
    # 탈퇴를 만들 때 전이 메서드부터 되살린다.
    # 이 상태로 가는 길이 지금은 없다 — 탈퇴 엔드포인트가 없어 `withdraw()` 전이 메서드를
    # 걷었다(2026-07-28). 값을 남기는 이유는 DB CHECK(20260728_0002)가 허용하고
    # `is_usable_state` 가 "탈퇴한 회원은 못 쓴다"를 이 값으로 판정하기 때문이다.
    # 탈퇴를 만들 때 전이 메서드부터 되살린다.
    WITHDRAWN = "withdrawn"  # 회원이 스스로 탈퇴한 상태. 로그인·서비스 이용 모두 불가. 탈퇴 후 재가입 시 새 회원으로 취급한다.


class OauthProvider(StrEnum):
    # 검증기가 구현된 것만 둔다(`oauth_social_provider_verifier`). 목록에만 있고 검증 경로가
    # 없으면 DB 는 받아주는데 앱이 AUTH_PROVIDER_UNSUPPORTED 로 거부하는 값이 생긴다.
    KAKAO = "kakao"
    GOOGLE = "google"
    APPLE = "apple"


# 인스턴스 생성만 보면 없어도 되지만(pydantic이 자동 재조립), `model_fields`를 직접 읽는
# 대조 테스트에서는 ForwardRef가 그대로 남아 email·phone을 잘못 읽는다.
Member.model_rebuild()
