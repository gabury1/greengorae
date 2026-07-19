#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Common · 크로스커팅   [폴더: logging]
# 왜 이 레이어인가: 어느 도메인·유스케이스에도 속하지 않는 로깅 인프라의 순수 표현 계층이다.
#   LogRecord 하나를 Loki가 소비할 envelope+payload 1줄 JSON으로 직렬화하고(JsonFormatter),
#   Loki 스트림 라벨 스키마(log_group whitelist·base 라벨)를 강제한다. 모든 레이어의 로거가
#   공통으로 거치는 횡단 관심사라 특정 레이어에 귀속시키지 않는다.
# 의존 규칙: 크로스커팅은 도메인/애플리케이션/어댑터 어디서든 import될 수 있으나, 반대로
#   그들을 끌어와선 안 된다(도메인·유스케이스·구체 어댑터 무의존). 표준 로깅·직렬화만 안다.
# 경계 점검: ✅ import는 stdlib(json/logging/datetime)와 같은 common 하위 모듈
#   (app.common.logging.context)뿐 — domain/application/adapters/fastapi/sqlalchemy 무참조.
#   contextvar(get_request_id)를 통해 request_id를 읽을 뿐 요청 처리 로직엔 관여하지 않는다.
#═══════════════════════════════════════════════════════
"""로그 레코드를 Loki 소비용 구조화 JSON으로 직렬화하는 크로스커팅 로깅 포매터.

핵심 책임:
- JsonFormatter: LogRecord → envelope(라벨 축+메타) + payload(도메인 값) 1줄 JSON.
  직렬화가 어디서 터져도 유효 JSON을 뱉는 3중 폴백으로 로그 유실을 원천 차단한다.
- normalize_log_group: log_group을 6종 whitelist로 정규화 — formatter와 loki emitter가
  공유하는 단일 진실 소스라 envelope와 스트림 라벨의 log_group이 항상 일치한다.
- parse_loki_labels: base 스트림 라벨을 service/env 2종으로 고정(카디널리티 방어).

주요 협력자: app.common.logging.context.get_request_id(요청 상관관계 ID를 contextvar에서
읽음), 하류 loki emitter(같은 normalize_log_group을 공유), 소비자 Loki 쿼리·대시보드.
"""

import json
import logging
from datetime import datetime, timezone

from app.common.logging.context import get_request_id

# envelope 스키마 버전. 소비자(Loki 쿼리·대시보드)가 구조 변경을 감지하는 축.
SCHEMA_VERSION = 1

# log_group 허용값. 호출측이 지정하지 않으면 "system"으로 폴백.
_DEFAULT_LOG_GROUP = "system"

# log_group whitelist(6종). Loki 스트림 라벨 카디널리티를 막으려면 log_group 값이
# 유한 집합이어야 한다 — 임의 문자열(오타 포함)이 새 스트림을 만드는 폭발을 원천 차단.
# 미지값·누락은 거부하지 않고 system으로 "접는다"(로그 유실 금지).
# ★ formatter(envelope)와 emitter(스트림 라벨 승격)가 반드시 이 함수 하나를 공유해야
#   envelope의 log_group과 Loki 라벨의 log_group이 항상 일치한다.
_ALLOWED_LOG_GROUPS = frozenset(
    {"control", "telemetry", "audit", "access", "system", "security"}
)


def normalize_log_group(value: object) -> str:
    """log_group을 whitelist(6종)로 정규화. 미지값·누락·비문자열 → system 폴백.

    formatter와 loki emitter가 공유하는 단일 진실 소스.
    """
    if isinstance(value, str) and value in _ALLOWED_LOG_GROUPS:
        return value
    return _DEFAULT_LOG_GROUP

# 호출측이 extra로 관측 필드를 넘길 때 쓰는 네임스페이스 키.
# LogRecord 예약속성(exc_info/msg/args/levelname 등)과의 충돌을 원천 차단하려고
# 모든 관측 필드를 이 dict 하나에 격리한다. formatter가 여기서 꺼낸다.
#   logger.info("메시지", extra={"_obs": {"event":.., "log_group":.., "payload":..}})
OBS_KEY = "_obs"


class JsonFormatter(logging.Formatter):
    """LogRecord → envelope+payload 구조의 1줄 JSON.

    최상위(envelope): Loki가 라벨을 뽑아가는 축 + 공통 메타.
    payload: 호출측이 넘긴 도메인 값.

    호출측 계약(예약어 충돌 방지 — 모든 관측 필드는 `_obs` 네임스페이스에 격리):
        logger.info("메시지", extra={"_obs": {
            "event": "auth_login_success",   # 이벤트 식별자
            "log_group": "audit",            # 라벨 그룹 (없으면 system)
            "payload": {"member_id": "u-3"}, # 도메인 값 (없으면 {})
        }})

    ⚠ 라우터 핸들러 안에서 asyncio.create_task로 백그라운드 작업을 띄우면 현재
      request_id contextvar가 그 task로 복사돼 요청 종료 후에도 로그에 남을 수 있다.
      요청 수명과 분리된 task는 lifespan에서 띄우거나 request_id를 명시적으로 끊어라.
    """

    def __init__(self, service: str = "tempio-server", env: str = "local") -> None:
        super().__init__()
        self._service = service
        self._env = env

    def format(self, record: logging.LogRecord) -> str:
        # 로그는 절대 유실 금지 — 직렬화가 어디서 터져도 안전 폴백 JSON을 낸다.
        try:
            return self._format(record)
        except Exception as exc:  # noqa: BLE001 — 무조건 뭐라도 뱉어야 함
            return self._fallback(record, exc)

    def _format(self, record: logging.LogRecord) -> str:
        obs = self._extract_obs(record)

        # exc_info가 있으면 traceback 전체를 문자열 하나로 만든다.
        # (멀티라인이 최상위 exc_info 필드 안에 통째로 들어가 Loki에서 쪼개지지 않게)
        exc_text: str | None = None
        if record.exc_info:
            exc_text = self.formatException(record.exc_info)
        elif record.exc_text:
            exc_text = record.exc_text

        # 라벨용 최상위 키(service/level/logger/env/log_group)는 payload에 절대 넣지 않는다.
        envelope = {
            "timestamp": self._format_ts(record.created),
            "level": record.levelname,
            "logger": record.name,
            "service": self._service,
            "env": self._env,
            "log_group": normalize_log_group(obs.get("log_group")),
            "event": obs.get("event"),
            "message": record.getMessage(),
            # prepare()가 request_id를 record에 미리 박아둔 경우 그걸 우선(리스너 스레드용).
            "request_id": getattr(record, "request_id", None) or get_request_id(),
            "schema_version": SCHEMA_VERSION,
            "exc_info": exc_text,
            "payload": self._extract_payload(obs),
        }
        return json.dumps(envelope, ensure_ascii=False, default=str)

    def _fallback(self, record: logging.LogRecord, exc: Exception) -> str:
        """직렬화 실패 시 유실 대신 최소 정보라도 담은 안전 JSON.

        폴백 자체(메시지 추출/timestamp/dumps 어디든)가 또 터져도 반드시 유효 JSON을
        낸다. 최후 폴백도 envelope 전체 키를 유지한다(값이 비어도 키는 남긴다 —
        소비자 스키마가 깨지지 않게).
        """
        # timestamp는 예외 안전 함수로. record.created가 이상해도 최후 폴백을 막지 않는다.
        try:
            timestamp = self._safe_ts(getattr(record, "created", 0.0))
        except Exception:  # noqa: BLE001
            timestamp = ""
        try:
            raw_message = record.getMessage()
        except Exception:  # noqa: BLE001
            raw_message = str(getattr(record, "msg", ""))
        try:
            request_id = getattr(record, "request_id", None) or get_request_id()
        except Exception:  # noqa: BLE001
            request_id = None
        safe = {
            "timestamp": timestamp,
            "level": getattr(record, "levelname", "ERROR"),
            "logger": getattr(record, "name", "unknown"),
            "service": self._service,
            "env": self._env,
            "log_group": _DEFAULT_LOG_GROUP,
            "event": "log_serialization_error",
            "message": str(raw_message),
            "request_id": request_id,
            "schema_version": SCHEMA_VERSION,
            "exc_info": None,
            "serialization_error": repr(exc),
            "payload": {},
        }
        # 폴백조차 실패하면 최후의 최후 — 그래도 유효 JSON + envelope 전체 키 유지.
        try:
            return json.dumps(safe, ensure_ascii=False, default=str)
        except Exception:  # noqa: BLE001
            return json.dumps(
                {
                    "timestamp": "",
                    "level": "ERROR",
                    "logger": getattr(record, "name", "unknown"),
                    "service": self._service,
                    "env": self._env,
                    "log_group": _DEFAULT_LOG_GROUP,
                    "event": "log_serialization_error",
                    "message": "unserializable log record",
                    "request_id": None,
                    "schema_version": SCHEMA_VERSION,
                    "exc_info": None,
                    "payload": {},
                }
            )

    @staticmethod
    def _extract_obs(record: logging.LogRecord) -> dict:
        # 관측 필드는 record.__dict__의 _obs 하나에만 격리돼 있다고 계약 — dict가 아니면
        # (호출측이 계약을 어겼거나 키 부재) 조용히 {}로 접어 포맷을 계속 진행한다.
        obs = getattr(record, OBS_KEY, None)
        return obs if isinstance(obs, dict) else {}

    @staticmethod
    def _extract_payload(obs: dict) -> dict:
        payload = obs.get("payload")
        if isinstance(payload, dict):
            return payload
        # payload 미지정 시 빈 dict. (도메인 값이 없어도 스키마는 유지)
        return {}

    @staticmethod
    def _format_ts(created: float) -> str:
        # ISO8601 UTC, 밀리초 3자리 + 'Z'. (record.created는 epoch seconds)
        # strftime엔 밀리초 포맷이 없어 microsecond를 1000으로 나눠 수동 조립한다.
        dt = datetime.fromtimestamp(created, tz=timezone.utc)
        return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{int(dt.microsecond / 1000):03d}Z"

    @classmethod
    def _safe_ts(cls, created: object) -> str:
        # 폴백 전용 — created가 float가 아니거나 범위 밖이어도 예외를 삼키고 빈문자열.
        try:
            return cls._format_ts(float(created))  # type: ignore[arg-type]
        except Exception:  # noqa: BLE001
            return ""


# Loki 스트림 라벨은 정확히 5종으로 고정한다(스펙 §11): service/level/logger/env/log_group.
# 이 중 base(정적) 라벨은 service/env 2종 — parse_loki_labels가 만든다.
# 나머지 3종(level/logger/log_group)은 record별로 emitter가 동적으로 붙인다.
# ⚠ TEMPIO_LOKI_LABELS가 임의 라벨(region 등)이나 예약 라벨(level/logger/log_group/
#   severity)을 덮어쓰지/추가하지 못하게 여기서 전부 무시한다. 이유: 라벨 스키마를
#   5종으로 고정해야 카디널리티가 예측 가능하고, severity 같은 라이브러리 예약키가
#   섞여 스트림이 갈라지는 걸 막는다. 부가 라벨(region 등)은 값 카디널리티를 키우고
#   대시보드 쿼리 계약을 흔들기 때문에 정책상 버린다.
_BASE_LABEL_KEYS = frozenset({"service", "env"})


def parse_loki_labels(service: str, env: str, raw: str) -> dict[str, str]:
    """Loki 스트림 base 라벨을 만든다. 정책상 service/env 2종으로 고정.

    "k1=v1,k2=v2" 형식의 raw(TEMPIO_LOKI_LABELS)는 하위호환을 위해 파싱하되,
    service/env를 재정의하는 값만 받아들이고(오버라이드 허용) 그 외 키는 전부 무시한다.
    level/logger/log_group/severity 등 예약·동적 라벨은 raw로 주입 불가.
    """
    labels: dict[str, str] = {"service": service, "env": env}
    for pair in raw.split(","):
        pair = pair.strip()
        if not pair or "=" not in pair:
            continue
        key, _, value = pair.partition("=")
        key, value = key.strip(), value.strip()
        # base 2종만 오버라이드 허용. 그 외(예약·임의)는 무시 → 라벨 5종 고정.
        if key in _BASE_LABEL_KEYS:
            labels[key] = value
    return labels
