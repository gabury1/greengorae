"""에러코드 Enum 공통 기반.

목적: 모든 도메인/기능별 에러코드가 상속할 BaseErrorCode를 제공해, 각 멤버가
      (HTTP 상태, 메시지) 한 쌍을 일관된 형태로 갖게 한다.
핵심 책임: Enum 멤버 값에 http_status·message 두 속성을 동시에 부여.
협력자: 표준 라이브러리 enum·http.HTTPStatus만 사용. 도메인/포트/외부 인프라 의존 없음.
        구체 에러코드 Enum들이 이 클래스를 상속해 실제 목록을 채운다.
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
