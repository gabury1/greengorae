"""존 시간표가 바뀐 이력 한 줄.

전환점 하나가 언제 어떻게 바뀌었는지를 담는다. `zone_schedule_changes` 테이블 한 행에
대응하고 `id` 로 동일성이 정해지며, 낸 뒤로는 안 바뀌는 불변 이력이라 전이 메서드가 없다
(`ComfortFeedback` 과 같은 모양이다).

**이 표가 지는 것은 되돌리기와 추적이다.** 로그(Loki)로 대신하지 않는 근거가 거기 있다 —
로그는 유실될 수 있고 *"이건 이미 되돌렸다"* 는 상태를 못 가진다. 유실 한 건이 곧 같은
묶음을 두 번 무는 일이다.

NOTE **`group_id` 는 되돌리기 묶음이다.** 확장(*"같은 온도인 다른 시간대도 같이 바꿀까요"*)을
쓰면 전환점 여럿이 한꺼번에 바뀌고, 되돌리기는 *"마지막 1건만 되돌린다 — 확장까지 한 건이면
묶음째"* 다. 이 칸이 없으면 되돌릴 때 *"그 확장에 뭐가 포함됐더라"* 를 시각 근처로 추측해야
하고, 추측이 빗나가면 안 물어야 할 전환점을 무른다. **단건도 자기 그룹을 가진다** — 그래야
되돌리기가 *"묶음이면 이렇게, 단건이면 저렇게"* 로 갈리지 않고 `group_id` 로 긁는 한 갈래로
끝난다. 갈래가 둘이면 그중 덜 밟히는 쪽이 조용히 썩는다.

**좌표는 FK 가 아니라 값 복사다.** `iso_weekday`·`at` 은 `zone_schedules` 를 가리키는 참조가
아니라 그 시점 좌표를 그대로 베낀 값이다 — 저장이 통짜 교체라 매 저장마다 delete + insert 가
일어나서, 참조로 걸면 방금 남긴 이력이 다음 저장에 딸려 사라진다. 전환점이 지워져도 이력은
남아야 한다(`work_order_devices` 가 같은 스냅샷 패턴이다).

**`store_id` 는 필수고 `zone_id` 는 비어도 된다** — `comfort_feedback` 과 같은 패턴이다.
존이 지워지면 귀속이 풀리는데 매장 귀속이 늘 남으므로 행이 미아가 되지 않는다. 그래서 존
삭제 슬롯(`PostgresZoneRepository.delete`)이 이 참조를 먼저 풀어야 한다.

**이 타입은 `AppException` 을 던지지 않는다** — `Zone`·`ZoneSchedule`·`ZoneOperationMode` 와
같은 자리·같은 근거다. 값 규칙은 `ValueError` 로 세우고, 그것을 채널 어휘로 옮기는 것은
유즈케이스 몫이다.

**만드는 팩토리를 두지 않는다.** 근거는 둘이다. 하나, `group_id` 는 형제 행과 **공유하는**
값이라 한 인스턴스가 정할 수 없다 — 확장이 만드는 것은 행 하나가 아니라 같은 묶음을 든 여러
행이고, 그 묶음을 쥐는 것은 창구다. 둘, 점유자 없는 팩토리를 먼저 두면 다음 사람이 그것을
집어들어 언제 쓰는지 아무도 안 물은 채 쓴다(`ZoneOperationMode`·`Zone.activate` 가 같은
문장을 적어 뒀다).
"""

from __future__ import annotations

from datetime import datetime, time
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core.domain.models.zone.enums.schedule_change_cause import ScheduleChangeCause
from app.core.domain.models.zone.enums.schedule_change_kind import ScheduleChangeKind
from app.core.domain.models.zone.schedule import MAX_ISO_WEEKDAY, MIN_ISO_WEEKDAY


class ZoneScheduleChange(BaseModel):
    """시간표 전환점 하나가 바뀐 이력 — `id` 로 식별된다.

    한 인스턴스는 형제 행을 못 보므로 *"이 묶음이 이미 물렸나"* 는 여기서 답하지 않는다.
    그 판정은 같은 `group_id` 의 행 전부를 함께 받는 되돌리기 창구가 진다.
    """

    # 둘 다 pydantic 기본이 off다. 끄면 기본값과 대입이 검증을 건너뛴다.
    # 남긴 이력은 안 바뀌므로 대입 경로가 없지만, 켜 두는 쪽이 다른 엔티티와 같은 계약이다.
    model_config = ConfigDict(validate_default=True, validate_assignment=True)

    id: UUID
    # 되돌리기 묶음. 단건도 자기 그룹을 가진다(위 docstring).
    group_id: UUID

    # 매장 귀속은 늘 남는다 — 존이 지워져도 이력이 미아가 안 되는 근거다.
    store_id: UUID
    zone_id: UUID | None = None

    # 바뀐 전환점의 좌표. 시간표와 같은 어휘라 범위 상수를 그 파일에서 받아 온다 —
    # 여기서 숫자를 다시 적으면 두 자리가 갈린다(`schedule.py` 가 상수를 소유한다).
    # 저장 CHECK(`ck_zone_schedule_changes_weekday`)가 같은 범위를 들고 있어, 이 제약을
    # 어긴 행은 애초에 앉지 못한다 — 그래서 필드 제약으로 걸어도 옛 행이 복원에서 안 터진다.
    iso_weekday: int = Field(ge=MIN_ISO_WEEKDAY, le=MAX_ISO_WEEKDAY)  # 1=월 … 7=일
    at: time

    kind: ScheduleChangeKind  # 어휘의 정본은 `ScheduleChangeKind` — 저장 CHECK 가 거기서 조립된다

    # **범위를 안 건다.** `ZoneSchedule.setpoint_c` 와 갈리는 자리다: 저쪽은 저장 CHECK 가
    # 같은 범위(18~30)를 들고 있어 어긴 행이 못 앉지만, 이력 표에는 그 CHECK 가 없다.
    # 안전 범위가 나중에 좁아지면 범위 밖 옛 값을 든 이력이 복원 경로에서 통째로 터져
    # 추적 목록이 통으로 죽는다(`Device.MAX_LENGTHS` 가 같은 근거를 적어 뒀다).
    # None 은 끄기다 — `kind` 와 함께 읽어야 "끄기로 바꿨다" 와 "지웠다" 가 갈린다.
    before_c: int | None = None
    after_c: int | None = None

    cause: ScheduleChangeCause  # 어휘의 정본은 `ScheduleChangeCause`

    # 누른 사람. 이관(`MIGRATION`)이 만든 행에는 값이 없다.
    actor_member_id: UUID | None = None
    created_at: datetime

    @model_validator(mode="after")
    def validate_timezone_aware(self) -> ZoneScheduleChange:
        """`created_at` 이 aware 인지 본다 — naive 는 도메인에 안 들인다.

        **저장 CHECK 가 이 규칙을 안 막는다**(`timestamptz` 컬럼은 naive 를 받아 서버 로컬시간
        가정으로 해석한다). 이 축은 추적 목록의 정렬 축이자 되돌리기가 *"마지막 1건"* 을 고르는
        축이라, 한 벌이라도 다른 가정으로 해석되면 목록 순서가 뒤집히고 엉뚱한 묶음이 물린다
        (`ZoneOperationMode`·`ControlOverride` 가 같은 근거로 같은 방벽을 든다).

        Raises:
            ValueError: `created_at` 에 tzinfo 가 없으면.
        """
        if self.created_at.tzinfo is None:
            raise ValueError("created_at must be timezone-aware (naive datetime 금지)")
        return self
