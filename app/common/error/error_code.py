"""common · Exception — 모든 에러코드가 상속하는 뿌리.

각 멤버가 (HTTP 상태, 사용자 메시지) 한 쌍을 같은 모양으로 들도록 값과 속성을 동시에
배선한다. 여기는 실패 목록이 아니라 목록이 지켜야 할 골격이고, 실제 목록은 `errorcode/`
아래 업무 영역별 Enum 들이 채운다.

- 여기 담기는 (상태, 메시지) 쌍이 곧 계약이다 — 상태는 실패의 성격을, 메시지는 사람이 읽을
  말을 진다.
- 멤버 이름도 계약이다. `error_handler.py` 가 enum 멤버 이름을 응답 `code` 에 그대로 실으므로
  어느 카탈로그에서든 개명은 API 변경이고, 소유를 옮기는 것과는 다른 일이다.
- 표준 `enum`·`http.HTTPStatus` 만 쓴다. 프레임워크·인프라 무의존이라 도메인도 이 코드를 실은
  예외를 부담 없이 던진다.
"""

import enum
from http import HTTPStatus


class BaseErrorCode(enum.Enum):
    # __new__ 오버라이드 이유: Enum 멤버의 value를 (status, message) 튜플로 두면서도
    # 튜플 인덱싱 없이 .http_status / .message 로 바로 꺼내 쓰게 하려는 것.
    # object.__new__로 인스턴스만 만들고 _value_·속성을 수동 배선한다(핵심: __init__가 아닌
    # __new__에서 _value_를 세팅해야 Enum이 그 값으로 멤버를 식별·중복검사한다).
    def __new__(cls, http_status: HTTPStatus, message: str):
        obj = object.__new__(cls)
        obj._value_ = (http_status, message)
        obj.http_status = http_status
        obj.message = message
        return obj
