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
    device_offline_threshold_seconds: int = 90
    # 허브 오프라인 판정 임계 — 허브 heartbeat(hub_status) 주기 5분×3 = 900s.
    # heartbeat는 QoS0라 1회 유실이 정상 범주 — 최소 2주기+여유를 둬야
    # OFFLINE 깜빡임이 없다. (조회 시 표시만, DB 불변)
    hub_offline_threshold_seconds: int = 900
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

    # NOTE(qp 삭제 작업, 커밋4): 아래 7+2 필드는 junhy_rule_auto_control_usecase.py
    # (§1-D, 커밋5 삭제 대상)만 읽는다 — Settings에서 먼저 지우면 아직 살아있는
    # test_junhy_rule_auto_control_usecase.py가 AttributeError로 깨진다.
    # 소비자(usecase) 삭제와 같은 커밋(5)에서 함께 제거한다.
    control_deadband_c: float = 1.0            # 밴드 폭 (T≥S+db COOL / T≤S-db FAN)
    control_min_command_interval_seconds: int = 900  # 존별 setpoint/fan 미세조정 최소 간격
    pre_open_minutes: int = 10                 # 오픈 전 예열 냉방 시작
    pre_close_fan_minutes: int = 30            # 마감 전 송풍 전환(드라이-오프)
    # 주방 과열 감시 FSM (마감 후, 야채 보호)
    kitchen_sensor_mac: str = "44:B1:76:19:A4:A6"   # 주방 zone 센서 MAC (안양성원점)
    kitchen_hot_c: float = 28.0                # 발동 온도
    kitchen_cool_done_c: float = 25.0          # 냉각완료 → 송풍
    kitchen_target_c: int = 22                 # 냉각 목표
    kitchen_vent_minutes: int = 30             # 송풍 유지 후 OFF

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
        return [s.strip() for s in self.control_store_allowlist.split(",") if s.strip()]

    @property
    def is_production(self) -> bool:
        return self.environment.strip().lower() in {"prod", "production"}

    @property
    def allows_dev_dashboard_auth(self) -> bool:
        return self.environment.strip().lower() in {"local", "dev", "development", "test", "testing"}

    @property
    def is_dashboard_supabase_auth_configured(self) -> bool:
        return bool(self.supabase_project_url.strip() and self.supabase_anon_key.strip())

    class Config:
        env_prefix = "TEMPIO_"
        env_file = ".env"
        extra = "ignore"
