# ══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Common · 크로스커팅   [폴더: logging]
# 왜 이 레이어인가: 특정 유스케이스나 도메인 규칙이 아니라, 프로세스 전체가 공유하는
#   관측(로깅) 인프라를 조립·배선한다. 루트 로거에 stdout/Loki 핸들러를 부착하고
#   QueueListener 수명주기 핸들(LoggingHandle)을 만들어 main lifespan에 넘긴다.
#   모든 레이어의 로그가 이 배선을 타고 나가므로 어느 안/밖에도 속하지 않는 횡단 관심사.
# 의존 규칙: 크로스커팅은 어느 레이어에서도 쓰일 수 있으나, 스스로는 도메인/유스케이스를
#   import 하지 않아야 한다(설정·인프라 어댑터 수준에 머문다). 역방향으로 안쪽을 끌어오면 안 됨.
# 경계 점검: ✅ import는 표준 logging + app.common.config(Settings, 크로스커팅 설정) +
#   같은 common/logging 하위(formatter, loki 배선)뿐. core/domain·application·adapters를
#   전혀 참조하지 않아 횡단 유틸로서 경계를 지킨다.
# ═══════════════════════════════════════════════════════
"""애플리케이션 로깅 부트스트랩.

목적: 루트 로거를 한 곳에서 구성해 프로세스 전역 관측성을 확보한다.
핵심 책임:
  - stdout JSON 핸들러 부착(항상, docker logs용)
  - 게이팅 통과 시 Loki 원격 핸들러 부착(QueueHandler + 백그라운드 QueueListener)
  - listener/핸들러 수명주기를 LoggingHandle로 캡슐화해 main lifespan에 위임
주요 협력자: Settings(설정), JsonFormatter·parse_loki_labels(포맷/라벨 파싱),
  build_loki_handler(Loki 큐/리스너 조립). 도메인·유스케이스와는 무관.
"""

import logging
import sys
from dataclasses import dataclass, field
from logging import Handler
from logging.handlers import QueueListener

from app.common.config import Settings
from app.common.logging.formatter import JsonFormatter, parse_loki_labels
from app.common.logging.loki import build_loki_handler


@dataclass
class LoggingHandle:
    """setup_logging 반환값. main lifespan이 listener 수명주기를 제어하는 핸들.

    Loki 게이팅으로 listener가 없을 수도 있으므로 start/stop은 no-op 안전하게 동작.
    """

    listeners: list[QueueListener] = field(default_factory=list)
    # stop 시 close()해야 할 핸들러(Loki 세션 정리 등).
    closables: list[Handler] = field(default_factory=list)

    def start(self) -> None:
        # 백그라운드 push 스레드 기동. (핸들러 부착만으로는 push가 돌지 않음)
        # 멱등하게 — 이미 스레드가 살아있으면 재시작하지 않는다. lifespan 재호출 시
        # QueueListener.start()가 새 스레드를 덮어써 기존 스레드를 leak하는 걸 막고,
        # stop()과 대칭을 이룬다.
        for listener in self.listeners:
            # _thread 존재 = 이미 기동됨. private 속성이지만 표준 QueueListener엔
            # "살아있나"를 묻는 공개 API가 없어 이 방어적 확인이 유일한 멱등 수단.
            if getattr(listener, "_thread", None) is not None:
                continue
            listener.start()

    def stop(self) -> None:
        # graceful stop — 큐에 남은 레코드를 flush한 뒤 스레드 종료.
        # 실패해도 나머지 정리는 계속 진행(재기동 가능성 확보).
        for listener in self.listeners:
            try:
                listener.stop()
            except Exception as e:  # noqa: BLE001
                # 로깅 인프라 정리 중이라 logger로 못 남김 → 직접 stderr.
                print(f"[logging.loki] listener.stop() failed: {e!r}", file=sys.stderr)
        # HTTP 세션 등 핸들러 리소스 해제.
        for handler in self.closables:
            try:
                handler.close()
            except Exception as e:  # noqa: BLE001
                print(f"[logging.loki] handler.close() failed: {e!r}", file=sys.stderr)


def setup_logging(settings: Settings | None = None) -> LoggingHandle:
    """루트 로거에 관측 핸들러를 부착한다.

    - stdout(JsonFormatter): 항상. env 무관 — docker logs용.
    - Loki: loki_url 설정 AND app_env != "local" 일 때만(게이팅).

    타이밍: main.py module-level에서 Settings 인스턴스화보다 먼저 불릴 수 있으므로
    settings를 주입받되, None이면 여기서 자체 인스턴스화한다(pydantic이라 부작용 0).
    main은 line16에서 Settings()를 만들어 넘기고 lifespan에서 그 인스턴스를 재사용한다.

    루트 핸들러를 교체하는 방식이라 기존 logging.getLogger(__name__) 패턴은 그대로 동작한다.
    반환된 LoggingHandle로 QueueListener start/stop을 main이 제어한다.
    """
    if settings is None:
        settings = Settings()

    root = logging.getLogger()

    # basicConfig가 이미 붙였거나 재호출(테스트 등) 시 중복 부착 방지 — 기존 핸들러 제거.
    # list()로 스냅샷을 떠 순회 중 removeHandler로 원본을 수정하는 문제를 피한다.
    for existing in list(root.handlers):
        root.removeHandler(existing)

    # 문자열 log_level을 정수 레벨로 변환. 알 수 없는 값이면 INFO로 안전 폴백.
    level = logging.getLevelNamesMapping().get(settings.log_level.upper(), logging.INFO)
    root.setLevel(level)

    formatter = JsonFormatter(service=settings.service_name, env=settings.app_env)

    # 1) stdout JSON 핸들러 — 항상.
    stdout_handler = logging.StreamHandler(stream=sys.stdout)
    stdout_handler.setFormatter(formatter)
    root.addHandler(stdout_handler)

    handle = LoggingHandle()

    # 2) Loki 핸들러 — 게이팅 통과 시에만 (loki_url 설정 AND env != local).
    #    local에선 원격 push 불필요/불가하므로 stdout만 남기려는 의도적 차단.
    if settings.loki_url and settings.app_env != "local":
        labels = parse_loki_labels(
            service=settings.service_name,
            env=settings.app_env,
            raw=settings.loki_labels,
        )
        queue_handler, listener = build_loki_handler(
            url=settings.loki_url,
            labels=labels,
            formatter=formatter,
        )
        root.addHandler(queue_handler)
        handle.listeners.append(listener)
        # listener.handlers 안의 LokiHandler를 stop 시 close 대상으로 등록.
        for h in listener.handlers:
            handle.closables.append(h)

    return handle
