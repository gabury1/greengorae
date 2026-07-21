# ══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Common · 크로스커팅 (로깅 상관관계 인프라)   [폴더: logging]
# 왜 이 레이어인가: 요청 하나가 만들어내는 모든 로그를 같은 request_id로 묶기 위한
#   상관관계(correlation) 배선이다. contextvar로 요청 스코프 id를 심고(get_request_id),
#   Starlette 미들웨어로 매 요청마다 id를 생성/전파한다. 특정 유스케이스의 규칙이 아니라
#   모든 요청·모든 레이어의 로그를 횡단하는 관측성 관심사라 Common이다.
# 의존 규칙: 크로스커팅이라 어느 레이어에도 속박되지 않지만, 도메인/애플리케이션 로직을
#   import 하지 않고 순수 인프라(프레임워크·표준 라이브러리)에만 의존해야 한다(역참조 금지).
# 경계 점검: ✅ import는 stdlib(uuid/contextvars)와 Starlette뿐 — core.{domain,application,ports}를
#   전혀 건드리지 않는다. 방향은 인프라→인프라로 닫혀 있고 안쪽 레이어로의 역의존 없음.
#   (Starlette 직접 의존은 이 파일이 driving측 미들웨어이자 로깅 배선이라 정당하다.)
# ═══════════════════════════════════════════════════════
"""요청 단위 로그 상관관계(request_id) 배선.

목적: 한 HTTP 요청이 처리되는 동안 발생한 모든 로그가 동일한 request_id를
      갖도록 요청 스코프 식별자를 심고 전파한다.
핵심 책임:
  - request_id_var: 요청별 id를 담는 contextvar(로그 formatter가 읽어 envelope에 병합).
  - get_request_id(): 현재 컨텍스트의 id 조회(요청 밖이면 None).
  - RequestIdMiddleware: 요청마다 id 생성/존중 → contextvar 세팅 → 응답 헤더 반환.
주요 협력자: Starlette 미들웨어 스택(구동측), 로깅 formatter(이 contextvar를 소비하는 쪽).
            도메인·애플리케이션 코드와는 직접 협력하지 않는다.
"""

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
