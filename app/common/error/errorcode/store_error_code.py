"""매장(Store) 존재 판정 실패의 에러코드 카탈로그.

목적: 매장 존재를 스스로 확정하는 여러 application usecase·domain service가 공유하는
      "매장 없음" 실패를 던지는 코드를 한 곳에 둔다(호출자 예: member_service·
      membership_rules_service·aircon_service·hub_service·create_work_order_usecase·
      get_store_schedule_usecase·save_store_schedule_usecase — 정확한 호출자 집합은
      코드가 정본이며 이 목록은 예시일 뿐이다). 채널 이름이 붙은 에러코드를
      도메인/애플리케이션 계층이 던지면 안쪽이 바깥 채널의 어휘를 아는 셈이 되므로,
      DashboardErrorCode에서 여기로 옮겼다(D29). 이후 DeviceErrorCode·MemberErrorCode에도
      같은 이름의 중복 정의가 남아 있던 것을 걷어내고 이 카탈로그 하나로 모았다(D-통일).
      HTTP로의 실제 번역은 여전히 인바운드 어댑터의 예외 핸들러 몫이다.

  ⚠️ dashboard 읽기 저장소 3곳(postgres_device_command_repository·
     postgres_telemetry_repository·postgres_insights_repository)의 "매장 없음"
     판정은 여기로 옮기지 않았다 — 그 세 저장소가 던지는 값은
     tests/integration/test_sensor_reading_store_scope_db.py
     `test_dashboard_reads_raise_when_store_does_not_exist`(:213)가
     `DashboardErrorCode.DASHBOARD_STORE_NOT_FOUND`로 고정 단언하고 있어,
     응답 계약(code/message)을 바꾸지 않고는 옮길 수 없기 때문이다. 그래서 세
     저장소는 여전히 `DashboardErrorCode.DASHBOARD_STORE_NOT_FOUND`를 던진다
     (persistence 계층에서 이 카탈로그를 직접 던지는 곳은 없다).

핵심 책임:
- 매장 부재를 (HTTPStatus, 한글 메시지) 쌍으로 고정해, 위 application/domain
  호출자들이 같은 실패를 같은 코드로 던지게 한다.

주요 협력자:
- app.common.error.error_code.BaseErrorCode — 에러코드 기반 클래스(값 구조·동작 계약).
- http.HTTPStatus — 각 실패의 표준 HTTP 상태 매핑.

주의: 값(HTTPStatus·메시지)은 기존에 DashboardErrorCode.DASHBOARD_STORE_NOT_FOUND가
      들고 있던 것과 상태·의미가 같다 — 다만 메시지에서 채널 이름("Dashboard ")은
      걷어냈다. `DASHBOARD_STORE_NOT_FOUND`(get_store_detail_usecase·세 dashboard
      읽기 저장소가 여전히 던지는 것)는 이름이 달라 별개 코드다 — 이 카탈로그로
      흡수하지 않는다(흡수 못한 이유는 위 경고 참고). 두 코드는 같은 404·같은
      의미인데 이름·메시지("Dashboard " 유무)만 다른 잔여 중복이다 — 응답 계약상
      이름을 못 바꾸므로 은수 판단 대기(접두 제거) 목록에 둔다.
"""

from http import HTTPStatus

from app.common.error.error_code import BaseErrorCode


class StoreErrorCode(BaseErrorCode):
    STORE_NOT_FOUND = (HTTPStatus.NOT_FOUND, "매장을 찾을 수 없습니다")
