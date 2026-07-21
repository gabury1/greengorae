"""성공 HTTP 응답 envelope 헬퍼.

목적: 모든 인바운드 라우터가 동일한 형태({status, data, message})로 200 응답을
내보내도록 응답 직렬화를 한 곳에 모은다.
핵심책임: 임의의 payload(Pydantic 모델/dict/list/스칼라)를 JSON 안전 타입으로 변환해
JSONResponse로 포장.
주요 협력자: fastapi.responses.JSONResponse(전송), fastapi.encoders.jsonable_encoder(변환).
도메인/포트/유스케이스와는 무관 — 순수 표현 계층 유틸.
사용 규칙: inbound 어댑터(라우터) 전용. 도메인/애플리케이션이 이걸 import하면 표현 관심사가
안쪽으로 새어들어 프레임워크 오염이 된다.
"""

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
    # WHY jsonable_encoder 필수: JSONResponse는 내부적으로 json.dumps만 돌려 UUID/datetime을
    # 직렬화하지 못한다. 여기서 미리 안전 타입으로 낮춰야 500을 막는다(위 docstring의 실장애 근거).
    return JSONResponse({"status": 200, "data": jsonable_encoder(data), "message": None})
