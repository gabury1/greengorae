#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case   [폴더: application/store]
# 왜 이 레이어인가: 매장 상세 조회라는 단일 유스케이스를 조율한다. 자기 비즈니스 규칙은
#   없고, SensorRepository 포트로 데이터를 얻어와 '없으면 도메인 에러로 승격'하는 흐름 제어만
#   담당한다. 직접 I/O(DB/HTTP)를 하지 않고 포트 계약에만 의존 → driving측과 도메인 사이 조정자.
# 의존 규칙: application → ports·domain 만 import. adapters·fastapi·sqlalchemy 직접 import 금지.
# 경계 점검: ✅ import는 포트(app.core.ports.repository)와 크로스커팅(app.common.error)뿐.
#   구체 리포지토리 구현이 아니라 SensorRepository 인터페이스에만 의존해 의존성 역전을 지킨다.
#═══════════════════════════════════════════════════════
"""매장 상세 조회 유스케이스.

목적: 대시보드용 매장 상세 정보를 조회하고, 존재하지 않으면 표준 에러로 변환한다.
핵심 책임:
  - SensorRepository 포트를 통해 대시보드 매장 상세를 가져온다.
  - 결과가 없으면 DASHBOARD_STORE_NOT_FOUND 도메인 에러로 승격시킨다.
주요 협력자:
  - 포트: SensorRepository.get_dashboard_store_detail (실제 조회는 outbound 어댑터가 구현)
  - 크로스커팅: AppException / DashboardErrorCode (공통 에러 표현)
"""
from app.common.error import AppException, DashboardErrorCode
from app.core.ports.repository import SensorRepository


class GetStoreDetailUsecase:
    def __init__(self, repo: SensorRepository):
        self.repo = repo

    def execute(self, store_id: str):
        detail = self.repo.get_dashboard_store_detail(store_id)
        # None을 그대로 반환하지 않고 에러로 승격 — 상위(inbound 어댑터)가 404 등으로
        # 일관되게 매핑할 수 있도록, '없음'을 이 조정 지점에서 명시적 실패로 확정한다.
        if detail is None:
            raise AppException(DashboardErrorCode.DASHBOARD_STORE_NOT_FOUND)
        return detail
