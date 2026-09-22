"""요청 단위 로그 상관관계(request_id) 배선."""

import uuid
from contextvars import ContextVar

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.types import ASGIApp

# 요청별 request_id를 담는 contextvar. 동일 요청 처리 중 발생한 모든 로그가
# 같은 id를 갖도록 formatter가 여기서 값을 읽어 envelope에 병합한다.
request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)


def get_request_id() -> str | None:
    """현재 컨텍스트의 request_id. 요청 밖(백그라운드 task 등)이면 None."""
    return request_id_var.get()


class RequestIdMiddleware(BaseHTTPMiddleware):
    """요청마다 uuid4 request_id를 생성해 contextvar에 세팅하고 응답 헤더로도 반환.

    이미 상류(게이트웨이 등)에서 X-Request-ID를 붙였으면 그 값을 존중한다.
    """

    def __init__(self, app: ASGIApp, header_name: str = "X-Request-ID") -> None:
        super().__init__(app)
        self.header_name = header_name

    async def dispatch(self, request: Request, call_next):
        # 상류가 이미 부여한 id가 있으면 재사용해 게이트웨이~서버 로그를 이어 붙인다.
        # 없을 때만 새로 발급(req- 접두사로 자체 발급분임을 식별 가능).
        incoming = request.headers.get(self.header_name)
        request_id = incoming or f"req-{uuid.uuid4().hex}"
        token = request_id_var.set(request_id)
        try:
            response = await call_next(request)
        finally:
            # finally에서 reset: 예외로 빠져나가도 contextvar를 원상복구해
            # 재사용되는 워커/이벤트루프에 id가 누수되지 않게 한다.
            request_id_var.reset(token)
        response.headers[self.header_name] = request_id
        return response
