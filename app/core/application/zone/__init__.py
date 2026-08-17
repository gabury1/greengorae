"""zone 유스케이스 패키지의 공개 진입점(barrel/집약 모듈).

**평면 폴더다** — 개념이 존 하나뿐이라 하위 갈래를 만들 근거가 없다(`insights/`·`control/`
선례). device 갈래가 `aircon/`·`hub/`·`node/` 로 갈린 것은 그 안에 엔티티가 셋이어서다.

Result 는 재수출하지 않는다 — 쓰는 쪽이 `result/` 아래 파일을 직접 가리킨다.
"""

from app.core.application.zone.assign_aircon_to_zone_usecase import AssignAirconToZoneUsecase
from app.core.application.zone.create_zone_usecase import CreateZoneUsecase
from app.core.application.zone.delete_zone_usecase import DeleteZoneUsecase
from app.core.application.zone.detach_aircon_from_zone_usecase import DetachAirconFromZoneUsecase
from app.core.application.zone.get_zone_detail_usecase import GetZoneDetailUsecase
from app.core.application.zone.list_zones_usecase import ListZonesUsecase
from app.core.application.zone.update_zone_usecase import UpdateZoneUsecase

__all__ = [
    "AssignAirconToZoneUsecase",
    "CreateZoneUsecase",
    "DeleteZoneUsecase",
    "DetachAirconFromZoneUsecase",
    "GetZoneDetailUsecase",
    "ListZonesUsecase",
    "UpdateZoneUsecase",
]
