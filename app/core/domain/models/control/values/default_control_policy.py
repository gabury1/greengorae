"""domain — 신규 매장의 기본 제어정책 상수."""

from decimal import Decimal

# 신규 매장 기본 정책의 이름 표시값 — 대시보드가 "매장 대표 정책"을 사람이 읽을 이름으로 보여줄 때 쓴다.
DEFAULT_POLICY_NAME = "Dashboard Default Policy"
# 정책 모드 — AUTO_CONTROL(자동)·MONITOR_ONLY(관측만) 중 신규 매장은 자동으로 시작한다.
DEFAULT_POLICY_MODE = "AUTO_CONTROL"
# 정책 상태 — 신규 매장의 대표 정책은 바로 활성이다.
DEFAULT_POLICY_STATUS = "ACTIVE"
# 냉방 목표 온도 기본 범위·기본값·데드밴드.
DEFAULT_MIN_TARGET_TEMP_C = Decimal("24.00")
DEFAULT_MAX_TARGET_TEMP_C = Decimal("26.00")
DEFAULT_TARGET_TEMP_C = Decimal("25.00")
DEFAULT_TEMPERATURE_DEADBAND_C = Decimal("0.50")
# 에어컨에 자동 명령을 다시 보내기까지의 최소 간격(초) — 잦은 on/off로 기기를 상하게 하지 않는다.
DEFAULT_MIN_COMMAND_INTERVAL_SECONDS = 300
# True면 매장 영업시간 밖에는 자동 명령을 내지 않는다.
DEFAULT_BUSINESS_HOURS_ONLY = True
