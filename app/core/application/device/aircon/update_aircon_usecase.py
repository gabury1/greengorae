"""에어컨 필드 수정 유스케이스."""

from uuid import UUID
from app.core.domain.services.device.aircon_service import AirconService
from app.core.domain.models.device.aircon import Aircon


class UpdateAirconUsecase:
    """에어컨 필드 수정 유즈케이스.

    실행 흐름:
        1. 매장 소속 검증 (AirconService.update 내부의 find_aircon)
        2. 제공된 필드만 부분 수정 후 반환

    FIXME(계약 강화): `fields: dict`를 타입 있는 값객체로 바꾸기.
      현재 문제 — 오늘 터지는 버그는 아니다(실사용 호출처가 라우터 하나뿐이고
      UpdateAirconRequest가 extra="forbid"로 오타 키를 422로 막는다). 다만:
      (1) 시그니처가 계약을 말하지 않는다. 허용 키를 알려면 라우터 DTO와
          Aircon.MUTABLE_FIELDS 두 곳을 찾아야 하고, usecase·service·port 세 레이어가
          전부 맨 dict를 들고 다닌다.
      (2) 방어가 HTTP 경계 한 겹뿐이라, 다른 채널(MQTT·배치·CLI)이 usecase를 직접
          호출하는 순간 검증이 0이 된다. "usecase는 HTTP 밖에서도 호출 가능해야 한다"는
          원칙대로 쓰는 순간 방어가 사라지는 구조.
      (3) 뚫렸을 때 실패가 침묵이다 — 모르는 키만 오면 저장소가 에러 대신 현재 상태를
          성공으로 반환한다(postgres_device_repository.update_aircon 참조).
      방향 — domain/models/device.py에 부분수정 값객체(예: AirconUpdate, 필드별
      UNSET 센티널로 "안 보냄"과 "명시적 null"을 구분)를 두고 usecase·service·port
      시그니처를 그 타입으로 교체. 그러면 Aircon.MUTABLE_FIELDS 문자열 튜플이
      필요 없어진다 — 타입 자체가 allowlist가 되므로.
      (2026-07-22 은수와 확인, device 도메인 재방문 때 처리)
    """

    def __init__(self, aircon_service: AirconService):
        # 도메인 서비스를 생성자 주입 — 유스케이스는 구현 세부를 모르고 계약에만 의존.
        self._aircon_service = aircon_service

    def execute(self, store_id: UUID, aircon_id: UUID, fields: dict) -> Aircon:
        # 조율 지점: 소속 검증·부분병합 규칙 전부 도메인 서비스로 위임(여기선 판단 없음).
        return self._aircon_service.update(store_id, aircon_id, fields)
