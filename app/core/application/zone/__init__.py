"""zone 유스케이스 패키지의 공개 진입점(barrel/집약 모듈).

**엔티티 갈래를 안 만든다** — 개념이 존 하나뿐이라 나눌 축이 없다(`control/` 이 같은 모양.
`insights/` 도 유즈케이스는 평면이고 `helpers/` 하나만 든다 — 이 폴더의 `result/` 처럼 엔티티
갈래가 아니다). device 갈래가 `aircon/`·`device/`·`hub/`·`node/` 로 갈린 것은 그 안에 엔티티가
넷이어서다.

Result 는 재수출하지 않는다 — 쓰는 쪽이 `result/` 아래 파일을 직접 가리킨다.
"""

from app.core.application.zone.assign_aircon_to_zone_usecase import AssignAirconToZoneUsecase
from app.core.application.zone.create_zone_usecase import CreateZoneUsecase
from app.core.application.zone.delete_zone_usecase import DeleteZoneUsecase
from app.core.application.zone.detach_aircon_from_zone_usecase import DetachAirconFromZoneUsecase
from app.core.application.zone.expand_feedback_usecase import ExpandFeedbackUsecase
from app.core.application.zone.get_zone_detail_usecase import GetZoneDetailUsecase
from app.core.application.zone.get_zone_schedule_usecase import GetZoneScheduleUsecase
from app.core.application.zone.list_zones_usecase import ListZonesUsecase
from app.core.application.zone.revert_schedule_change_usecase import RevertScheduleChangeUsecase
from app.core.application.zone.save_zone_schedule_usecase import SaveZoneScheduleUsecase
from app.core.application.zone.set_zone_operation_mode_usecase import SetZoneOperationModeUsecase
from app.core.application.zone.update_zone_usecase import UpdateZoneUsecase

__all__ = [
    "AssignAirconToZoneUsecase",
    "CreateZoneUsecase",
    "DeleteZoneUsecase",
    "DetachAirconFromZoneUsecase",
    "ExpandFeedbackUsecase",
    "GetZoneDetailUsecase",
    "GetZoneScheduleUsecase",
    "ListZonesUsecase",
    "RevertScheduleChangeUsecase",
    "SaveZoneScheduleUsecase",
    "SetZoneOperationModeUsecase",
    "UpdateZoneUsecase",
]
