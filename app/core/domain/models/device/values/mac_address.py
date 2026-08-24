"""domain · Vo — 기기 MAC 주소.

하드웨어가 들고 나오는 식별자. 기기 대장(`devices.mac_address`)의 **자연키 PK** 이고,
배치 줄(`hubs.mac_address`·`nodes.mac_address`)이 같은 값을 FK 로 참조한다. 표기가 한 글자만
흔들려도 같은 기기가 두 줄로 갈리거나 FK 가 안 붙는다 — 그 표기를 한 자리에 못박는 것이 이 값의
존재 이유다.

허브·노드·대장이 함께 쓰는 값이라 어느 한 엔티티 파일에 품히지 않고 자기 파일을 갖는다
(Vo 부품 §1 — "혼자 흘러다니는 값만 자기 파일을 갖는다").
"""

import re
from typing import ClassVar

from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from app.common.mac import canonical_mac


class MacAddress(BaseModel):
    """canonical 표기('AA:BB:CC:DD:EE:FF')임이 보장된 MAC 한 개.

    **정규화와 거부를 나눠 진다.**

    - 정규화는 `app.common.mac.canonical_mac` 이 진다. 콜론 유무·대소문자가 섞여 들어오는
      펌웨어 표기(`aabbccddeeff` · `aa:bb:cc:dd:ee:ff`)를 서버 표기로 접는 규칙의 정본이
      거기 하나 있고, 그 규칙을 여기서 다시 쓰면 두 벌이 된다.
    - **거부는 이 값이 진다.** `canonical_mac` 은 검증기가 아니다 — 형식이 안 맞으면 예외 없이
      **원본을 그대로 돌려준다**(MAC 아닌 식별자를 오변환에서 지키려는 의도적 가드). 대장의 PK 가
      그 가드를 그대로 물려받으면 `"hello"` 가 기본키로 저장된다. 그래서 접은 결과가 canonical
      형식인지 여기서 다시 재고, 아니면 `ValueError` 를 던진다.

    불변식은 형식 하나 — 대문자 16진 6옥텟을 콜론으로 이은 17자. 조여도 저장된 값의 복원이
    안 터진다: 2026-08-09 실측으로 `hubs`·`nodes` 27행이 **전부** 이 모양이었다.
    """

    model_config = ConfigDict(frozen=True)

    # 정규화 규칙의 사본이 아니라 **결과를 받아들이는 규칙**이다. `mac.py` 의 정규식들은
    # "무엇을 MAC 로 인식할까"(대소문자·콜론 무관)를 정하고, 이쪽은 "접힌 결과가 맞나"만 본다.
    # 그래서 대문자만 받는다 — 소문자가 남아 있으면 접히지 않았다는 뜻이다.
    _PATTERN: ClassVar[re.Pattern] = re.compile(r"^([0-9A-F]{2}:){5}[0-9A-F]{2}$")

    value: str

    @model_validator(mode="before")
    @classmethod
    def _accept_plain_string(cls, data):
        return {"value": data} if isinstance(data, str) else data

    @field_validator("value")
    @classmethod
    def _normalize(cls, value: str) -> str:
        canonical = canonical_mac(value.strip())
        if not MacAddress._PATTERN.match(canonical):
            raise ValueError("MAC 주소는 'AA:BB:CC:DD:EE:FF' 형식이어야 한다")
        return canonical
