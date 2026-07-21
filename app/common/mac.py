"""MAC 주소 정규화 유틸.

목적: 서로 다른 MAC 표기 사이의 무손실 변환을 한곳에 모아, 식별자 형식 불일치가
코드 곳곳에 번지지 않게 한다.
핵심책임:
  - canonical_mac: 외부/펌웨어에서 들어온 잡다한 표기 → 서버 canonical('AA:..:FF')
  - topic_hub_id: canonical → 펌웨어 MQTT 토픽용 hub_id('aabbccddeeff')
협력자: 순수 표준 re만 사용(외부 I/O·포트·도메인 의존 없음). 아래 펌웨어 계약이 근거.

실펌웨어 MQTT 계약 근거:
  - hub_id.cpp: hub_id = MAC 콜론 제거 + 소문자  "aabbccddeeff"  → 토픽 tempio/aabbccddeeff/report
  - ble_data.cpp: node_id = BLE MAC 소문자 + 콜론  "aa:bb:cc:dd:ee:ff"

서버 내부·DB에서는 canonical 형식(대문자 + 콜론 "AA:BB:CC:DD:EE:FF")을 사용한다.
"""

import re

_HEX_RE = re.compile(r"^[0-9a-fA-F]{12}$")  # 콜론 없는 12자리 hex
_COLON_HEX_RE = re.compile(r"^([0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}$")  # 콜론 포함 MAC


def canonical_mac(raw: str) -> str:
    """콜론 유무 / 대소문자 무관하게 입력을 받아 'AA:BB:CC:DD:EE:FF' 형식으로 반환.

    12자리 hex(콜론 없음)이거나 17자리 콜론 구분 형식인 경우만 변환한다.
    그 외 비MAC 식별자는 원본 그대로 반환해 보호한다.
    """
    # 콜론을 먼저 벗겨 두 입력 형식(콜론 유/무)을 하나의 12자리 hex 검사로 합류시킨다.
    stripped = raw.replace(":", "")
    if _HEX_RE.match(stripped):
        # MAC로 확정된 경우만 대문자화 + 2자리씩 콜론 삽입해 canonical로 재조립.
        upper = stripped.upper()
        return ":".join(upper[i : i + 2] for i in range(0, 12, 2))
    # 형식 불일치 = MAC가 아닌 식별자로 보고, 훼손 없이 원본 반환(오변환 방지 가드).
    return raw


def topic_hub_id(mac: str) -> str:
    """canonical MAC 'AA:BB:CC:DD:EE:FF' → 펌웨어 토픽 형식 'aabbccddeeff'.

    tempio/{hub_id}/commands 등 MQTT 토픽 구성에 사용한다.
    """
    # 펌웨어 hub_id.cpp 계약과 정확히 일치시키기 위해 콜론 제거 + 소문자.
    return mac.replace(":", "").lower()
