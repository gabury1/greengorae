#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Common · 크로스커팅 (로깅 인프라)   [폴더: logging]
# 왜 이 레이어인가: 이 파일은 사업 규칙이나 유스케이스를 하나도 담지 않는다.
#   앱 어디서나 발생하는 로그 레코드를 큐에 실어 백그라운드 스레드에서 Loki(외부 관측 인프라)로
#   push하는 로깅 파이프라인을 '조립·구현'할 뿐이다. 스트림 라벨 체계·큐 drop 정책·graceful
#   shutdown 같은 순수 로깅/운영 관심사만 다룬다 → 모든 레이어를 횡단하는 크로스커팅 관심사.
# 의존 규칙: Common은 어느 레이어에도 속하지 않는 지원 코드. domain/application/adapters의
#   구체 타입을 import하면 안 되고(역방향 결합 유발), 외부 인프라 라이브러리와 같은 common 유틸만 쓴다.
# 경계 점검: ✅ import는 stdlib(logging/queue/time/sys) + 외부 인프라(requests, logging_loki) +
#   같은 common 모듈(app.common.logging.context/formatter)뿐. domain·application·adapters·fastapi를
#   전혀 참조하지 않는다. 로깅 인프라가 사업 코드를 모르는 올바른 방향이라 위반 없음.
#═══════════════════════════════════════════════════════
"""Loki 로그 전송 파이프라인 조립 모듈.

목적: 앱 로그를 논블로킹 큐에 담아 백그라운드 스레드에서 Grafana Loki로 push한다.
핵심 책임:
  - 앱 스레드에서 envelope JSON을 미리 렌더(contextvar/exc_info가 살아있는 시점)해 리스너 유실 방지.
  - 스트림 라벨을 우리 체계(service/level/logger/env/log_group 5종)로 고정.
  - 큐 포화 시 blocking 대신 drop, shutdown 시 hang 대신 bounded 재시도 — 제어 시스템 가용성 최우선.
주요 협력자: python-logging-loki(LokiHandler/Emitter), requests(HTTP), 그리고 같은 common의
  context(get_request_id)·formatter(normalize_log_group/envelope 포맷). 포트/도메인은 쓰지 않는다.
"""

import logging
import sys
import time
from logging.handlers import QueueHandler, QueueListener
from queue import Empty, Full, Queue

import requests
from logging_loki.emitter import LokiEmitterV1
from logging_loki.handlers import LokiHandler

from app.common.logging.context import get_request_id
from app.common.logging.formatter import normalize_log_group

# 큐 최대 길이. 꽉 차면 새 로그는 drop(블로킹 금지) — 제어 루프/응답을 막지 않는게 최우선.
_QUEUE_MAXSIZE = 10000

# Loki push 프로토콜 버전. v1(=/loki/api/v1/push)만 사용.
_LOKI_VERSION = "1"

# Loki HTTP push (connect, read) timeout(초). Loki가 죽어도 리스너 스레드가
# 영구 대기하지 않게 강제 — 이게 없으면 shutdown이 영영 hang(제어 시스템 치명).
_LOKI_TIMEOUT = (3.05, 5.0)

# 앱 스레드에서 완성한 envelope JSON을 record에 실어 나르는 속성명.
_RENDERED_ATTR = "_obs_rendered_line"

# 스트림 라벨로 승격할 record 속성. 저카디널리티라 안전.
#   service/level/logger/env → 기본 태그, log_group → record별 동적.
_LABEL_LOG_GROUP = "log_group"


class _TimeoutSession(requests.Session):
    """모든 요청에 connect+read timeout을 강제하는 세션.

    python-logging-loki emitter가 timeout 없이 session.post()를 호출하므로
    (BLOCKER3) 세션 레벨에서 기본 timeout을 박아 hang을 원천 차단한다.
    """

    def request(self, *args, **kwargs):
        # setdefault라 호출측이 명시 timeout을 줬으면 존중, 없을 때만 강제 주입.
        kwargs.setdefault("timeout", _LOKI_TIMEOUT)
        return super().request(*args, **kwargs)


# Loki 스트림 라벨은 정확히 이 5종. 그 외 키는 emitter에서 전부 걸러낸다.
_STREAM_LABELS = ("service", "level", "logger", "env", _LABEL_LOG_GROUP)


class _TempioLokiEmitter(LokiEmitterV1):
    """스트림 라벨을 우리 체계(§11)로 직접 제어하는 emitter.

    라이브러리 기본 build_tags는 level을 `severity` 키로 하드코딩하고 log_group을
    라벨로 안 올린다(BLOCKER2). 여기서 라벨을 정확히:
        service, level, logger, env, log_group  (5종)
    으로 고정한다. severity 아님.

    log_group은 record에 없어도 항상 발행한다 — normalize_log_group이 미지값·누락을
    system으로 접으므로 일반 로그도 스트림 라벨에 log_group="system"이 반드시 붙는다.
    이래야 {log_group="system"} LogQL 필터가 성립하고, envelope의 log_group과도 일치.
    formatter와 같은 정규화 함수를 공유해 두 값이 항상 동일하다.
    """

    session_class = _TimeoutSession

    def build_tags(self, record: logging.LogRecord) -> dict:
        # self.tags = {service, env}  — parse_loki_labels가 만든 base 라벨(그 외 무시됨).
        base = dict(self.tags)
        tags = {
            "service": base.get("service"),
            "env": base.get("env"),
            "level": record.levelname,  # severity 아님
            "logger": record.name,
            # record에 log_group이 없어도 정규화가 system을 채운다 → 항상 발행.
            _LABEL_LOG_GROUP: normalize_log_group(
                getattr(record, _LABEL_LOG_GROUP, None)
            ),
        }
        # 라벨은 정확히 5종만. base에 섞였을 수 있는 잉여 키를 방어적으로 배제.
        return {k: tags[k] for k in _STREAM_LABELS}


class _TempioLokiHandler(LokiHandler):
    """LokiHandler 서브클래스 — 우리 emitter를 주입하고,
    앱 스레드에서 이미 완성한 envelope JSON을 그대로 push한다.

    format()을 오버라이드해 리스너 스레드에서 formatter를 재실행하지 않는다.
    (재실행하면 contextvar·exc_info가 이미 사라져 request_id/traceback 유실 — BLOCKER1)
    """

    def __init__(self, url: str, tags: dict, formatter: logging.Formatter) -> None:
        super().__init__(url=url, tags=tags, version=_LOKI_VERSION)
        # 라이브러리가 만든 기본 emitter를 우리 것으로 교체.
        self.emitter = _TempioLokiEmitter(url, tags)
        self._fallback_formatter = formatter

    def format(self, record: logging.LogRecord) -> str:
        # prepare()가 앱 스레드에서 미리 완성해 실어둔 JSON 라인을 그대로 사용.
        line = getattr(record, _RENDERED_ATTR, None)
        if line is not None:
            return line
        # 혹시 우리 QueueHandler를 안 거친 record면 폴백으로 직접 포맷.
        return self._fallback_formatter.format(record)

    def close(self) -> None:
        # python-logging-loki 0.3.1 LokiHandler.close()는 emitter의 HTTP session을
        # 닫지 않는다(MEDIUM) → session/커넥션 누수. 여기서 명시적으로 닫는다.
        try:
            self.emitter.close()  # LokiEmitter.close() → _session.close()
        finally:
            # emitter.close()가 실패해도 표준 handler 정리는 반드시 수행.
            super().close()


class _LokiQueueHandler(QueueHandler):
    """앱 스레드에서 envelope를 완성해 큐에 넣는 QueueHandler.

    두 가지를 앱 스레드에서 처리(리스너 스레드엔 contextvar가 전파 안 되므로) — BLOCKER1:
      1) request_id contextvar 값을 record.request_id에 박는다.
      2) formatter로 envelope JSON을 완성해 record에 실어둔다.
         → 표준 prepare()가 exc_info/args/exc_text를 지워도 이미 렌더 끝나 무영향.
         → 라벨(log_group/level/logger)은 record 속성으로 살아남아 emitter가 씀.

    큐가 꽉 차면 블로킹 대신 drop(제어 시스템 최우선) + stderr 간헐 경고.
    """

    def __init__(self, queue: Queue, formatter: logging.Formatter) -> None:
        super().__init__(queue)
        self._formatter = formatter
        self.dropped = 0

    def prepare(self, record: logging.LogRecord) -> logging.LogRecord:
        # ★ 앱 스레드에서 실행됨 — contextvar/exc_info가 아직 살아있는 유일한 시점.
        # request_id를 record에 고정(리스너 스레드는 get_request_id()가 None).
        # 이미 박혀있으면(상위 handler가 세팅) 덮지 않는다.
        if getattr(record, "request_id", None) is None:
            record.request_id = get_request_id()
        # log_group을 _obs 네임스페이스에서 꺼내 record 최상위로 승격 → emitter가 라벨로 씀.
        obs = getattr(record, "_obs", None)
        if isinstance(obs, dict) and obs.get(_LABEL_LOG_GROUP):
            setattr(record, _LABEL_LOG_GROUP, obs[_LABEL_LOG_GROUP])
        # envelope JSON을 지금 완성해 실어둔다. 표준 prepare가 exc_info 등을 지우기 전에.
        record._obs_rendered_line = self._formatter.format(record)
        # levelname/name은 record에 원래부터 있음(유지).
        # 표준 prepare는 exc_info/exc_text/args/stack_info를 None으로 지운다 →
        # 이미 렌더 끝났으니 무해. 표준 동작 그대로 태워 msg/args 정리도 맡긴다.
        return super().prepare(record)

    def enqueue(self, record: logging.LogRecord) -> None:
        try:
            # put_nowait: 큐가 차 있으면 즉시 Full 예외 — 앱 스레드를 절대 블로킹하지 않는다.
            self.queue.put_nowait(record)
        except Full:
            self.dropped += 1
            # 매 drop마다 찍으면 그 자체가 노이즈 → 폭주 억제 위해 간헐 출력.
            if self.dropped == 1 or self.dropped % 100 == 0:
                print(
                    f"[logging.loki] queue full, dropped {self.dropped} log record(s)",
                    file=sys.stderr,
                )


class _GracefulQueueListener(QueueListener):
    """stop()이 shutdown을 절대 영구 hang시키지 않도록 보장하는 listener.

    표준 stop()은 sentinel을 put()으로 블로킹해 큐가 꽉 차고 소비가 막히면
    영영 hang한다(HIGH). 제어 시스템에선 shutdown hang = 재기동 불능이라
    스레드 leak보다 나쁘다. 따라서 여기선:
      1) stop() 진입 즉시 멱등 가드(_thread is None → 바로 return). 이중 stop 안전.
      2) sentinel 삽입은 bounded — 유한 재시도 후 안 되면 큐에서 1건 drop해 공간을
         만들고, 그래도 안 되면 포기하고 경고만 남긴다. 무제한 blocking put 없음.
      3) join도 timeout. 시간 내 안 죽으면 포기(경고). 영구 대기 절대 금지.
    """

    _SENTINEL_INSERT_DEADLINE = 3.0  # 초. sentinel 삽입 총 상한.
    _JOIN_TIMEOUT = 5.0  # 초. 리스너 스레드 join 상한.

    def stop(self) -> None:
        # ① 멱등 가드 — sentinel 넣기 전에. 이미 정지했으면(또는 애초에 시작 안 함) no-op.
        if self._thread is None:
            return
        # ② bounded sentinel 삽입(무제한 blocking 없음).
        self._insert_sentinel()
        # ③ bounded join. 시간 내 안 죽으면 스레드 leak을 감수하고 포기(hang 금지).
        self._thread.join(timeout=self._JOIN_TIMEOUT)
        if self._thread.is_alive():
            print(
                "[logging.loki] listener thread did not stop within "
                f"{self._JOIN_TIMEOUT}s; abandoning (leak over hang)",
                file=sys.stderr,
            )
        # _thread를 None으로 비워 다음 stop() 호출이 ①에서 즉시 빠지게(멱등 유지).
        self._thread = None

    def _insert_sentinel(self) -> None:
        deadline = time.monotonic() + self._SENTINEL_INSERT_DEADLINE
        while True:
            try:
                self.queue.put_nowait(self._sentinel)
                return
            except Full:
                if time.monotonic() >= deadline:
                    break
                # 리스너가 소비할 시간을 잠깐 준다.
                time.sleep(0.02)
        # 마감 초과 — 큐가 소비 안 되고 꽉 참. 1건 drop해 공간을 만들고 재시도.
        try:
            self.queue.get_nowait()
        except Empty:
            # 그 사이 리스너가 비웠을 수도 — Empty면 그냥 아래 재삽입 시도로 진행.
            pass
        try:
            self.queue.put_nowait(self._sentinel)
            return
        except Full:
            pass
        # 그래도 못 넣으면 포기 — 무제한 blocking put은 절대 안 한다(영구 hang 금지).
        # join(timeout)이 sentinel 없이도 상한 내에 반환하므로 shutdown은 진행된다.
        print(
            "[logging.loki] failed to enqueue stop sentinel within "
            f"{self._SENTINEL_INSERT_DEADLINE}s; abandoning graceful flush",
            file=sys.stderr,
        )


def build_loki_handler(
    url: str,
    labels: dict[str, str],
    formatter: logging.Formatter,
) -> tuple[QueueHandler, QueueListener]:
    """envelope를 앱 스레드에서 완성해 큐로 넘기고, 백그라운드에서 Loki로 push한다.

    반환: (앱 스레드가 붙일 QueueHandler, 백그라운드 push를 도는 QueueListener).
    listener는 호출측(main lifespan)이 start()/stop() 책임진다.
    """
    loki_handler = _TempioLokiHandler(url=url, tags=labels, formatter=formatter)

    queue: Queue = Queue(maxsize=_QUEUE_MAXSIZE)
    queue_handler = _LokiQueueHandler(queue, formatter=formatter)
    # respect_handler_level=True: 실제 push는 loki_handler 레벨을 따른다.
    listener = _GracefulQueueListener(queue, loki_handler, respect_handler_level=True)
    return queue_handler, listener
