"""domain · Entity — 매장 연결 키(초대).

발급된 연결 키 **한 장의 생사**를 추적한다. 키 문자열 자체는 발급 시 한 번만 노출되고 서버는
해시만 붙들며, 이 타입은 그 해시로 찾아낸 뒤의 판정 — 폐기됐는가, 이미 쓰였는가, 만료됐는가 —
을 진다.

- 상태는 한 방향으로만 흐른다: 발급 → 폐기 **또는** 사용. **되살리는 전이는 없다**(그 사실을
  메서드가 없는 것으로 표현한다).
- 폐기는 멱등이지만 **사용은 아니다.** 연결 키는 한 번만 소비된다 — 두 번째 사용 시도는
  거부해야 같은 키로 두 소속이 생기지 않는다.
- **만료 시각 정각은 만료로 친다**(`<=`). `RefreshToken` 과 같은 경계다 — 경계에서 유효하다고
  보면 발급·검증의 시계가 조금만 어긋나도 이미 죽은 키가 통과한다. (2026-07-30 이전에는 `<` 라
  정각이 유효했다. 그때 도메인 서비스에 있던 사본은 2026-08-02 에 걷혔다 — **이 경계의 정본은
  여기 하나뿐이고, 바꾸면 `tests/unit/test_store_invitation_entity.py` 가 잰다.**)
- **"매장×역할당 열린 초대는 하나"는 여기서 지지 않는다.** 여러 행에 걸친 제약이라 한
  인스턴스로 판정할 수 없고, 저장소의 부분 UNIQUE(`uq_store_invitations_open_per_store_role`,
  `WHERE used_at is null and revoked_at is null`)가 지킨다.
- **"이 매장이 초대를 낼 수 있는가"·"이 회원이 초대를 쓸 수 있는가"도 여기가 아니다.**
  둘 다 각자의 어휘가 진다 — 매장은 `StoreStatus.is_connectable`, 회원은
  `Member.is_usable()`. 소비 경로(`RedeemStoreInvitationUsecase.execute`)가 이 셋을
  순서대로 건다 — 여기 셋(한 행) → 매장 상태 → 회원 상태. (2026-08-06 전에는 그 둘을
  감싼 `member_service` 가 도메인 서비스로 한 겹 더 있었는데, 호출부가 각각 하나뿐이라
  코드를 싣는 두 줄만 남기고 걷혔다.)
- `code_hash` 는 들고만 있고 판정하지 않는다. 키 대조는 저장소가 유니크 인덱스로 한다.
- 저장 매핑(`StoreInvitationRow`)과 짝이다. `invite_role` 어휘는
  `ck_store_invitations_invite_role` CheckConstraint 와 같은 목록을 들고 있다.
"""

from __future__ import annotations

import hmac
import re
import secrets
from datetime import datetime, timedelta
from typing import ClassVar, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, field_validator, model_validator
from uuid6 import uuid7

from app.common.error import AppException, MembershipErrorCode
from app.core.domain.models.member.enums.store_role import StoreRole


class InviteCode(BaseModel):
    """domain · Vo — 점주에게 전화로 불러 주는 원본 연결 키.

    **저장되지 않는다.** 발급 응답에 한 번 실리고 버려지며, 서버가 붙드는 것은 이 값의
    대조 형태(`InviteCodeHash`)뿐이다. 그래서 이 타입은 `StoreInvitation` 의 필드가
    아니지만, 초대 없이는 뜻이 없는 값이라 같은 파일에 산다.

    **불변식이 없다 — 정규화만 한다.** 그게 결정이다: 소비 경로(`POST /auth/join-store`)는
    사람이 받아친 아무 문자열이나 받고, 대조에 실패하면 `INVITE_INVALID` 로 접는 것이
    오늘의 계약이다. 여기서 형식(알파벳·길이)을 조이면 같은 요청이 401 이 아니라 400 이
    되고, 그건 리팩터가 조용히 바꿔서는 안 되는 계약이다.

    정규화가 곧 업무 규칙인 이유는 이 값이 **전화로 오가기 때문**이다 — 대소문자와 앞뒤
    공백이 흔들린다. 그 규칙이 발급 쪽과 소비 쪽에 따로 적히면 한쪽만 고치는 순간 발급한
    키로 합류가 안 된다(예외도 로그도 없이 INVITE_INVALID 만 나온다). 접는 자리는
    `hashed()` 하나다 — 필드는 점주에게 보여 줄 원문을 그대로 든다.
    """

    model_config = ConfigDict(frozen=True)

    # Crockford Base32 에서 헷갈리는 문자(I·L·O·U)와 0·1 을 뺀 30자.
    # 아래 정규화(`strip().lower()`)와 **짝이다** — I·O 를 넣으면 정규화로는 못 막는
    # 혼동(1↔I, 0↔O)이 생긴다. 한쪽만 고치면 그 결합이 조용히 깨진다.
    ALPHABET: ClassVar[str] = "ABCDEFGHJKMNPQRSTVWXYZ23456789"
    LENGTH: ClassVar[int] = 8

    value: str

    @model_validator(mode="before")
    @classmethod
    def _accept_plain_string(cls, data):
        return {"value": data} if isinstance(data, str) else data

    @field_validator("value")
    @classmethod
    def _trim(cls, value: str) -> str:
        # 앞뒤 공백만 여기서 뗀다. **소문자화는 이 자리가 아니다** — 이 값은 점주에게
        # 보여 주는 문자열이고 오늘의 계약은 대문자다(`ALPHABET`). 필드에서 접으면
        # 발급 응답의 `connection_key` 가 조용히 소문자로 바뀐다.
        return value.strip()

    @classmethod
    def generate(cls) -> "InviteCode":
        """새 키를 만든다 — 위 알파벳에서 `LENGTH` 자를 고른다."""
        # secrets.choice = CSPRNG. 초대코드는 추측 시 매장 탈취로 이어지므로 random 대신 필수.
        return cls(value="".join(secrets.choice(cls.ALPHABET) for _ in range(cls.LENGTH)))

    def hashed(self, *, secret: str) -> "InviteCodeHash":
        """저장·대조 형태로 옮긴다.

        Args:
            secret: HMAC 키. **도메인이 아니라 설정 소유**라 값을 품지 않고 받는다 —
                소유자는 `Settings.invite_code_hash_secret` 이고 배선은 container 가 진다.
                발급 경로와 소비 경로가 **같은 값**을 받아야 한다.
        """
        # **대소문자를 여기서 접는다.** "같은 키인가"는 대조의 규칙이지 표시의 규칙이
        # 아니다 — 그래서 필드는 원문(대문자)을 들고, 접는 일은 이 한 자리에서만 한다.
        # 결과적으로 `InviteCode("ABC")` 와 `InviteCode("abc")` 는 다른 값이지만 같은
        # 해시를 낸다. 동치를 정하는 것은 해시다.
        normalized = self.value.lower()
        return InviteCodeHash(
            value=hmac.digest(secret.encode("utf-8"), normalized.encode("utf-8"), "sha256").hex()
        )


class InviteCodeHash(BaseModel):
    """domain · Vo — 연결 키의 대조 형태. 저장되는 것은 이쪽뿐이다.

    `store_invitations.code_hash` 의 UNIQUE 가 이 값으로 대조한다.

    **평문과 타입을 가르는 것이 이 Vo 의 존재 이유다.** 둘 다 `str` 이던 시절에는 바꿔
    넣어도 아무도 안 잡았고, 이중 해싱된 값으로 저장되면 증상이 "발급한 키로 합류가 안
    된다" 하나뿐이었다(예외도 로그도 없다).

    **지키는 것은 값이 아니라 자리다.** 해시 자체는 지킬 게 없다 — 저장되고, 새어도
    평문을 못 얻는다. 위험한 쪽은 평문인데 그걸 `InviteCode` 로 감싸는 것만으로는 안
    막힌다: `.value` 한 번이면 다시 `str` 이다. 막으려면 **받는 쪽**이 거절해야 하고,
    `StoreInvitation.code_hash` 가 이 타입으로 선언된 것이 방어의 전부다.

    그래서 짝과 비대칭인 것이 뜻을 갖는다 — `InviteCode` 는 검증이 없고(합류 계약이
    아무 문자열이나 받는다) 이쪽만 조인다. 둘을 하나로 합치자는 안을 검토했고
    (2026-08-05 은수와) 어느 방향으로 합쳐도 하나를 잃어 **둘 다 두기로 했다**:
    평문을 정본으로 두면 이 슬롯이 무방비가 되고, 해시를 정본으로 두면 비밀이 `str` 로
    떠다닌다.

    불변식은 모양 하나 — sha256 을 16진으로 편 64자다. 조여도 복원이 안 터진다:
    2026-08-05 실측으로 저장된 17행이 **전부** 이 모양이었다
    (`SELECT count(*) FILTER (WHERE code_hash ~ '^[0-9a-f]{64}$') FROM store_invitations`).
    """

    model_config = ConfigDict(frozen=True)

    _PATTERN: ClassVar[re.Pattern] = re.compile(r"^[0-9a-f]{64}$")

    value: str

    @model_validator(mode="before")
    @classmethod
    def _accept_plain_string(cls, data):
        return {"value": data} if isinstance(data, str) else data

    @field_validator("value")
    @classmethod
    def _check_shape(cls, value: str) -> str:
        if not InviteCodeHash._PATTERN.match(value):
            raise ValueError("연결 키 해시는 소문자 16진 64자여야 한다")
        return value


class StoreInvitation(BaseModel):
    # 둘 다 pydantic 기본이 off다. 끄면 기본값과 대입이 검증을 건너뛴다.
    model_config = ConfigDict(validate_default=True, validate_assignment=True)

    # 오늘 발급하는 역할은 owner 하나다. **어휘가 두 벌이면 폐기가 자기가 안 낸 초대를
    # 못 찾는다** — 발급과 폐기가 같은 자리(부분 UNIQUE 슬롯)를 겨루기 때문이다. 실제로
    # 2026-08-05 이전에는 발급 유즈케이스와 폐기 유즈케이스에 각각 한 벌씩 있었다.
    ISSUABLE_ROLE: ClassVar[StoreRole] = StoreRole.OWNER

    # 유효 기간. 만료 **판정**(`is_expired`)이 여기 있으므로 만료 **기간**도 여기 둔다.
    # NOTE 언젠가 설정으로 옮긴다(은수 2026-08-05) — 매장·플랜별로 갈릴 값이다. 그때
    # 이 상수는 기본값으로 남고 `Settings` 가 덮는다.
    DEFAULT_TTL: ClassVar[timedelta] = timedelta(days=7)

    id: UUID
    store_id: UUID
    # code_hash: 연결 키의 해시. 원본 키는 발급 시 한 번만 노출되고 저장하지 않는다.
    code_hash: InviteCodeHash
    invite_role: StoreRole
    expires_at: datetime
    # revoked_at / used_at: 둘 다 None 이어야 아직 열린 초대다. 저장소의 부분 UNIQUE 가
    # 이 두 컬럼으로 "매장×역할당 하나"를 강제한다.
    revoked_at: Optional[datetime] = None
    used_at: Optional[datetime] = None
    # created_by_member_id: 누가 발급했는지(감사). 옛 행은 비어 있을 수 있다.
    created_by_member_id: Optional[UUID] = None
    created_at: datetime

    @classmethod
    def issue(
        cls,
        *,
        store_id: UUID,
        code_hash: InviteCodeHash,
        role: StoreRole,
        now: datetime,
        ttl: timedelta | None = None,
        created_by_member_id: UUID | None = None,
    ) -> StoreInvitation:
        """새 연결 키를 발급한다.

        만료 시각을 여기서 산정하는 이유는 판정(`is_expired`)과 같은 자리에 두기 위해서다.
        발급 대상 매장이 초대를 낼 수 있는 상태인지는 여기서 보지 않는다 — 매장 엔티티에 걸친
        판정이라 도메인 서비스가 앞에서 건다.

        식별자는 여기서 만든다 — 내부 PK 다. `code_hash` 는 반대로 받는다: 원본 키를 만들어
        한 번만 노출하는 일이 이 타입 밖(호출자)에서 일어나기 때문이다.

        Args:
            store_id: 이 초대로 합류할 매장.
            code_hash: 연결 키의 해시. 원본은 호출자가 한 번만 노출하고 버린다.
            role: 이 초대로 부여될 역할.
            now: 발급 시각.
            ttl: 유효 기간. 생략하면 `DEFAULT_TTL` 이다 — 오늘 프로덕션 호출부는
                생략한다. 만료 판정을 재는 테스트만 짧은 값을 넘긴다.
            created_by_member_id: 발급자. 시스템 발급이면 비운다.
        Returns:
            열린 상태의 새 초대.
        """
        return cls(
            id=uuid7(),
            store_id=store_id,
            code_hash=code_hash,
            invite_role=role,
            expires_at=now + (ttl if ttl is not None else cls.DEFAULT_TTL),
            created_by_member_id=created_by_member_id,
            created_at=now,
        )

    def is_revoked(self) -> bool:
        """폐기됐는가.

        Returns:
            발급자가 무효화했으면 True.
        """
        return self.revoked_at is not None

    def is_used(self) -> bool:
        """이미 소비됐는가.

        Returns:
            누군가 이 키로 합류했으면 True.
        """
        return self.used_at is not None

    def is_open(self) -> bool:
        """아직 그 (매장, 역할) 자리를 차지하고 있는가 — 폐기도 사용도 안 됐다.

        저장소의 부분 UNIQUE `uq_store_invitations_open_per_store_role` 의 `WHERE`
        절(`used_at is null and revoked_at is null`)과 **같은 질문**이다. 만료는 보지
        않는다 — 만료된 열린 행도 그 인덱스 슬롯을 차지한다.

        `revoke` 의 가드가 이 술어이고, 폐기 유스케이스가 "실제로 몇 건을 닫았나"를 세는
        기준도 이것이다. 한 벌로 두는 이유가 그것이다 — 갈리면 세는 수가 조용히 거짓말한다.

        Returns:
            폐기도 사용도 안 됐으면 True.
        """
        return not self.is_revoked() and not self.is_used()

    def is_expired(self, now: datetime) -> bool:
        """유효 기간이 지났는가.

        만료 시각 정각은 만료로 친다 — 경계에서 유효하다고 보면 발급·검증의 시계가 조금만
        어긋나도 이미 죽은 키가 통과한다. `RefreshToken.is_expired` 와 같은 기준이다.

        Args:
            now: 판정 기준 시각.
        Returns:
            만료됐으면 True.
        """
        return self.expires_at <= now

    def is_usable(self, now: datetime) -> bool:
        """지금 이 키로 합류할 수 있는가.

        셋을 함께 본다 — 하나만 확인하는 경로가 생기면 그 경로만 조용히 느슨해진다.
        매장·회원 쪽 선행조건은 포함하지 않는다(다른 엔티티의 몫).

        Args:
            now: 판정 기준 시각.
        Returns:
            폐기·사용·만료 어느 것도 아니면 True.
        """
        return not self.is_revoked() and not self.is_used() and not self.is_expired(now)

    def ensure_usable(self, *, now: datetime) -> None:
        """쓸 수 없으면 원인을 가려 던진다.

        원인별로 다른 코드를 내보내는 이유는 클라이언트가 안내 문구를 갈라 보여주기 때문이다
        — 하나로 뭉치면 "왜 안 되는지"를 사용자에게 말해줄 수 없다. 판정 순서(폐기 → 사용 →
        만료)는 저장소가 쓰던 순서를 그대로 지킨다.

        Args:
            now: 판정 기준 시각.
        Raises:
            AppException: 폐기됐으면 MembershipErrorCode.INVITE_REVOKED, 이미 쓰였으면
                INVITE_ALREADY_USED, 만료됐으면 INVITE_EXPIRED.
        """
        if self.is_revoked():
            raise AppException(MembershipErrorCode.INVITE_REVOKED)
        if self.is_used():
            raise AppException(MembershipErrorCode.INVITE_ALREADY_USED)
        if self.is_expired(now):
            raise AppException(MembershipErrorCode.INVITE_EXPIRED)

    def revoke(self, *, now: datetime) -> None:
        """이 초대를 폐기한다. **되돌릴 수 없다.**

        열려 있을 때만 찍는다(`is_open`). 갈래가 둘이고 둘 다 조용히 아무것도 안 한다:

          · 이미 폐기됐다 — 멱등. 중복 폐기 요청이 안전하고 최초 폐기 시각이 안 덮인다.
          · **이미 소비됐다** — 종단 상태는 하나다. 이 타입의 첫 문장이 "발급 → 폐기
            **또는** 사용" 이라고 적는데, `revoked_at is None` 만 보면 used+revoked 인 행이
            만들어져 그 문장이 깨진다. 실제 경로가 있다: 폐기 유스케이스가 열린 초대를
            읽고(잠그지 않는다) `update` 의 `FOR UPDATE` 를 잡기까지의 사이에 그 키로
            합류가 커밋되면, 복원되는 엔티티는 **이미 쓰인 행**이다. 구 판본에서는 이
            질문이 조건부 UPDATE 의 `WHERE used_at is null` 이었고, 정본 U 로 접히면서
            판정이 엔티티로 올라온 자리다.
            그 행에 폐기가 찍히면 다음 소비 시도의 에러 코드가
            `INVITE_ALREADY_USED` 에서 `INVITE_REVOKED` 로 바뀐다
            (`ensure_usable` 이 폐기를 먼저 본다) — 소비 유스케이스가 "판정 순서가 곧 에러
            코드 계약" 이라고 못박은 그 계약이 경쟁에서만 어긋난다.

        **거절이 아니라 no-op 인 이유.** 부르는 자리 둘 다 이것을 실패로 볼 근거가 없다.
        폐기 엔드포인트는 구 조건부 UPDATE 가 0행(=200, `revoked_count=0`)이었고,
        재발급은 그 행이 이미 부분 UNIQUE 슬롯을 비운 뒤라 그대로 진행하면 된다. 예외로
        바꾸면 둘 다 경쟁에서만 4xx/5xx 가 된다.

        Args:
            now: 폐기 시각. 열려 있지 않은 초대에는 반영되지 않는다.
        """
        if self.is_open():
            self.revoked_at = now

    def use(self, *, now: datetime) -> None:
        """이 초대를 소비한다. **되돌릴 수 없고 멱등이 아니다.**

        폐기와 달리 두 번째 호출을 거부한다 — 같은 키로 두 소속이 생기면 안 되기 때문이다.
        실제 동시성 방어는 저장소가 행 잠금으로 하고, 여기서는 "이미 쓰인 것을 또 쓰려 한다"를
        판정한다.

        Args:
            now: 소비 시각.
        Raises:
            AppException: 폐기·사용·만료 중 하나면 `ensure_usable` 이 던지는 코드 그대로.
        """
        self.ensure_usable(now=now)
        self.used_at = now
