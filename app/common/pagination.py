"""application · Helper — 커서 페이지네이션 토큰을 만들고 되돌린다.

여러 조회 흐름이 같은 방식으로 "이 지점 다음부터"를 주고받게, 마지막으로 보여준 항목의
정렬 키를 불투명한 문자열로 왕복시킨다. 어떤 키로 정렬할지·어긋난 토큰에 어떤 코드를 낼지는
쓰는 쪽이 `CursorCodec` 값으로 정하고, 여기는 그 규격대로 싣고 검증하는 일만 진다.

- 정렬 키를 엮어 문자열로, 문자열을 풀어 정렬 키로 옮긴다. 소유한 판정 기준이 없다.
- 규격을 값으로 묶는 이유는 **인코드와 디코드가 같은 키 집합을 쓴다는 것을 구조로 보장**하기
  위해서다. 자유 함수면 두 호출부가 각자 `fields` 를 적게 되고, 한쪽만 늘어나는 날 토큰은
  만들어지는데 안 읽힌다 — 그 어긋남은 런타임에만 드러난다.
- 부작용이 없다. 시계·시크릿·저장소를 안 만져 포트를 받지 않는다.
- NOTE **토큰 형식이 계약이다.** 클라이언트가 받은 토큰을 그대로 되돌려주므로 형식을 바꾸면
  배포 순간 진행 중인 페이지 세션이 깨진다(모바일 앱이 이 토큰으로 무한 스크롤한다).
  바꾸려면 옛 형식을 한동안 함께 받아 줘야 한다.
- NOTE **서명이 없어 클라이언트가 위조할 수 있다.** 그래도 되는 이유는 담긴 것이 정렬 위치뿐이라
  위조해 봐야 제 매장 안에서 다른 지점부터 읽는 것이 전부라서다(매장 경계는 세션이 건다).
  **권한·식별자를 담기 시작하면 그 전제가 깨진다.** HMAC 을 붙이는 날에는 시크릿을 쥐게 되므로
  이 자리가 아니라 포트 뒤로 옮긴다.
"""

from __future__ import annotations

import base64
import json
from datetime import datetime
from dataclasses import dataclass

from app.common.error import AppException
from app.common.error.error_code import BaseErrorCode


@dataclass(frozen=True)
class CursorCodec:
    # 순서가 계약이다 — SQL 의 ORDER BY·keyset 비교와 같은 순서로 적는다.
    # 값은 전부 문자열이다. 시각은 ISO 문자열로 넣고 `datetime` 으로 되돌리는 것은
    # 호출부 몫이다 — 어떤 필드가 시각인지는 이 모듈이 알 바가 아니다.
    fields: tuple[str, ...]
    # 토큰이 손상·위조·모양 불일치일 때 낼 도메인 에러 코드. 400 자리다.
    invalid: BaseErrorCode
    # `fields` 중 **시각**인 것. `decode_key` 가 이 자리만 `datetime` 으로 되돌린다.
    # 코덱이 스스로 정하지 않고 **받는다** — `fields`·`invalid` 와 같은 자리다. 이것이
    # 규격 밖에 있으면 호출부마다 같은 파싱을 손으로 적게 되고, 한 곳만 느슨해지는 날이 온다.
    temporal: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        # 규격이 스스로 어긋난 것은 클라이언트 입력이 아니라 우리 코드가 틀린 것이라
        # `AppException` 이 아니라 `ValueError` 다 — 400 으로 내보내면 그 사실이 숨는다.
        unknown = set(self.temporal) - set(self.fields)
        if unknown:
            raise ValueError(f"temporal 이 fields 밖이다 — {sorted(unknown)}")

    def encode(self, **values: str) -> str:
        """정렬 키 한 벌을 불투명 토큰으로 싣는다.

        Args:
            **values: `fields` 와 **정확히 같은 키 집합**. 값은 전부 문자열이어야 한다.
        Returns:
            base64url 문자열. 패딩(`=`)을 떼어 URL·쿼리에 그대로 실을 수 있다.
        Raises:
            ValueError: 키 집합이 `fields` 와 다르면. **도메인 에러가 아니라 프로그래밍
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
        """토큰을 정렬 키로 되돌린다. 손상·위조·모양 불일치는 전부 `invalid` 로 승격한다.

        **타입까지 본다.** JSON 은 `{"source_id": 123}` 도 허용하는데, 그 값이 SQL 바인딩이나
        비교에 들어가면 500 이 난다. 검증이 호출부마다 흩어지면 한 곳만 느슨해지는 날이 오므로
        여기서 한 번에 막는다.

        Args:
            token: `encode` 가 낸 문자열. 클라이언트가 그대로 돌려준 값이라 신뢰하지 않는다.
        Returns:
            `fields` 의 키만 담은 문자열 사전. `fields` 에 없는 키는 조용히 버린다 —
            토큰에 옛 필드가 남아 있어도 새 코드가 안 깨지게.
        Raises:
            AppException: `invalid` 코드로. base64·JSON 이 깨졌거나, 실린 것이 사전이 아니거나,
                `fields` 중 하나라도 문자열이 아닐 때. 400 을 기대하는 자리다.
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

    def decode_key(self, token: str) -> tuple:
        """토큰을 **정렬 키 튜플**로 되돌린다 — `fields` 순서 그대로.

        `temporal` 에 든 필드는 `datetime` 으로 옮긴다. 그 순서가 곧 어댑터의 keyset 비교
        순서이므로, 받는 쪽은 풀어 쓰기만 하면 된다:

            after = RECENT_EVENTS_CURSOR.decode_key(cursor)

        Raises:
            AppException: `invalid` 코드로. `decode` 가 잡는 것들에 더해, `temporal` 필드가
                시각으로 안 읽히면 여기서 걸린다.
        """
        values = self.decode(token)
        key = []
        for field in self.fields:
            value = values[field]
            if field in self.temporal:
                try:
                    value = datetime.fromisoformat(value)
                except ValueError:
                    raise AppException(self.invalid)
            key.append(value)
        return tuple(key)
