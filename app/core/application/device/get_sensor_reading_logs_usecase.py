#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case   [폴더: application/device]
# 왜 이 레이어인가: 대시보드용 센서 측정 로그 조회라는 하나의 유스케이스를 조율한다.
#   SensorRepository 포트로 데이터를 끌어오고, "없으면 매장 미존재"라는 결과를
#   앱 예외로 번역할 뿐 — 실제 조회/저장(I/O)은 안 하고, 자기 비즈니스 규칙도 없다.
#   driving측 호출과 도메인/포트 사이의 조정자 역할이라 Use Case가 맞다.
# 의존 규칙: application → ports·domain 만 import. adapters/fastapi/sqlalchemy 직접 참조 금지.
# 경계 점검: ✅ import는 app.common.error(크로스커팅)와 app.core.ports.repository(포트)뿐.
#   레포는 SensorRepository 포트 타입으로만 주입받아 구체 어댑터를 모른다 — 의존성 역전 준수.
#═══════════════════════════════════════════════════════
"""대시보드 센서 측정 로그 조회 유스케이스.

핵심 책임:
- SensorRepository 포트를 통해 매장별 센서 측정 로그를 커서 기반으로 페이지네이션 조회.
- 조회 결과가 없음(None)을 "매장 미존재" 도메인 오류로 변환.

주요 협력자:
- 포트: app.core.ports.repository.SensorRepository (실제 DB 조회는 outbound 어댑터가 구현)
- 크로스커팅: app.common.error.AppException / DashboardErrorCode (에러 계약)
"""
from app.common.error import AppException, DashboardErrorCode
from app.core.ports.repository import SensorRepository


class GetSensorReadingLogsUsecase:
    def __init__(self, repo: SensorRepository):
        self.repo = repo

    def execute(self, store_id: str, limit: int, cursor: str | None):
        logs = self.repo.list_dashboard_sensor_reading_logs(store_id, limit, cursor)
        # None은 "빈 로그"가 아니라 "매장 자체가 없음" 신호 — 빈 리스트([])와 구분해
        # 404성 오류로 승격한다. 빈 결과는 [] 로 내려오므로 여기서 걸리지 않는다.
        if logs is None:
            raise AppException(DashboardErrorCode.DASHBOARD_STORE_NOT_FOUND)
        return logs
