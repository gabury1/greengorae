"""common · Envelope — 성공 응답의 공통 겉껍데기."""

from typing import Any

from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse


def success(data: Any = None) -> JSONResponse:
    """payload 를 성공 봉투에 담아 200 응답으로 낸다.

    `jsonable_encoder` 로 한 번 낮추는 것이 필수다. `JSONResponse` 는 내부적으로 `json.dumps`
    만 돌려 UUID·datetime·Decimal 을 직렬화하지 못한다 — `model_dump()` 만으로 넘겼을 때
    모델 필드의 UUID 가 파이썬 객체로 남아 렌더링에서 `TypeError` 로 500 이 난 적이 있다.

    Args:
        data: 봉투에 담을 값. Pydantic 모델·dict·list·스칼라 아무거나 되고, 재귀 순회로
            JSON 안전 타입까지 낮춰진다. 생략하면 `data` 가 `null` 이다.
    Returns:
        `{"status": 200, "data": ..., "message": null}` 을 실은 `JSONResponse`.
        `message` 는 성공 봉투에서 항상 `null` 이다.
    """
    return JSONResponse({"status": 200, "data": jsonable_encoder(data), "message": None})
