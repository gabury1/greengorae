"""에어컨 필드 수정 유스케이스."""

from datetime import datetime
from typing import Callable
from uuid import UUID

from app.common.clock import utc_now
from app.core.domain.services.device.aircon_service import AirconService
from app.core.application.device.aircon.aircon_audit import emit_aircon_audit
from app.core.application.device.result import AirconDetailResult
from app.core.domain.models.auth.values.session import DashboardSession
from app.core.domain.models.device.aircon import Aircon


class UpdateAirconUsecase:
    """에어컨 필드 수정 유즈케이스.

    실행 흐름:
        1. 들어온 `fields` 를 엔티티 메서드 호출로 번역한다(아래 `_mutate`).
        2. 저장소 U 가 대상을 잠그고 → 엔티티로 복원해 → 그 콜백을 먹이고 → 통짜로 되쓴다.

    **dict → 콜백 번역이 일어나는 자리가 여기 하나다.** 라우터가 엔티티 메서드를
    직접 부르기 시작하면 wire 계약 테스트의 스텁 지점(`get_update_aircon_usecase`)이
    무의미해지고, 도메인 서비스가 dict 를 들면 화이트리스트가 되살아난다.

    `in fields` 가 곧 `exclude_unset` 의 "보냈나"다 — `.get()` 만 쓰면 명시적 null 과
    생략이 뭉개진다(`{"model": null}` = 비우기 vs `{}` = 안 보냄).

    FIXME(계약 강화): `fields: dict`를 타입 있는 값객체로 바꾸기.
      (1) 시그니처가 계약을 말하지 않는다 — **해소.** 허용 키는 이제 이 파일의 번역
          한 곳에서 읽히고, `Aircon.MUTABLE_FIELDS` 문자열 튜플은 사라졌다.
      (3) 뚫렸을 때 실패가 침묵이다 — **해소.** 저장소의 "빈 SET → 현재 상태 200"
          분기가 사라졌다. 다만 아는 키가 하나도 없으면 값이 안 바뀐 채 UPDATE 가
          한 번 도는 것은 그대로다(관측상 200으로 같고, 쓰기 1회가 는다).
      (2) 방어가 HTTP 경계 한 겹뿐이라, 다른 채널(MQTT·배치·CLI)이 usecase를 직접
          호출하는 순간 검증이 0이 된다 — **남는다.** `UpdateAirconRequest`
          (extra="forbid")가 그 한 겹이다.
      방향 — 부분수정 값객체(필드별 UNSET 센티널로 "안 보냄"과 "명시적 null"을 구분)를
      두고 라우터~usecase 시그니처를 그 타입으로 교체.
      (2026-07-22 은수와 확인, 2026-07-31 정본 CRUD 전환에서 (1)(3) 해소)
    """

    def __init__(
        self,
        aircon_service: AirconService,
        clock: Callable[[], datetime] = utc_now,
    ):
        # 도메인 서비스를 생성자 주입 — 유스케이스는 구현 세부를 모르고 계약에만 의존.
        # 시각은 여기서 읽는다(선례: logout_usecase). 도메인 서비스·엔티티는 시계를
        # 모르고 `now` 를 받기만 한다 — clock 이 두 레이어에 생기면 다음 엔티티가
        # 어느 쪽을 베낄지 모른다.
        self._aircon_service = aircon_service
        self._clock = clock

    def execute(
        self, admin: DashboardSession, store_id: UUID, aircon_id: UUID, fields: dict
    ) -> AirconDetailResult:
        """에어컨 필드 일부를 고친다.

        Args:
            admin: 고치는 관리자. `member_id` 가 감사에 실린다.
            store_id, aircon_id: 대상. 매장 경계는 저장소의 잠그는 SELECT 가 진다.
            fields: 보낸 키만 담긴 부분 수정 본문. `in fields` 가 곧 "보냈나" 다.

        Returns:
            수정된 에어컨의 화면 모양.
        """
        now = self._clock()

        def _mutate(aircon: Aircon) -> None:
            # 엔티티 메서드만 부른다 — 이 콜백이 도는 동안 대상 행의 락이 유지된다.
            # 저장소 조회나 MQTT 발행을 여기 넣으면 그 왕복만큼 락이 잡힌다.
            if "name" in fields or "brand" in fields:
                aircon.change_profile(name=fields.get("name"), brand=fields.get("brand"), now=now)
            if "model" in fields:
                aircon.change_model(fields["model"], now=now)
            if "install_location" in fields:
                aircon.change_install_location(fields["install_location"], now=now)

        # 1. 잠그고 → 복원하고 → 위 콜백을 먹이고 → 통짜로 되쓴다(저장소 U 슬롯).
        aircon = self._aircon_service.update(store_id, aircon_id, _mutate)
        # 2. 감사. **무엇을 바꿨는지**까지 남긴다 — "수정됨" 만으로는 사후 추적이 안 된다.
        emit_aircon_audit(
            event="aircon_updated",
            message="에어컨 수정",
            admin=admin,
            store_id=store_id,
            aircon_id=aircon_id,
            changed=sorted(fields),
        )
        return AirconDetailResult.of(aircon)
