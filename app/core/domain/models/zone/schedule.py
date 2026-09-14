"""domain · Entity — 존 시간표의 전환점 하나.

*"이 요일 이 시각부터 몇 도"* 하나를 담는다. 하루를 30분 격자로 잘라 모든 칸에 값을 채우지
않고 **값이 바뀌는 지점만** 적는다 — 격자에는 `06:50` 이 없어서 사장님이 말한 시각이 저장
형태 때문에 조용히 반올림됐고, *"말한 값을 그대로 쏜다"* 는 이 시스템의 전제가 거기서 깨졌다.
전환점 하나가 곧 다음 전환점까지의 구간이다.

**자연키가 식별자다** — `(zone_id, iso_weekday, at)` 이 그대로 PK 이고 채번 `id` 가 없다.
`Device` 가 같은 모양이고(그쪽은 MAC), 그 파일이 *"PK 가 자연키라 채번이 없다"* 고 적어 뒀다.
만들 식별자가 없으므로 이 레포의 다른 엔티티가 가진 `provision()` 류 팩토리도 여기엔 없다 —
없는 것이 누락이 아니라 결정이다. 근거는 둘이다: 이 전환점을 가리키는 FK 가 없고(이력은
좌표를 FK 가 아니라 값으로 복사한다), 좌표 자체가 그 존 안에서 유일해 채번이 더할 것이 없다.

**`setpoint_c is None` 이 곧 "끄기" 다** — 별도 플래그를 두지 않는다. 그리고 **각 요일은
00:00 에 꺼진 상태로 시작한다**: 앞선 전환점이 없는 시각은 끄기다(그 판정은 이 타입이 아니라
`zone_schedule_service` 가 진다 — 목록 전체를 봐야 답이 나온다). 그래서 자정을 넘기는 표현이
없고, **24시간 영업 매장은 이 모델로 못 담는다**.

**이 타입은 `AppException` 을 던지지 않는다** — `Zone` 과 같은 자리·같은 근거다. 값 규칙은
`ValueError` 로 세우고, 그것을 채널 어휘로 옮기는 것은 유즈케이스 몫이다.

- 불변식 셋을 필드가 진다: `iso_weekday` 가 1~7 일 것 · `at` 이 `datetime.time` 일 것 ·
  `setpoint_c` 가 `None` 이거나 안전 범위 안일 것.
- **범위 상수를 이 파일이 소유한다** — 판정과 같은 자리에 있어야 둘이 안 갈린다
  (`TemperatureRange` 가 같은 이유로 같은 모양이다). 값을 넣는 채널이 넷이라(운영자 창구 ·
  점주 창구 · 이관 · 피드백) 상한을 DTO 에 두면 규칙이 채널 수만큼 갈린다.
"""

from __future__ import annotations

from datetime import time
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

# 사장님이 고를 수 있는 설정 온도의 아래·위. `control_policies` 의 안전 한계
# (`MIN/MAX_SAFE_TARGET_TEMP_C` = 16~30)와는 다른 값이고 합치지 않는다 — 저쪽은 자동제어가
# 겨눌 수 있는 물리 한계고, 이쪽은 사람이 예약으로 적는 값의 상식 범위다.
MIN_SETPOINT_C = 18
MAX_SETPOINT_C = 30

# 1=월 … 7=일. 레포가 이미 쓰는 말이다(`isoweekday`). Postgres 의 `dow` 는 0=일이라 한 칸
# 밀리는데, 두 규약이 한 코드베이스에 섞이면 요일이 하루씩 어긋난 채 조용히 돈다.
MIN_ISO_WEEKDAY = 1
MAX_ISO_WEEKDAY = 7


class ZoneSchedule(BaseModel):
    """존 시간표의 전환점 하나 — `(zone_id, iso_weekday, at)` 로 식별된다.

    같은 존 같은 요일 같은 시각에 두 값이 못 생기는 것은 이 타입이 아니라 PK 가 진다
    (`pk_zone_schedules`). 한 인스턴스는 형제를 못 보므로 목록 안 충돌 판정은 도메인
    서비스가 아니라 저장소가 존 락 안에서 진다(`ZoneScheduleRepository` 모듈 docstring).
    """

    # 둘 다 pydantic 기본이 off다. 끄면 기본값과 대입이 검증을 건너뛴다.
    # `setpoint_c` 는 기본값이 있고(끄기), 피드백이 그 값을 대입으로 ±1℃ 씩 밀 자리다 —
    # 끄면 그 대입이 범위 밖 값을 그대로 저장한 채 저장으로 나간다.
    model_config = ConfigDict(validate_default=True, validate_assignment=True)

    # **범위를 필드 제약으로 건다 — 여기서는 `model_validator` 가 아니다.**
    # `validate_assignment` 를 켠 모델에서 `model_validator(mode="after")` 는 대입을 **먼저
    # 저장하고** 나서 돌아, 거절해도 범위 밖 값이 인스턴스에 남는다(예외를 삼킨 호출부가 그
    # 값을 그대로 저장으로 내보낸다). 필드 제약은 저장하기 전에 거절해서 그 창이 없다.
    #
    # NOTE `Device.MAX_LENGTHS` 가 "필드 제약을 걸지 마라" 고 적은 것과 어긋나지 않는다 —
    # 그쪽 근거는 상한 밖 옛 행이 복원 경로에서 통째로 터진다는 것인데, 이 둘은 저장 CHECK
    # (`ck_zone_schedules_weekday` · `ck_zone_schedules_temp`)가 같은 범위를 들고 있어
    # 제약을 어긴 행이 애초에 저장되지 못한다.
    zone_id: UUID
    iso_weekday: int = Field(ge=MIN_ISO_WEEKDAY, le=MAX_ISO_WEEKDAY)  # 1=월 … 7=일
    at: time  # 전환 시각. `06:50` 도 `07:09` 도 그대로 들어간다

    # None 은 끄기라 범위를 재지 않는다 — 재면 "끄기" 를 표현할 값이 사라진다.
    setpoint_c: int | None = Field(default=None, ge=MIN_SETPOINT_C, le=MAX_SETPOINT_C)
