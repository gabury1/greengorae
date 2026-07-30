"""앱 전역 설정 소스(single source of truth).

목적: TEMPIO_* 환경변수 / .env를 pydantic BaseSettings로 읽어 타입 안전한 Settings로 굳힌다.
핵심책임:
  - 인프라 접속값(MQTT 브로커, database_url) 및 인증/토큰 정책(JWT·OAuth·Supabase) 보관
  - 오프라인 판정 임계·ACK TTL 등 "조회 시 표시만" 하는 파생 임계값 정의(DB 불변)
  - 콤마구분 문자열 → 리스트 파싱, 환경명 기반 부울 판정 등 파생 property 제공
사용 규칙: 도메인이 Settings를 직접 import하면 도메인 순수성이 깨진다 — 설정은 어댑터·배선
  지점(main/container)에서 읽어 안쪽으로 주입한다.
주요 협력자: 값을 소비하는 모든 어댑터(MQTT/HTTP/DB)와 애플리케이션 배선 코드.
  이 파일 자체는 아무 레이어도 import하지 않는 잎(leaf) 모듈이다.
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
    # ⚠️ 짝 — `Node.OFFLINE_THRESHOLD_SECONDS` 와 두 벌이다(정본은 도메인).
    #    `common` 은 `core` 보다 아래 층이라 참조할 수 없어 합칠 수 없다.
    device_offline_threshold_seconds: int = 90
    # 허브 오프라인 판정 임계 — 허브 heartbeat(hub_status) 주기 5분×3 = 900s.
    # heartbeat는 QoS0라 1회 유실이 정상 범주 — 최소 2주기+여유를 둬야
    # OFFLINE 깜빡임이 없다. (조회 시 표시만, DB 불변)
    # ⚠️ 짝 — `Hub.OFFLINE_THRESHOLD_SECONDS` 와 두 벌이다(위와 같은 이유).
    hub_offline_threshold_seconds: int = 900
    # 자동제어 중지 요청(PAUSE_AUTOMATION)이 매장 현황 조회에서 "최근 중지"로 반영되는
    # 유효 창(분). 이 30이라는 값 자체의 근거는 코드·docs 어디에도 없다(D-store 실측) —
    # 환경변수로 뺀 것은 운영 조정을 가능하게 하려는 조치일 뿐, 숫자의 타당성 문제는
    # 그대로 미해결이다.
    store_pause_automation_window_minutes: int = 30
    # --- qp/자동제어 킬스위치 잔재 (TG-222 qp 삭제 이후에도 회귀가드 목적 유지) ---
    # 자동제어 자체가 삭제됐으므로 더 이상 아무것도 게이팅하지 않지만,
    # compose.prod.yaml + test_production_auto_control_disabled.py가 "자동제어가
    # 실수로 다시 켜지지 않는다"를 이 두 값으로 계속 고정 검증한다.
    rule_control_enabled: bool = False
    # 파일럿 제어 게이트 (TG-156)로 쓰이던 콤마구분 store id allowlist. 위와 동일한 이유로 유지.
    control_store_allowlist: str = ""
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
    def control_store_allowlist_ids(self) -> list[str]:
        """control_store_allowlist(콤마구분 문자열)를 store id 리스트로 파싱.

        빈값·공백만 있으면 [] → 게이트 미적용(전매장 제어).
        """
        # strip 후 truthy 필터 — "a,,b"·트레일링 콤마·공백토큰이 만드는 빈 id를 제거.
        return [s.strip() for s in self.control_store_allowlist.split(",") if s.strip()]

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
