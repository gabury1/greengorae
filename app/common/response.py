"""common · Envelope — 성공 응답의 공통 겉껍데기.

모든 인바운드 라우터가 같은 모양(`{status, data, message}`)으로 200 을 내보내도록 응답
포장을 한 자리에 모은다. 채널마다 봉투를 따로 두면 응답 규격을 바꿀 때 일부만 고쳐져 채널별로
모양이 갈리는데, 이 봉투는 채널을 모르므로 갈릴 근거가 없다.

- 감싸는 안쪽 타입을 고정하지 않는다 — 무엇을 담을지는 감싸는 라우터가 정한다.
- 겉 필드 셋(`status`·`data`·`message`)은 클라이언트가 응답을 푸는 키라 계약이다. 바꾸면
  소비자가 깨진다.
- 실패 봉투는 여기가 아니라 `error/error_handler.py` 의 `_error_body` 다. 두 봉투의 겉 필드가
  서로 다르다.
- inbound 어댑터 전용. 도메인·애플리케이션이 import 하면 표현 관심사가 안쪽으로 샌다.
"""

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
