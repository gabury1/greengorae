"""MAC 주소 정규화 유틸.

실펌웨어 MQTT 계약 근거:
  - hub_id.cpp: hub_id = MAC 콜론 제거 + 소문자  "aabbccddeeff"  → 토픽 tempio/aabbccddeeff/report
  - ble_data.cpp: node_id = BLE MAC 소문자 + 콜론  "aa:bb:cc:dd:ee:ff"

서버 내부·DB에서는 canonical 형식(대문자 + 콜론 "AA:BB:CC:DD:EE:FF")을 사용한다.
"""

import re

_HEX_RE = re.compile(r"^[0-9a-fA-F]{12}$")          # 콜론 없는 12자리 hex
_COLON_HEX_RE = re.compile(r"^([0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}$")  # 콜론 포함 MAC


def canonical_mac(raw: str) -> str:
    """콜론 유무 / 대소문자 무관하게 입력을 받아 'AA:BB:CC:DD:EE:FF' 형식으로 반환.

    12자리 hex(콜론 없음)이거나 17자리 콜론 구분 형식인 경우만 변환한다.
    그 외 비MAC 식별자는 원본 그대로 반환해 보호한다.
    """
    stripped = raw.replace(":", "")
    if _HEX_RE.match(stripped):
        upper = stripped.upper()
        return ":".join(upper[i:i+2] for i in range(0, 12, 2))
    return raw


def topic_hub_id(mac: str) -> str:
    """canonical MAC 'AA:BB:CC:DD:EE:FF' → 펌웨어 토픽 형식 'aabbccddeeff'.

    tempio/{hub_id}/commands 등 MQTT 토픽 구성에 사용한다.
    """
    return mac.replace(":", "").lower()
