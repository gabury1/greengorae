"""control 유스케이스 패키지의 공개 진입점.

목적: 제어(control) 관련 애플리케이션 유스케이스들을 한곳에서 노출해
상위(주로 inbound 어댑터·DI 배선)가 개별 모듈 경로를 몰라도 되게 한다.
핵심 책임: 심볼 re-export만 — 인스턴스화·조율·I/O 없음.
주요 협력자: GetControlStatusUsecase(제어 상태 조회), ManualControlUsecase(수동 제어),
DispatchZoneScheduleUsecase(존 시간표 전환점 발사 — 5분 틱이 부른다).

- ManageOverrideUsecase는 「사용처 0 경로 정리」(작업 R, 2026-07-27)로 철거됐다 —
  control_override 계열(도메인·포트·저장소)이 전부 없어져 조율할 대상이 없다.
"""

from app.core.application.control.dispatch_zone_schedule_usecase import DispatchZoneScheduleUsecase
from app.core.application.control.get_control_status_usecase import GetControlStatusUsecase
from app.core.application.control.manual_control_usecase import ManualControlUsecase

# __all__: `from ...control import *` 시 노출 심볼을 못박아 패키지의 공개 계약을
# 명시한다(내부 헬퍼가 새어나가지 않게).
__all__ = [
    "DispatchZoneScheduleUsecase",
    "GetControlStatusUsecase",
    "ManualControlUsecase",
]
