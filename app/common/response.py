# ══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Common · 크로스커팅   [폴더: app/common/]
# 왜 이 레이어인가: 특정 유스케이스·도메인에 매이지 않고 "모든 HTTP 응답을 동일한
#   envelope({status,data,message})로 감싼다"는 표현 규약만 제공한다. 비즈니스 규칙도
#   조율도 없고, 여러 inbound 어댑터(라우터)가 공통으로 끌어 쓰는 응답 직렬화 헬퍼일 뿐이다.
#   → 레이어를 횡단하는 프레젠테이션 관심사이므로 크로스커팅이 맞다.
# 의존 규칙: 크로스커팅은 특정 안쪽 레이어에 의존을 강제받지 않지만, 도메인/애플리케이션이
#   여기를 import하면 안 된다(응답 포맷은 바깥 표현 관심사 → 안쪽으로 새어들면 프레임워크 오염).
# 경계 점검: ✅ fastapi(표현 계층 프레임워크)에만 의존하고 domain/application/ports를 전혀 참조하지
#   않는다. 사용 방향도 inbound 어댑터 → 이 헬퍼(바깥→표현)로만 흘러 의존 화살표를 어기지 않는다.
# ═══════════════════════════════════════════════════════
"""성공 HTTP 응답 envelope 헬퍼.

목적: 모든 인바운드 라우터가 동일한 형태({status, data, message})로 200 응답을
내보내도록 응답 직렬화를 한 곳에 모은다.
핵심책임: 임의의 payload(Pydantic 모델/dict/list/스칼라)를 JSON 안전 타입으로 변환해
JSONResponse로 포장.
주요 협력자: fastapi.responses.JSONResponse(전송), fastapi.encoders.jsonable_encoder(변환).
도메인/포트/유스케이스와는 무관 — 순수 표현 계층 유틸.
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
