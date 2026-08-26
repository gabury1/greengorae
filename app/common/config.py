"""common · Config — 환경에서 오는 값의 단일 진실원.

`TEMPIO_*` 환경변수와 `.env` 를 기동 시 한 번 읽어 타입이 굳은 `Settings` 로 만든다. 배선
지점(`main`·`container`)이 이 값을 어댑터에 주입하고, 코드 어디도 환경을 직접 읽지 않는다 —
읽는 자리가 둘이 되면 어느 쪽이 실제로 쓰였는지 알 수 없다. 이 파일은 아무 레이어도 import
하지 않는 잎 모듈이고, 도메인은 이 타입을 알지 않는다(알면 도메인 순수성이 깨진다).

- 새 값은 여기 더하고 주입받는다. 곳곳에서 직접 env 를 읽으면 진실원이 둘이 된다.
- **비밀값이 섞여 있다** — `database_url`·`jwt_secret_key`·`invite_code_hash_secret`·
  `apple_private_key`·`supabase_anon_key`. 설정 객체를 통째로 로그·에러에 싣지 않는다.
- 임계·창 넷(`device_offline_threshold_seconds`·`hub_offline_threshold_seconds`·
  `dashboard_command_ack_ttl_seconds`·`store_pause_automation_window_minutes`)은 **조회 시
  표시에만** 쓰인다. 바꿔도 저장된 행은 그대로다.
"""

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
    # 수동 제어 명령 ACK 대기 TTL — 초과 시 조회에서 EXPIRED로 표시 (DB 불변)
    dashboard_command_ack_ttl_seconds: int = 30
    # 노드 오프라인 판정 임계 — 실펌웨어 센서 리포트 주기 30s×3 (조회 시 표시만, DB 불변)
    # 짝 — `Node.OFFLINE_THRESHOLD_SECONDS` 와 두 벌이다(정본은 도메인).
    # `common` 은 `core` 보다 아래 층이라 참조할 수 없어 합칠 수 없다.
    device_offline_threshold_seconds: int = 90
    # 허브 오프라인 판정 임계 — 허브 heartbeat(hub_status) 주기 5분×3 = 900s.
    # heartbeat는 QoS0라 1회 유실이 정상 범주 — 최소 2주기+여유를 둬야
    # OFFLINE 깜빡임이 없다. (조회 시 표시만, DB 불변)
    # 짝 — `Hub.OFFLINE_THRESHOLD_SECONDS` 와 두 벌이다(위와 같은 이유).
    hub_offline_threshold_seconds: int = 900
    # 자동제어 중지 요청(PAUSE_AUTOMATION)이 매장 현황 조회에서 "최근 중지"로 반영되는
    # 유효 창(분). 이 30이라는 값 자체의 근거는 코드·docs 어디에도 없다(D-store 실측) —
    # 환경변수로 뺀 것은 운영 조정을 가능하게 하려는 조치일 뿐, 숫자의 타당성 문제는
    # 그대로 미해결이다.
    store_pause_automation_window_minutes: int = 30
    # 존 시간표 발사 틱의 주기(초). 벽시계 경계 정렬의 눈금이자 **판정 창의 길이**라,
    # 어댑터(언제 깨나)와 유즈케이스(어느 창을 보나)가 같은 값을 받아야 한다 — 갈리면
    # 창 사이에 틈이나 겹침이 생겨 전환점을 놓치거나 두 번 쏜다.
    # 5분인 근거는 전환점이 분 단위 벽시계 값이라는 것뿐이다(1분이면 조회가 5배, 10분이면
    # 최대 지연이 10분). 값을 줄이면 그만큼 조회가 는다.
    zone_schedule_tick_seconds: int = 300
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
