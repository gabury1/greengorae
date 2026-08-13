"""에어컨 `protocol` 에 길이 상한이 있는지 재는 그물.

왜 이것만 빠져 있었나: `name`·`brand`·`model`·`install_location` 은 DTO 가
`Aircon.LENGTH_LIMITS` 를 참조해 상한을 걸었는데 `protocol` 만 아무 제약이 없었다.
저장 컬럼도 `Text` 라 **아무 길이나 들어간다.**

NOTE **화이트리스트와 다른 축이다.** 목록 밖 값을 받는 것은 오늘의 계약이고(백로그 F-15,
   은수 2026-07-31), 그 결정을 여기서 뒤집지 않는다. 무엇이든 받되 **길이만** 막는다.
"""

from decimal import Decimal
import pytest
from pydantic import ValidationError

from app.core.adapters.inbound.dto.dashboard_request import CreateAirconRequest
from app.core.domain.models.device.aircon import Aircon

LIMIT = 50


def _request(protocol: str) -> CreateAirconRequest:
    return CreateAirconRequest(name="홀 에어컨", brand="WINIA", protocol=protocol, rated_kw=Decimal("2.5"))


def test_상한이_엔티티에_있다():
    # 정본은 엔티티다 — DTO 가 리터럴로 다시 적으면 같은 위반이 채널과 도메인에서 갈린다.
    assert Aircon.LENGTH_LIMITS["protocol"][1] == LIMIT


def test_상한을_넘으면_거절한다():
    with pytest.raises(ValidationError):
        _request("A" * (LIMIT + 1))


def test_상한_길이는_통과한다():
    assert _request("A" * LIMIT).protocol == "A" * LIMIT


def test_프로덕션에_실재하는_목록_밖_값은_통과한다():
    """`TCL112AC123231312123`(20자) — 2026-07-30 프로덕션 실측.

    상한을 50 으로 잡은 이유가 이것이다. 이 값이 막히면 그 에어컨을 다시 등록할 수 없다.
    """
    assert _request("TCL112AC123231312123").protocol == "TCL112AC123231312123"


def test_목록_밖_값이어도_길이만_보면_통과한다():
    # 화이트리스트를 여기서 켜지 않는다는 것을 못박는다(F-15).
    assert _request("MADE_UP_PROTOCOL").protocol == "MADE_UP_PROTOCOL"
