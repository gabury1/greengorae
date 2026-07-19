#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case   [폴더: application/device]
# 왜 이 레이어인가: 대시보드용 '명령 로그 조회' 단일 유스케이스를 조율한다.
#   자기 비즈니스 규칙은 없고, SensorRepository 포트로 로그를 가져와(직접 I/O 안 함)
#   결과가 없으면(store 미존재) 도메인 에러로 번역하는 얇은 조정자 역할만 한다.
# 의존 규칙: application → ports·domain 만 import. 어댑터/DB/프레임워크 직접 참조 금지.
# 경계 점검: ✅ import는 common.error(크로스커팅)와 ports.repository(포트)뿐 —
#   구체 DB 클래스가 아니라 SensorRepository 인터페이스에 의존해 의존성 역전을 지킨다.
#═══════════════════════════════════════════════════════
"""대시보드 '명령 로그' 조회 유스케이스.

핵심 책임:
- store_id/limit/cursor로 커서 페이지네이션된 제어 명령 로그를 조회한다.
- 조회 결과가 None이면 '매장 없음'을 뜻하므로 도메인 에러로 변환해 상위로 던진다.

주요 협력자:
- SensorRepository (outbound 포트) — 실제 로그 저장소 조회를 위임.
- AppException / DashboardErrorCode (common) — 에러 계약.
"""
from app.common.error import AppException, DashboardErrorCode
from app.core.ports.repository import SensorRepository


class GetCommandsLogsUsecase:
    def __init__(self, repo: SensorRepository):
        self.repo = repo

    def execute(self, store_id: str, limit: int, cursor: str | None):
        logs = self.repo.list_dashboard_command_logs(store_id, limit, cursor)
        # None은 '빈 결과'가 아니라 '매장 자체가 없음' 신호 — 404성 도메인 에러로 번역.
        # (빈 로그 목록은 [] 로 내려오므로 여기서 걸리지 않음)
        if logs is None:
            raise AppException(DashboardErrorCode.DASHBOARD_STORE_NOT_FOUND)
        return logs
