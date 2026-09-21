"""domain · Enum — 에어컨 IR 프로토콜."""

from enum import StrEnum


class AirconProtocol(StrEnum):
    """에어컨 IR 프로토콜. **이름과 `decode_type` 숫자를 함께 든다.**"""

    def __new__(cls, value: str, decode_type: int) -> "AirconProtocol":
        member = str.__new__(cls, value)
        member._value_ = value
        member.decode_type = decode_type
        return member

    decode_type: int

    TCL112AC = ("TCL112AC", 57)
    SAMSUNG_AC = ("SAMSUNG_AC", 46)
    LG = ("LG", 10)
    LG2 = ("LG2", 51)
    DAIKIN = ("DAIKIN", 16)
    COOLIX = ("COOLIX", 15)
    HAIER_AC = ("HAIER_AC", 38)
    MITSUBISHI_AC = ("MITSUBISHI_AC", 20)
    GREE = ("GREE", 24)

    @classmethod
    def supports(cls, protocol: str) -> bool:
        """우리가 다룰 수 있는 프로토콜인가. 목록 밖 값을 받아도 터지지 않는다."""
        return protocol in cls._value2member_map_
