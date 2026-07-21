# ══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case   [폴더: domain/services]
# 왜 이 레이어인가: 순수 도메인 규칙(pure decide)이 아니라, DeviceRepository '포트'를
#   조율해 에어컨 CRUD 유스케이스를 완성한다. 존재검증(store_exists/find_aircon) 후
#   포트로 영속화를 위임 — 자기 비즈니스 규칙은 사실상 없고 흐름 조정이 본질.
#   포트 경유 I/O + 도메인 모델 조립 = domain/services 폴더에 있지만 역할은 Application.
# 의존 규칙: application은 ports·domain·common만 참조. 어댑터/fastapi/sqlalchemy 직접 import 금지.
# 경계 점검: ✅ import는 domain.models(Aircon/AirconWithNodes) · ports.DeviceRepository(추상 포트)
#   · common.error(크로스커팅)뿐. 구체 어댑터·ORM·프레임워크 참조 0, 영속화는 전부 포트 경유.
#   다만 '순수 도메인 서비스'가 아닌 조율자라 폴더(domain/services)와 실제 역할(Application)이
#   어긋난 배치 스멜 — 의존 화살표 위반은 아니므로 리팩터 시 core/application 이동 고려.
# ═══════════════════════════════════════════════════════
"""에어컨(Aircon) 관리 유스케이스.

목적: 대시보드에서 오는 에어컨 등록/수정/삭제/조회 요청을 처리한다.
핵심책임: 상위 존재조건(매장·에어컨 존재) 검증 후 영속화를 DeviceRepository 포트에 위임.
협력자:
  - ports.DeviceRepository : 모든 DB 접근의 유일한 통로(구현은 outbound 어댑터가 주입).
  - domain.models.device.Aircon / composite.AirconWithNodes : 반환 도메인 타입.
  - common.error.AppException/DashboardErrorCode : 검증 실패를 도메인 무관 에러코드로 표현.
"""

from decimal import Decimal
from uuid import UUID

from app.common.error import AppException, DashboardErrorCode
from app.core.domain.models.device import Aircon
from app.core.domain.models.composite import AirconWithNodes
from app.core.ports.device_repository import DeviceRepository


class AirconService:
    def __init__(self, repo: DeviceRepository):
        # 구체 DB 클래스가 아닌 포트 추상만 주입받아 의존성 역전을 유지.
        self.repo = repo

    def create(
        self,
        store_id: UUID,
        name: str,
        brand: str,
        protocol: str,
        rated_kw: Decimal,
        model: str | None = None,
        install_location: str | None = None,
    ) -> Aircon:
        # 부모 매장이 없으면 삽입 자체가 무의미(FK 고아 방지) — 삽입 전 선검증.
        if not self.repo.store_exists(store_id):
            raise AppException(DashboardErrorCode.STORE_NOT_FOUND)
        return self.repo.insert_aircon(store_id, name, brand, protocol, rated_kw, model, install_location)

    def update(self, store_id: UUID, aircon_id: UUID, fields: dict) -> Aircon:
        # store_id로 스코프한 조회 — 다른 매장의 에어컨을 수정하지 못하도록 소유권 경계 검증.
        if self.repo.find_aircon(store_id, aircon_id) is None:
            raise AppException(DashboardErrorCode.AIRCON_NOT_FOUND)
        return self.repo.update_aircon(store_id, aircon_id, fields)

    def delete(self, store_id: UUID, aircon_id: UUID) -> None:
        # 삭제도 매장 스코프로 존재확인 후 진행(타 매장 리소스 삭제 차단).
        if self.repo.find_aircon(store_id, aircon_id) is None:
            raise AppException(DashboardErrorCode.AIRCON_NOT_FOUND)
        self.repo.delete_aircon(aircon_id)

    def get_detail(self, store_id: UUID, aircon_id: UUID) -> AirconWithNodes | None:
        # 조회는 예외 없이 None 패스스루 — 존재판정을 호출측(어댑터)에 위임.
        return self.repo.find_aircon_with_nodes(store_id, aircon_id)

    def list_by_store(self, store_id: UUID) -> list[AirconWithNodes]:
        return self.repo.find_aircons_with_nodes(store_id)
