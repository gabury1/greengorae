"""domain · Enum — 에어컨 IR 프로토콜.

우리가 IR 로 다룰 수 있는 에어컨 방언의 목록. `aircons.protocol` 컬럼이 담는 값의 정본이고,
각 항목이 **이름과 펌웨어가 소비하는 숫자를 함께** 든다.

- 값 문자열은 사람이 읽고 저장 컬럼에 들어가는 이름이다.
- `decode_type` 은 허브 펌웨어(`handleSetProtocol`)가 payload 로 받는 IRremoteESP8266
  `decode_type_t` 숫자다. 이름과 늘 같이 다니므로 dict 를 따로 두지 않고 멤버가 든다 —
  목록을 따로 들면 이름만 늘리고 숫자를 빼먹는 사고가 난다.
- **저장된 값이 이 목록보다 넓다.** 프로덕션에 목록 밖 값이 실재한다
  (`aircons.protocol = 'TCL112AC123231312123'`, 2026-07-30 실측). 그래서 `Aircon.protocol`
  필드 타입은 이 어휘가 아니라 `str` 이고, 검사는 쓰기 경로(`Aircon.ensure_protocol`)에서만
  건다. 필드를 조이면 그 행의 조회가 통째로 터진다(Vo.md §7 — 규칙을 조이기 전에 저장된
  값을 확인한다). 그 값을 정리하면 필드도 조일 수 있다.
- 문자열 하위형이라 `protocol == "TCL112AC"` 같은 비교·직렬화가 그대로 성립한다.
"""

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
