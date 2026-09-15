"""존 시간표가 바뀐 이력 한 줄.

전환점 하나가 언제 어떻게 바뀌었는지를 담는다. `zone_schedule_changes` 테이블 한 행에
대응하고 `id` 로 동일성이 정해지며, 낸 뒤로는 안 바뀌는 불변 이력이라 전이 메서드가 없다
(`ComfortFeedback` 과 같은 모양이다).

**이 표가 지는 것은 추적이다** — *"이 시간표가 왜 이 값이 됐나"* 에 답한다. 로그(Loki)로
대신하지 않는 근거가 거기 있다: 로그는 유실될 수 있고, 유실 한 건이 곧 답할 수 없는 물음
하나다. 이 제품의 병이 정확히 *"왜 이렇게 됐는지 설명 못 함"* 이다.

NOTE **`group_id` 는 한 번의 저장이 남긴 행들을 묶는다.** 확장(*"같은 온도인 다른 시간대도
같이 바꿀까요"*)을 쓰면 전환점 여럿이 한꺼번에 바뀌고, 시간표 편집도 한 요청이 여러 칸을
고친다. 이 칸이 없으면 추적 화면이 *"그 확장에 뭐가 포함됐더라"* 를 시각 근처로 추측해야
하고, 확장 창구도 *"이 묶음이 그 존의 마지막인가"* 를 물을 손잡이를 잃는다. **단건도 자기
그룹을 가진다** — 그래야 읽는 쪽이 *"묶음이면 이렇게, 단건이면 저렇게"* 로 갈리지 않고
`group_id` 로 긁는 한 갈래로 끝난다. 갈래가 둘이면 그중 덜 밟히는 쪽이 조용히 썩는다.

**좌표가 전·후 두 벌이다.** 전환점을 다른 시각으로 옮기는 편집이 한 행으로 오므로 한 벌로는
*"어디서 어디로"* 를 못 적는다. 한쪽이 통째로 비어 있는 것이 생성(`before` 없음)·삭제
(`after` 없음)이고, 둘 다 있고 다른 것이 이동이다.

**그 좌표는 FK 가 아니라 값 복사다.** `zone_schedules` 를 가리키는 참조가 아니라 그 시점
좌표를 그대로 베낀 값이다 — 참조로 걸면 전환점을 지우는 편집이 그 이력까지 데려가거나
(CASCADE) 삭제 자체를 막는다(NO ACTION). **전환점이 지워져도 이력은 남아야 한다**
(`work_order_devices` 가 같은 스냅샷 패턴이다).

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


Coordinate = tuple[int, time]


def kind_of(before: Coordinate | None, after: Coordinate | None) -> ScheduleChangeKind:
    """좌표 두 벌이 말하는 어휘. 두 소비처가 같은 잣대를 쓰게 하는 자리다.

    `ZoneScheduleWriteService` 가 자기가 방금 한 일의 좌표로 새 행의 `kind` 를 정하고,
        `ZoneScheduleChange` 의 검증기가 넘어온 `kind` 를 같은 잣대로 대조한다. 두 자리가 갈리면
        추적 목록이 실제로 일어난 일과 다른 이름을 싣는다.

        Raises:
            ValueError: 양쪽이 다 비면. 아무 일도 안 일어난 이력이라 부를 이름이 없다.
    """
    if before is None and after is None:
        raise ValueError("좌표가 전·후 모두 비어 있습니다 — 아무 일도 안 일어난 이력입니다")
    if before is None:
        return ScheduleChangeKind.CREATED
    if after is None:
        return ScheduleChangeKind.DELETED
    return ScheduleChangeKind.UPDATED if before == after else ScheduleChangeKind.MOVED


class ZoneScheduleChange(BaseModel):
    """시간표 전환점 하나가 바뀐 이력 — `id` 로 식별된다.

    한 인스턴스는 형제 행을 못 보므로 *"이 묶음이 이미 확장됐나"* 는 여기서 답하지 않는다.
    그 판정은 같은 `group_id` 의 행 전부를 함께 받는 확장 창구가 진다.
    """

    # 둘 다 pydantic 기본이 off다. 끄면 기본값과 대입이 검증을 건너뛴다.
    # 남긴 이력은 안 바뀌므로 대입 경로가 없지만, 켜 두는 쪽이 다른 엔티티와 같은 계약이다.
    model_config = ConfigDict(validate_default=True, validate_assignment=True)

    id: UUID
    # 한 번의 저장이 남긴 행들의 묶음. 단건도 자기 그룹을 가진다(위 docstring).
    group_id: UUID

    # 매장 귀속은 늘 남는다 — 존이 지워져도 이력이 미아가 안 되는 근거다.
    store_id: UUID
    zone_id: UUID | None = None

    # 바뀐 전환점의 좌표 — **전·후 두 벌이다.** 전환점을 다른 시각으로 옮기는 편집이 한
    # 행으로 오므로 한 벌로는 "어디서 어디로" 를 못 적는다. 한쪽이 통째로 비어 있는 것이
    # 생성(`before` 없음)·삭제(`after` 없음)이고, 둘 다 있고 다른 것이 이동이다.
    #
    # 시간표와 같은 어휘라 범위 상수를 그 파일에서 받아 온다 — 여기서 숫자를 다시 적으면
    # 두 자리가 갈린다(`schedule.py` 가 상수를 소유한다). 저장 CHECK
    # (`ck_zone_schedule_changes_weekday`)가 같은 범위를 들고 있어, 이 제약을 어긴 행은
    # 애초에 저장되지 못한다 — 그래서 필드 제약으로 걸어도 옛 행이 복원에서 안 터진다.
    before_iso_weekday: int | None = Field(default=None, ge=MIN_ISO_WEEKDAY, le=MAX_ISO_WEEKDAY)
    before_at: time | None = None
    after_iso_weekday: int | None = Field(default=None, ge=MIN_ISO_WEEKDAY, le=MAX_ISO_WEEKDAY)
    after_at: time | None = None

    kind: ScheduleChangeKind  # 어휘의 정본은 `ScheduleChangeKind` — 저장 CHECK 가 거기서 조립된다

    # **범위를 안 건다.** `ZoneSchedule.setpoint_c` 와 갈리는 자리다: 저쪽은 저장 CHECK 가
    # 같은 범위(18~30)를 들고 있어 어긴 행이 못 저장되지만, 이력 표에는 그 CHECK 가 없다.
    # 안전 범위가 나중에 좁아지면 범위 밖 옛 값을 든 이력이 복원 경로에서 통째로 터져
    # 추적 목록이 통으로 죽는다(`Device.MAX_LENGTHS` 가 같은 근거를 적어 뒀다).
    # None 은 끄기다 — `kind` 와 함께 읽어야 "끄기로 바꿨다" 와 "지웠다" 가 갈린다.
    #
    # **생성(`CREATED`)의 `before_c` 는 좌표가 아니라 시각을 가리킨다.** 그 좌표는 비어
    # 있었지만 그 시각에 유효하던 설정 온도는 있고, 그것을 아는 창구는 싣는다 — 피드백이
    # 누른 좌표가 그 자리다(확장이 *"같은 온도이던 다른 시간대"* 를 고르는 잣대라, 안
    # 실으면 그 기준을 어디서도 못 읽는다). 모르는 창구는 `None` 으로 남긴다.
    before_c: int | None = None
    after_c: int | None = None

    cause: ScheduleChangeCause  # 어휘의 정본은 `ScheduleChangeCause`

    # 누른 사람. 이관(`MIGRATION`)이 만든 행에는 값이 없다.
    actor_member_id: UUID | None = None
    created_at: datetime

    @property
    def before_coordinate(self) -> Coordinate | None:
        """바뀌기 **전** 좌표. 생성(`CREATED`)이면 `None`."""
        if self.before_iso_weekday is None or self.before_at is None:
            return None
        return (self.before_iso_weekday, self.before_at)

    @property
    def after_coordinate(self) -> Coordinate | None:
        """바뀐 **뒤** 좌표. 삭제(`DELETED`)면 `None`."""
        if self.after_iso_weekday is None or self.after_at is None:
            return None
        return (self.after_iso_weekday, self.after_at)

    @model_validator(mode="after")
    def validate_coordinates(self) -> ZoneScheduleChange:
        """좌표 두 벌이 성립하는 모양인지 본다 — 저장 CHECK 셋과 같은 규칙이다.

        한 벌은 요일과 시각이 **함께** 있거나 함께 없다. 반쪽만 든 값은 좌표가 아니라
        파편이라 추적 화면이 어디를 가리킬지 못 정한다. 그리고 양쪽이 다 비면 아무 일도
        안 일어난 이력이다.

        **`kind` 와 좌표의 관계도 여기서 잰다.** 그 칸은 좌표 넷에서 유도되는 이름이라
        (`ScheduleChangeKind` 표), 둘이 어긋난 행은 추적 목록이 거짓을 말한다 —
        저장 CHECK 로는 못 막는 짝이다.

        Raises:
            ValueError: 좌표 반쪽만 들었거나, 양쪽이 다 비었거나, `kind` 가 좌표와
                어긋나면.
        """
        if (self.before_iso_weekday is None) != (self.before_at is None):
            raise ValueError("before 좌표는 요일과 시각이 함께 있거나 함께 없어야 합니다")
        if (self.after_iso_weekday is None) != (self.after_at is None):
            raise ValueError("after 좌표는 요일과 시각이 함께 있거나 함께 없어야 합니다")

        expected = kind_of(self.before_coordinate, self.after_coordinate)
        if self.kind is not expected:
            raise ValueError(f"좌표가 말하는 것은 {expected} 인데 kind 는 {self.kind} 입니다")
        return self

    @model_validator(mode="after")
    def validate_timezone_aware(self) -> ZoneScheduleChange:
        """`created_at` 이 aware 인지 본다 — naive 는 도메인에 안 들인다.

        **저장 CHECK 가 이 규칙을 안 막는다**(`timestamptz` 컬럼은 naive 를 받아 서버 로컬시간
        가정으로 해석한다). 이 축은 추적 목록의 정렬 축이자 확장이 *"마지막 묶음"* 을 고르는
        축이라, 한 벌이라도 다른 가정으로 해석되면 목록 순서가 뒤집히고 엉뚱한 묶음이 잡힌다
        (`ZoneOperationMode`·`ControlOverride` 가 같은 근거로 같은 방벽을 든다).

        Raises:
            ValueError: `created_at` 에 tzinfo 가 없으면.
        """
        if self.created_at.tzinfo is None:
            raise ValueError("created_at must be timezone-aware (naive datetime 금지)")
        return self
