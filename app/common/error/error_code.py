"""common · Exception — 모든 에러코드가 상속하는 뿌리."""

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
