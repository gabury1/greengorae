from typing import Any

from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse


def success(data: Any = None) -> JSONResponse:
    """성공 응답 envelope.

    jsonable_encoder가 Pydantic 모델·dict·list를 재귀 순회하며
    UUID/datetime/Decimal 같은 비-JSON 타입을 문자열/숫자로 변환한다.
    (model_dump()만으로는 모델 필드의 UUID가 파이썬 객체로 남아
    JSONResponse 렌더링에서 TypeError → HTTP 500이 났다.)
    """
    return JSONResponse({"status": 200, "data": jsonable_encoder(data), "message": None})
