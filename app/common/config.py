"""common · Config — 환경에서 오는 값의 단일 진실원."""

from typing import Literal

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    environment: str = ""
    mqtt_broker_host: str = "localhost"
    mqtt_broker_port: int = 1883
    database_url: str = "postgresql+psycopg://tempio:tempio@localhost:5432/tempio"
    api_key: str = ""  # 빈 문자열이면 인증 안 함
    jwt_secret_key: str = ""
    jwt_algorithm: str = "HS256"
    access_token_ttl_minutes: int = 15
    refresh_token_ttl_days: int = 60
    join_store_token_ttl_minutes: int = 10
    enable_dev_auth_token: bool = False
    enable_dev_dashboard_auth: bool = False
    invite_code_hash_secret: str = ""
    # 명령 유효 시간. 행을 넣을 때 `expires_at = DB now + 이 값` 을 건다. 지나면 보내지 않고, 화면에는
    # EXPIRED 로 보인다. 지금 노드는 허브 → 노드가 최대 5분이라 10분, 새 노드로 바뀐 뒤 재서 낮춘다.
    command_ttl_seconds: int = 600  # TEMPIO_COMMAND_TTL_SECONDS
    # 명령 번호 카운터를 둔 캐시. 운영 · 발표는 ElastiCache 서버리스(Valkey, `rediss://`), 로컬 · CI 는
    # compose 의 valkey. 비어 있으면 앱 프로세스 안 카운터를 쓴다(앱 하나일 때만 맞다).
    cache_url: str = ""  # TEMPIO_CACHE_URL
    # 진행 중인 기기 명령을 어디에 두나. `postgres` 는 지금처럼 DB 에만 두고, `valkey` 는 캐시에 두고 끝난
    # 명령만 조금씩 DB 로 내린다(와치독이 한다). `valkey` 는 `cache_url` 이 있어야 한다.
    command_store: str = "postgres"  # TEMPIO_COMMAND_STORE
    # 끝난 명령을 DB 로 내리는 한 바퀴의 최대 수 · 한 번 깨어나 도는 시간 · 바퀴 사이 간격. 도는 시간은
    # 와치독 한 번의 제한 시간(점검 간격)보다 짧아야 한다.
    command_drain_batch: int = 250  # TEMPIO_COMMAND_DRAIN_BATCH
    command_drain_seconds: int = 50  # TEMPIO_COMMAND_DRAIN_SECONDS
    command_drain_interval_seconds: float = 1.0  # TEMPIO_COMMAND_DRAIN_INTERVAL_SECONDS
    # 유효 시각이 지난 명령을 만료로 확정하기까지의 여유. 늦게 도착한 ACK 가 먼저 닿을 틈을 준다.
    command_expire_grace_seconds: int = 300  # TEMPIO_COMMAND_EXPIRE_GRACE_SECONDS
    # 노드 오프라인 판정 임계 — 실펌웨어 센서 리포트 주기 30s×3 (조회 시 표시만, DB 불변)
    # 짝 — `Node.OFFLINE_THRESHOLD_SECONDS` 와 두 벌이다(정본은 도메인).
    # `common` 은 `core` 보다 아래 층이라 참조할 수 없어 합칠 수 없다.
    device_offline_threshold_seconds: int = 90
    # 허브 오프라인 판정 임계 — 허브 heartbeat(hub_status) 주기 5분×3 = 900s.
    # heartbeat는 QoS0라 1회 유실이 정상 범주 — 최소 2주기+여유를 둬야
    # OFFLINE 깜빡임이 없다. (조회 시 표시만, DB 불변)
    # 짝 — `Hub.OFFLINE_THRESHOLD_SECONDS` 와 두 벌이다(위와 같은 이유).
    hub_offline_threshold_seconds: int = 900
    # 존 시간표 틱의 주기(초). 벽시계 경계 정렬의 눈금이자 **한 주기의 길이**라, 앱 안 틱
    # (언제 깨나) · 펼치기와 버킷 계산(얼마나 오래된 신호를 버리나)이 같은 값을 받아야 한다 —
    # 갈리면 제 경계의 신호를 오래된 것으로 보고 버린다.
    # 5분인 근거는 전환점이 분 단위 벽시계 값이라는 것뿐이다(1분이면 조회가 5배, 10분이면
    # 최대 지연이 10분). 값을 줄이면 그만큼 조회가 는다.
    zone_schedule_tick_seconds: int = 300
    # 앱 안 틱(존 시간표 · 와치독)을 띄우나. 운영에서 EventBridge 가 계산 시작 신호와 점검을 넣기
    # 시작하면 끈다(`deploy/aws/eventbridge-schedules.md`). 배치 플래그이지 자동 끄기가 아니다 — 자동을 끄는
    # 창구는 `zone_operation_modes` 하나다.
    embedded_tick_scheduler: bool = True  # TEMPIO_EMBEDDED_TICK_SCHEDULER
    # 앱 안 틱이 신호에 싣는 버킷 수. EventBridge 는 같은 값을 그 입력에 싣는다.
    tick_buckets: int = 1  # TEMPIO_TICK_BUCKETS
    # 앱이 기록한 명령(수동 제어 · 설정 · 화이트리스트)을 어디로 넘기나.
    #   in_process  같은 프로세스 안에서 제어 워커의 라우터를 바로 불러 앱이 MQTT 로 보낸다
    #   sqs         수동 명령 큐(`manual_command_queue_url`)에 넣고, 보내는 일은 제어 워커가 한다
    # sqs 이고 앱 안 틱이 켜져 있으면 틱의 신호 · 점검도 스케줄 신호 큐 · 와치독 큐에 넣는다.
    app_job_queue: Literal["in_process", "sqs"] = "in_process"  # TEMPIO_APP_JOB_QUEUE
    # 앱 안 MQTT 구독기(보고 · ACK 수신)와 발행기를 띄우나. 끄면 보고는 수신 워커가 받고, 앱은 브로커에
    # 붙지 않으며 브로커가 없어도 기동한다. 명령을 앱이 보내는 in_process 와는 같이 끌 수 없다.
    app_mqtt_enabled: bool = True  # TEMPIO_APP_MQTT_ENABLED
    # 앱 컨테이너가 시작할 때 `alembic upgrade head` 를 돌리나(`python -m app.entrypoints.migrate --on-start`).
    # 여러 대를 한 대씩 바꿔 올릴 때는 끄고, 배포 앞에 `python -m app.entrypoints.migrate` 를 한 번 부른다.
    migrate_on_start: bool = True  # TEMPIO_MIGRATE_ON_START
    # DB 준비 확인 경로(`GET /api/v1/health/ready`)가 `SELECT 1` 을 기다리는 상한(초). 넘으면 503 이다.
    readiness_timeout_seconds: float = 2.0  # TEMPIO_READINESS_TIMEOUT_SECONDS
    google_oauth_client_id: str = ""
    apple_client_id: str = ""
    apple_ios_client_id: str = ""
    apple_team_id: str = ""
    apple_key_id: str = ""
    apple_private_key: str = ""
    apple_private_key_path: str = ""
    kakao_app_id: str = ""
    supabase_project_url: str = ""
    supabase_anon_key: str = ""
    supabase_jwt_issuer: str = ""
    supabase_jwt_audience: str = "authenticated"

    # --- 관측(observability) 로깅 프로바이더 ---
    # 배포 환경 식별자. "local"이면 Loki push 비활성(게이팅). 로그 envelope의 env 필드.
    app_env: str = "local"  # TEMPIO_APP_ENV
    # 루트 로거 레벨. 표준 logging 레벨명(DEBUG/INFO/WARNING/...).
    log_level: str = "INFO"  # TEMPIO_LOG_LEVEL
    # Loki push endpoint. 빈 문자열이면 미설정 취급 → Loki 핸들러 자체를 안 붙임(게이팅).
    #   예: http://loki:3100/loki/api/v1/push
    loki_url: str = ""  # TEMPIO_LOKI_URL
    # 로그 envelope의 service 필드 + Loki 스트림 라벨.
    service_name: str = "tempio-server"  # TEMPIO_SERVICE_NAME
    # 추가 Loki 스트림 라벨. "k1=v1,k2=v2" 형식(저카디널리티 값만).
    loki_labels: str = ""  # TEMPIO_LOKI_LABELS
    # OpenTelemetry 트레이스 계측 스위치. 거짓이면 계측 패키지를 import 하지도 않는다.
    # 엔드포인트·샘플러는 여기 두지 않고 SDK 가 표준 환경변수
    # (OTEL_EXPORTER_OTLP_ENDPOINT·OTEL_TRACES_SAMPLER·OTEL_TRACES_SAMPLER_ARG)에서 읽는다.
    tracing_enabled: bool = False  # TEMPIO_TRACING_ENABLED

    # 수신 · 저장 워커가 성공한 묶음마다 처리량 로그 한 줄(`receiver_batch_flushed` · `store_batch_stored`)을
    # 남긴다. Loki 에서 처리량을 보려는 것이라 기본은 켬이고, 로그가 부담이면 끈다.
    throughput_log_enabled: bool = True  # TEMPIO_THROUGHPUT_LOG_ENABLED

    # --- 수신 워커 큐(SQS) ---
    # SQS 호환 endpoint. 빈 문자열이면 실제 SQS, 로컬은 ElasticMQ(예: http://localhost:9324).
    sqs_endpoint_url: str = ""  # TEMPIO_SQS_ENDPOINT_URL
    # 허브 보고가 실리는 큐의 URL. 수신이 넣고 저장 워커가 꺼낸다.
    report_queue_url: str = ""  # TEMPIO_REPORT_QUEUE_URL
    # SQS 클라이언트의 리전. ElasticMQ 는 값을 보지 않는다.
    aws_region: str = "ap-northeast-2"  # TEMPIO_AWS_REGION
    # 저장 워커가 한 바퀴에 꺼내는 통 수(SQS 상한 10)와, 비었을 때 기다리는 초(롱폴, SQS 상한 20).
    store_worker_receive_max: int = 10  # TEMPIO_STORE_WORKER_RECEIVE_MAX
    store_worker_wait_seconds: int = 20  # TEMPIO_STORE_WORKER_WAIT_SECONDS
    # DB 가 멈췄을 때 다시 확인하는 간격의 상한(1초부터 두 배씩 늘린다).
    store_worker_db_retry_max_seconds: int = 30  # TEMPIO_STORE_WORKER_DB_RETRY_MAX_SECONDS
    # 제어 큐 두 개의 URL. 사람이 누른 것은 수동 명령 큐에, 틱이 계산한 묶음은 자동 명령 큐에 넣는다.
    manual_command_queue_url: str = ""  # TEMPIO_MANUAL_COMMAND_QUEUE_URL
    auto_command_queue_url: str = ""  # TEMPIO_AUTO_COMMAND_QUEUE_URL
    # 제어 워커가 한 바퀴에 꺼내는 메시지 수(SQS 상한 10)와, 두 큐가 다 비었을 때 수동 명령 큐에서 기다리는 초.
    # 기다리는 동안 자동 명령 큐의 묶음은 길어야 이만큼 늦으므로, 저장 워커(20)보다 짧게 둔다.
    control_worker_receive_max: int = 10  # TEMPIO_CONTROL_WORKER_RECEIVE_MAX
    control_worker_wait_seconds: int = 5  # TEMPIO_CONTROL_WORKER_WAIT_SECONDS

    # --- 수신 워커(receiver) ---
    # 영구 세션의 열쇠. 복제본마다 달라야 하고 재시작 뒤 같아야 한다(W5) — 바뀌면 꺼진 동안 쌓인 보고를 못 받는다.
    receiver_client_id: str = "greengorae-rx-1"  # TEMPIO_RECEIVER_CLIENT_ID
    # 공유 구독 그룹. 같은 그룹의 복제본끼리 보고 한 건을 하나만 받는다.
    receiver_share_group: str = "greengorae-rx"  # TEMPIO_RECEIVER_SHARE_GROUP
    # 묶음 한 통의 상한 셋 — 건수 · JSON 바이트 · 첫 항목 뒤 기다리는 밀리초. 먼저 닿는 쪽에서 보낸다(D2).
    receiver_batch_max: int = 200  # TEMPIO_RECEIVER_BATCH_MAX
    receiver_batch_max_bytes: int = 200_000  # TEMPIO_RECEIVER_BATCH_MAX_BYTES
    receiver_batch_ms: int = 500  # TEMPIO_RECEIVER_BATCH_MS

    # 람다가 넘겨받은 묶음을 끝낸 뒤 큐에 메시지가 남아 있으면 함수가 직접 SQS 에서 받아 이어 처리한다
    # (스케줄러 · 제어 워커 · 와치독 람다 공통). 이벤트 소스 매핑이 다음 묶음을 넘겨줄 때까지 비는 칸을 줄인다.
    # 남은 시간이 여유 밀리초보다 적으면 더 받지 않는다 — 묶음 하나의 최악 처리 시간보다 커야 한다.
    lambda_self_receive_enabled: bool = True  # TEMPIO_LAMBDA_SELF_RECEIVE_ENABLED
    lambda_self_receive_margin_ms: int = 15_000  # TEMPIO_LAMBDA_SELF_RECEIVE_MARGIN_MS
    lambda_self_receive_batch: int = 5  # TEMPIO_LAMBDA_SELF_RECEIVE_BATCH — 이어 받을 때 한 번에 받는 수(SQS 상한 10). 매핑 묶음 크기와 같게 둔다

    # --- 스케줄러 워커(scheduler) ---
    # 스케줄 큐 두 개의 URL. 계산 시작 신호는 5분마다 하나 들어오고, 버킷 큐에는 그것을 펼친 작업이 들어간다.
    schedule_trigger_queue_url: str = ""  # TEMPIO_SCHEDULE_TRIGGER_QUEUE_URL
    schedule_bucket_queue_url: str = ""  # TEMPIO_SCHEDULE_BUCKET_QUEUE_URL
    # 스케줄러가 한 바퀴에 꺼내는 메시지 수(SQS 상한 10)와, 두 큐가 다 비었을 때 신호 큐에서 기다리는 초.
    # 기다리는 동안 버킷 작업은 길어야 이만큼 늦으므로, 제어 워커와 같은 5초로 둔다.
    scheduler_receive_max: int = 10  # TEMPIO_SCHEDULER_RECEIVE_MAX
    scheduler_wait_seconds: int = 5  # TEMPIO_SCHEDULER_WAIT_SECONDS

    # --- 와치독 워커(watchdog) ---
    # 와치독 큐의 URL. 점검 작업이 1분마다 하나 들어온다. 다시 넣는 명령은 수동 명령 큐로 간다.
    watchdog_check_queue_url: str = ""  # TEMPIO_WATCHDOG_CHECK_QUEUE_URL
    # 점검 간격. 앱 안 와치독 틱이 이 간격의 경계마다 점검을 넣고, EventBridge 도 같은 간격으로 넣는다.
    # 이 간격의 두 배보다 오래된 점검은 건너뛴다(밀린 통이 같은 명령을 여러 번 넣지 않게).
    watchdog_interval_seconds: int = 60  # TEMPIO_WATCHDOG_INTERVAL_SECONDS
    # 기록된 지 이만큼 지났는데 아직 PENDING 인 명령을 다시 넣는다. 처음 넣은 작업이 아직 가는 중일
    # 수 있는 시간보다 길어야 한다.
    requeue_after_seconds: int = 60  # TEMPIO_REQUEUE_AFTER_SECONDS
    # 와치독이 한 바퀴에 꺼내는 메시지 수(SQS 상한 10)와 큐가 비었을 때 기다리는 초(SQS 상한 20).
    watchdog_receive_max: int = 10  # TEMPIO_WATCHDOG_RECEIVE_MAX
    watchdog_wait_seconds: int = 20  # TEMPIO_WATCHDOG_WAIT_SECONDS

    # --- 센서 보관(sensor_archive) ---
    # 기한 지난 센서 청크를 올리는 버킷. 비면 보관 작업은 뜨지 않는다.
    sensor_archive_bucket: str = ""  # TEMPIO_SENSOR_ARCHIVE_BUCKET
    # S3 호환 endpoint. 빈 문자열이면 실제 AWS S3, 로컬 · 시험은 SeaweedFS(예: http://127.0.0.1:58333).
    s3_endpoint_url: str = ""  # TEMPIO_S3_ENDPOINT_URL
    # 이 일수보다 오래전에 끝난 청크를 올리고 지운다. 압축은 7일 지난 청크라 그 뒤에 보관한다.
    sensor_archive_retention_days: int = 30  # TEMPIO_SENSOR_ARCHIVE_RETENTION_DAYS

    @property
    def is_production(self) -> bool:
        # strip+lower 정규화로 "Prod"/" production " 등 환경변수 표기 흔들림을 흡수.
        return self.environment.strip().lower() in {"prod", "production"}

    @property
    def allows_dev_dashboard_auth(self) -> bool:
        # 개발 계열 환경에서만 대시보드 dev 인증 우회 허용 — prod에서는 절대 True가 안 되게 화이트리스트로.
        return self.environment.strip().lower() in {"local", "dev", "development", "test", "testing"}

    @property
    def is_dashboard_supabase_auth_configured(self) -> bool:
        # URL·anon key 둘 다 있어야 Supabase 인증 구성됨으로 판정(부분 설정은 미구성 취급).
        return bool(self.supabase_project_url.strip() and self.supabase_anon_key.strip())

    class Config:
        env_prefix = "TEMPIO_"
        env_file = ".env"
        extra = "ignore"
