"""domain · Vo — 기기 MAC 주소."""

import re
from typing import ClassVar

from pydantic import BaseModel, ConfigDict, field_validator, model_validator


class MacAddress(BaseModel):
    """canonical 표기('AA:BB:CC:DD:EE:FF')임이 보장된 MAC 한 개. MAC 정규화의 정본은 여기 하나다.

    펌웨어는 표기를 섞어 보낸다. 허브 토픽은 콜론 없는 소문자(`aabbccddeeff`, hub_id.cpp),
    노드는 소문자 + 콜론(`aa:bb:cc:dd:ee:ff`, ble_data.cpp)이다. 콜론과 대소문자를 무시하고
    16진 12자리로 읽히면 서버 표기로 접고, 아니면 `ValueError` 를 던진다. 대장의 PK 가 이 값이라
    거르지 못한 문자열이 곧 기본키가 되기 때문이다.

    조여도 저장된 값의 복원이 안 터진다: 2026-08-09 실측으로 `hubs`·`nodes` 27행이 전부 이 모양이었다.
    """

    model_config = ConfigDict(frozen=True)

    _HEX12: ClassVar[re.Pattern] = re.compile(r"^[0-9A-Fa-f]{12}$")

    value: str

    @model_validator(mode="before")
    @classmethod
    def _accept_plain_string(cls, data):
        return {"value": data} if isinstance(data, str) else data

    @field_validator("value")
    @classmethod
    def _normalize(cls, value: str) -> str:
        hex12 = value.strip().replace(":", "")
        if not MacAddress._HEX12.match(hex12):
            raise ValueError("MAC 주소는 'AA:BB:CC:DD:EE:FF' 형식이어야 한다")
        upper = hex12.upper()
        return ":".join(upper[i : i + 2] for i in range(0, 12, 2))

    @property
    def compact(self) -> str:
        """콜론 없는 소문자 12자리('aabbccddeeff'). 펌웨어가 허브를 부르는 모양이라 MQTT 토픽과 캐시 키에 쓴다.

        저장 · 응답에는 실리지 않는다. 실리는 값은 `value` 하나다.
        """
        return self.value.replace(":", "").lower()
