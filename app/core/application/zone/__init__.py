"""zone 유스케이스 패키지의 공개 진입점(barrel/집약 모듈).

**엔티티 갈래로 가른다** — `zone/`(`Zone`) · `schedule/`(`ZoneSchedule`) ·
`mode/`(`ZoneOperationMode`). device 갈래가 `aircon/`·`device/`·`hub/`·`node/` 로 갈린 것과
같은 잣대다: 저장 단위가 여럿이면 폴더도 그 축으로 갈린다. 존 갈래가 오래 평면이었던 것은
개념이 `Zone` 하나뿐이었기 때문이고, 시간표(1C)와 모드가 각자 표를 갖고 서면서 축이 셋이
됐다(`control/`·`insights/` 는 아직 저장 단위가 하나라 평면이다).

에어컨 배정·해제가 `zone/` 인 것은 그 걸음이 **존의 구성**을 바꾸는 일이라서다 —
`aircons.zone_id` 를 적지만 주어는 존이고, 에어컨 자체의 수명은 `device/aircon/` 이 진다.

**하위 폴더는 배럴을 안 둔다.** 공개 진입점이 여기 하나여야 바깥이 폴더 구조를 안 배운다 —
`result/` 와 같은 규약이다.

Result 는 재수출하지 않는다 — 쓰는 쪽이 `result/` 아래 파일을 직접 가리킨다.
"""

from app.core.application.zone.zone.assign_aircon_to_zone_usecase import AssignAirconToZoneUsecase
from app.core.application.zone.zone.create_zone_usecase import CreateZoneUsecase
from app.core.application.zone.zone.delete_zone_usecase import DeleteZoneUsecase
from app.core.application.zone.zone.detach_aircon_from_zone_usecase import DetachAirconFromZoneUsecase
from app.core.application.zone.schedule.expand_feedback_usecase import ExpandFeedbackUsecase
from app.core.application.zone.zone.get_zone_detail_usecase import GetZoneDetailUsecase
from app.core.application.zone.schedule.get_zone_schedule_usecase import GetZoneScheduleUsecase
from app.core.application.zone.zone.list_zones_usecase import ListZonesUsecase
from app.core.application.zone.schedule.revert_schedule_change_usecase import RevertScheduleChangeUsecase
from app.core.application.zone.schedule.save_zone_schedule_usecase import SaveZoneScheduleUsecase
from app.core.application.zone.mode.set_zone_operation_mode_usecase import SetZoneOperationModeUsecase
from app.core.application.zone.zone.update_zone_usecase import UpdateZoneUsecase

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
