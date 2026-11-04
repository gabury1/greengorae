"""캐시 키를 만드는 곳. 키는 프로세스 사이의 계약이라 문자열을 직접 짜지 말고 여기 함수를 부른다.

키는 `gg:` 로 시작한다. 캐시 하나를 여러 용도가 같이 쓰고, 운영 캐시는 DB 번호로 나눌 수 없다.
"""

from app.core.domain.models.device.values.mac_address import MacAddress

SERVICE_PREFIX = "gg"


def command_number_key(hub_mac: str) -> str:
    """허브 하나의 명령 번호 카운터 키. 예: `gg:cmd_id:aabbccddee01`.

    MAC 은 `MacAddress.compact`(콜론 없는 소문자)로 접는다. 표기가 달라도 한 허브는 키 하나다.
    MAC 이 아니면 `ValueError`.
    """
    return f"{SERVICE_PREFIX}:cmd_id:{MacAddress(value=hub_mac).compact}"
