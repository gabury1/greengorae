"""회원 도메인 모델 — Member."""

from __future__ import annotations

import re
from datetime import date, datetime
from enum import StrEnum
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from app.common.error import AppException, MemberErrorCode


# pending 계정의 oauth_subject 접두어 — 규약이 흩어지지 않게 한곳에 둔다.
PENDING_SUBJECT_PREFIX = "pending:"


class Member(BaseModel):
    # 둘 다 pydantic 기본이 off다. 끄면 기본값과 대입이 검증을 건너뛴다.
    model_config = ConfigDict(validate_default=True, validate_assignment=True)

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
        id: UUID,
        name: str,
        oauth_provider: OauthProvider | str,
        oauth_subject: str,
        now: datetime,
        email: Email | str | None = None,
        phone: Phone | str | None = None,
    ) -> Member:
        return cls(
            id=id,
            name=name,
            oauth_provider=oauth_provider,
            oauth_subject=oauth_subject,
            email=email,
            phone=phone,
            created_at=now,
            updated_at=now,
        )

    @classmethod
    def register_pending(
        cls,
        *,
        id: UUID,
        name: str,
        email: Email | str,
        now: datetime,
        phone: Phone | str | None = None,
    ) -> Member:
        """아직 소셜 로그인을 안 한 계정을 관리자가 미리 세운다.

        `oauth_subject` 를 `pending:<정규화된 이메일>` 로 표시해 인증 전임을 나타낸다. 그 규약을
        엔티티가 쥐는 이유는, 흩어지면 정규화 시점이 갈리기 때문이다 — 실제로 어댑터 6곳이
        각자 f-string 을 만들면서 원문·strip().lower()·이미 정규화된 값을 섞어 쓰고 있었다.
        """
        normalized = Email.model_validate(email)
        return cls(
            id=id,
            name=name,
            oauth_provider=OauthProvider.GOOGLE,
            oauth_subject=cls.pending_subject_for(normalized),
            email=normalized,
            phone=phone,
            created_at=now,
            updated_at=now,
        )

    @staticmethod
    def pending_subject_for(email: Email | str) -> str:
        """이메일로부터 pending 계정의 oauth_subject 를 만든다(규약의 단일 소유자)."""
        return f"{PENDING_SUBJECT_PREFIX}{Email.model_validate(email).value}"

    def is_oauth_pending(self) -> bool:
        """아직 소셜 로그인을 마치지 않은 계정인가."""
        return self.oauth_subject.startswith(PENDING_SUBJECT_PREFIX)

    def change_profile(
        self,
        *,
        now: datetime,
        name: str | None = None,
        email: Email | str | None = None,
        phone: Phone | str | None = None,
    ) -> None:
        if self.status is MemberStatus.WITHDRAWN:
            raise AppException(MemberErrorCode.MEMBER_STATUS_TRANSITION_FORBIDDEN)

        requested = {
            "name": name,
            "email": Email.model_validate(email) if email is not None else None,
            "phone": Phone.model_validate(phone) if phone is not None else None,
        }
        changed = {
            field: value
            for field, value in requested.items()
            if value is not None and value != getattr(self, field)
        }
        if not changed:
            raise AppException(MemberErrorCode.DASHBOARD_INVALID_USER_PAYLOAD)

        for field, value in changed.items():
            setattr(self, field, value)
        # pending 계정의 subject 는 이메일에서 파생된 값이라 함께 움직여야 한다.
        # 인증을 마친 계정의 subject 는 provider 가 정한 고유 id 라 건드리지 않는다.
        if "email" in changed and self.is_oauth_pending() and self.email is not None:
            self.oauth_subject = self.pending_subject_for(self.email)
        self.updated_at = now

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

    def withdraw(self, *, now: datetime) -> None:
        self._transition_to(MemberStatus.WITHDRAWN, now=now)
        self.withdrawn_at = now

    def _transition_to(self, target: MemberStatus, *, now: datetime) -> None:
        # 탈퇴는 종착역이고, 같은 상태로 다시 가는 것은 전이가 아니다.
        if self.status is MemberStatus.WITHDRAWN or target is self.status:
            raise AppException(MemberErrorCode.MEMBER_STATUS_TRANSITION_FORBIDDEN)
        self.status = target
        self.updated_at = now

    def is_withdrawn(self) -> bool:
        return self.withdrawn_at is not None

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

    value: str

    @model_validator(mode="before")
    @classmethod
    def _accept_plain_string(cls, data):
        return {"value": data} if isinstance(data, str) else data

    @field_validator("value")
    @classmethod
    def _normalize(cls, value: str) -> str:
        normalized = value.strip().lower()
        local, sep, domain = normalized.partition("@")
        if not sep or not local or not domain:
            raise ValueError("이메일은 '@' 앞뒤에 값이 있어야 한다")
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
    ACTIVE = "active"        # 기본값. 회원이 정상적으로 이용 가능한 상태.
    SUSPENDED = "suspended"  # 운영자가 정지시킨 상태. 로그인은 되지만 서비스 이용이 제한된다.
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
