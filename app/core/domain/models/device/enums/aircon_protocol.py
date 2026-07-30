"""에어컨 IR 프로토콜 enum.

협력자: 순수 데이터 값객체와 그에 붙은 도메인 규칙. Application 유스케이스·Outbound 어댑터(리포지토리)와
        인바운드 어댑터(MQTT 수신)가 이 타입을 생성·조회·전달하는 공용 계약으로 소비한다. 방향은 항상 바깥→안.
"""

from enum import StrEnum


class AirconProtocol(StrEnum):
    """에어컨 IR 프로토콜 값객체. **이름과 숫자를 함께 든다.**

    이름은 사람이 읽고 저장 컬럼에 들어가는 값이고, `decode_type` 은 허브 펌웨어
    (`handleSetProtocol`)가 payload 로 실제 소비하는 IRremoteESP8266 `decode_type_t`
    값이다. 둘은 늘 같이 다니므로 dict 를 따로 두지 않고 멤버가 들게 했다 — 목록을
    따로 들면 이름만 늘리고 숫자를 빼먹는 사고가 난다.

    str 하위형이라 `protocol == "TCL112AC"` 같은 기존 비교·직렬화가 무변경으로 성립한다.

    🔴 **`Aircon.protocol` 필드 타입은 이 enum 이 아니라 `str` 이다.** 프로덕션에 목록 밖
    값(`TCL112AC123231312123`)이 실제로 저장돼 있어서, 필드를 조이면 그 행 조회가 통째로
    터진다(Vo.md §7 — 규칙을 조이기 전에 저장된 값을 확인한다). 어휘는 여기 못박되 검사는
    쓰기 경로에서만 건다. 그 쓰레기 행을 정리하면 필드도 조일 수 있다.
    """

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
