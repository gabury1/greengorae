"""제어(control) 도메인 값객체 — 신규 매장의 기본 제어정책 상수.

정본 C `StoreRepository.create`(매장 생성 — 구 `provision`·`create_store`)가 매장 행과 같은
트랜잭션으로 써야 하는 최초
제어정책 값이다. 그 원자적 쓰기 자체는 저장소(postgres_store_repository.py)가
계속 진다 — 매장 행과 정책 행이 한 커밋으로 함께 존재해야 한다는 요구가 있어
별도 저장소로 쪼개면 두 커밋이 갈린다. 하지만 "무엇을 기본값으로 삼는가"는
저장 기술이 아니라 업무 규칙이므로, 그 값의 정본은 여기(도메인)가 쥐고
저장소는 참조만 한다.

- 냉방 목표 범위 24.00~26.00℃·기본 25.00℃·데드밴드 0.50℃는 TemperatureRange의
  물리 안전 한계(16.0~30.0℃, MIN/MAX_SAFE_TARGET_TEMP_C)보다 좁은, 신규 매장의
  "운영 시작 기본값"이다 — 안전 한계 자체를 바꾸지 않는다.
- min_command_interval_seconds(최소 명령 간격)·business_hours_only(영업시간 내에서만
  자동 명령)도 같은 성격의 초기값이다.
"""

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
