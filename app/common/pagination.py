"""커서 페이지네이션 토큰 — 정렬 키를 불투명 문자열로 왕복시킨다.

**왜 커서인가.** `offset` 은 "앞에서 N개 건너뛰어" 라서 그 사이 새 행이 들어오면 전부
한 칸씩 밀린다 — 다음 페이지에서 직전 항목을 다시 보거나 하나를 건너뛴다. 커서는
"이 지점 다음부터" 라 지점이 안 움직인다. 그래서 토큰에 담는 것은 **마지막으로 보여준
항목의 정렬 키**다.

  · `limit` 은 토큰에 안 넣는다 — 페이지 크기는 클라이언트가 매 요청에 정한다.
    토큰에 박으면 첫 요청의 크기로 굳는다.
  · `offset` 도 안 넣는다 — 그건 offset 을 base64 로 감싼 것일 뿐이라 밀림이 그대로 온다.

**규격은 엔드포인트마다 다르다.** 정렬 키가 다르고(최근 이벤트는
`(created_at, source_type, source_id)`, 로그류는 `(created_at, id)` 꼴) 실패 시 낼 에러 코드도
다르다(그게 wire 계약이라 통일하면 그것도 깨진다). 그래서 이 모듈이 공개하는 것은 함수가
아니라 **`CursorCodec` — 그 규격을 한 자리에 묶은 값**이다.

    RECENT_EVENTS_CURSOR = CursorCodec(
        fields=("created_at", "source_type", "source_id"),
        invalid=MobileErrorCode.INVALID_MOBILE_RECENT_EVENTS_CURSOR,
    )

규격을 값으로 두는 이유는 **인코드와 디코드가 같은 키 집합을 쓴다는 것을 구조로 보장**하기
위해서다. 자유 함수로 두면 두 호출부가 각자 `fields` 를 적게 되고, 한쪽만 늘어나는 날
토큰은 만들어지는데 안 읽히거나 그 반대가 된다 — 그 어긋남은 런타임에만 드러난다.

⚠️ **주입 대상이 아니다.** 시계·시크릿·저장소를 안 만지는 순수 변환이라
`domain/services/member/invite_code.hash_invite_code` 와 같은 자리다 — 그쪽도 유즈케이스가
`import` 해서 쓴다. 이 레포가 생성자로 주입하는 것은 **밖을 만지거나 비결정적인 것**뿐이다
(저장소 · `UnitOfWork` · `TokenIssuer` · `clock` · `token_id_factory`).

⚠️ **만료 조건**: 커서에 **서명(HMAC)** 을 붙이는 날 시크릿을 쥐게 된다 — 그때는 순수 변환이
아니므로 포트 뒤로 옮겨라. 지금 토큰은 서명이 없다. 즉 **클라이언트가 위조할 수 있다**
(base64 는 암호가 아니다). 그래도 되는 이유는 이 토큰이 정렬 위치일 뿐이고 위조해 봐야 자기
매장 안에서 다른 지점부터 읽는 것이 전부라서다 — 매장 경계는 세션이 따로 건다.
**토큰에 권한·식별자를 담기 시작하면 그 전제가 깨진다.**

⚠️ **토큰 형식은 계약이다.** 클라이언트가 받은 토큰을 그대로 되돌려주므로, 형식을 바꾸면
배포 순간 진행 중인 페이지 세션이 깨진다(모바일 앱이 이 토큰으로 무한 스크롤한다).
base64url + 패딩 제거는 URL·쿼리에 그대로 싣기 위한 것이고, 바꾸려면 옛 형식을 한동안 함께
받아 줘야 한다.
"""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass

from app.common.error import AppException
from app.common.error.error_code import BaseErrorCode


@dataclass(frozen=True)
class CursorCodec:
    """한 엔드포인트의 커서 규격 — 정렬 키 이름과 실패 코드를 묶는다.

    Attributes:
        fields: 토큰이 나르는 정렬 키 이름들. **순서가 계약이다** — SQL 의
            `ORDER BY` · keyset 비교와 같은 순서로 적어라. 값은 전부 문자열이다
            (시각은 ISO 문자열로 넣고, `datetime` 으로 되돌리는 것은 호출부 몫이다 —
            어떤 필드가 시각인지는 이 모듈이 알 바가 아니다).
        invalid: 토큰이 손상·위조·모양 불일치일 때 낼 도메인 에러 코드. 400 자리다.
    """

    fields: tuple[str, ...]
    invalid: BaseErrorCode

    def encode(self, **values: str) -> str:
        """정렬 키를 불투명 토큰으로 만든다.

        Raises:
            ValueError: `fields` 와 키가 안 맞으면. **이건 도메인 에러가 아니라 프로그래밍
                오류**라 `AppException` 으로 안 감싼다 — 클라이언트 입력이 아니라 우리 코드가
                틀린 것이고, 400 으로 내보내면 그 사실이 숨는다.
        """
        if set(values) != set(self.fields):
            raise ValueError(f"커서 규격과 다르다 — 기대 {sorted(self.fields)}, 받음 {sorted(values)}")
        # `sort_keys` — dict 순서가 달라도 같은 위치면 같은 토큰이어야 한다. 안 그러면 같은
        # 지점에 토큰이 여럿 생겨 로그·캐시에서 같은 것으로 안 보인다.
        raw = json.dumps(values, separators=(",", ":"), sort_keys=True).encode()
        return base64.urlsafe_b64encode(raw).decode().rstrip("=")

    def decode(self, token: str) -> dict[str, str]:
        """토큰을 되돌린다. 손상·위조·모양 불일치는 전부 `invalid` 로 승격한다.

        ⚠️ **타입까지 본다.** JSON 은 `{"source_id": 123}` 도 허용하는데, 그 값이 SQL
        바인딩이나 비교에 들어가면 `TypeError` 로 500 이 난다. 클라이언트가 되돌려주는
        값이라 신뢰할 수 없으므로 여기서 막는다 — 그 검증이 호출부마다 흩어지면 한 곳만
        느슨해지는 날이 온다.

        `fields` 에 없는 키는 조용히 버린다 — 토큰에 옛 필드가 남아 있어도 새 코드가 안 깨지게.

        Raises:
            AppException: `invalid` 코드로. 400 을 기대하는 자리다.
        """
        try:
            # 인코딩 때 떼어낸 패딩을 길이에 맞춰 복원한 뒤 역디코딩.
            padded = token + ("=" * (-len(token) % 4))
            payload = json.loads(base64.urlsafe_b64decode(padded.encode()).decode())
        except (ValueError, TypeError, json.JSONDecodeError):
            raise AppException(self.invalid)
        # dict 가 아닌 JSON(배열·숫자·문자열)도 여기서 걸린다 — 그냥 두면 아래 `.get` 이
        # AttributeError 를 내고 400 이어야 할 자리가 500 이 된다. `"W10"` 이 실제로 `[]` 다.
        if not isinstance(payload, dict):
            raise AppException(self.invalid)
        if not all(isinstance(payload.get(field), str) for field in self.fields):
            raise AppException(self.invalid)
        return {field: payload[field] for field in self.fields}
