"""손님의 방향 버튼 하나가 시간표를 **얼마나** 조정하고, 그 조정이 **고쳐도 되는지**를 함께 진다."""

from datetime import datetime, time, timedelta
from math import ceil
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.core.domain.models.feedback.enums.feedback_type import FeedbackType
from app.core.domain.models.zone.enums.schedule_kind import ScheduleKind
from app.core.domain.models.zone.schedule import ZoneSchedule
from app.core.ports.repositories.zone_schedule_repository import ZoneScheduleRepository

# 한 번 누를 때 옮기는 폭. 1℃ 인 근거는 되먹임이 아니라 사람 쪽이다 — 손님이 체감할 수 있는
# 가장 작은 폭이어야 "눌러도 아무 일이 없다" 와 "확 추워졌다" 사이에 선다. 이 값을
# 키우려면 쿨다운(`DEFAULT_FEEDBACK_COOLDOWN_SECONDS`)도 함께 봐야 한다: 폭이 커질수록
# 잘못 조정한 한 번의 대가가 커지고, 그 대가를 줄이는 것이 기다림이다.
FEEDBACK_STEP_C = 1

# 어휘 → 조정 방향. 어휘가 이미 방향이라 두 줄은 제 이름을 부호로 옮긴 것뿐이고, 그래도 표가
# 서 있는 이유는 **폭의 소유자가 한 곳이어야** 하기 때문이다 — 부르는 쪽이 부호를 직접
# 적으면 `FEEDBACK_STEP_C` 가 그 자리마다 복사된다.
_STEP_BY_TYPE = {
    FeedbackType.STEP_DOWN: -FEEDBACK_STEP_C,
    FeedbackType.STEP_UP: +FEEDBACK_STEP_C,
}

# 같은 존을 다시 조정할 수 있게 되기까지의 기다림. 10분인 근거는 사람이 아니라 기계 쪽이다 —
# 설정 온도를 1℃ 옮긴 결과가 실내에 나타나기 전에 다시 누르면 손님은 자기가 방금 조정한 것의
# 효과를 못 보고 또 조정한다. 프로덕션 comfort_feedback 의 연타가 전부 초 단위였고 그중 넷은
# 마이크로초까지 같아 사람 입력이 아니었다 — 그 표는 값의 근거로 못 쓰고, 여기 값은 "체감보다 짧지 않게"
# 하나로 정해져 있다. 창구가 다른 값을 쥐고 있으면 그것을 넘기면 된다.
DEFAULT_FEEDBACK_COOLDOWN_SECONDS = 600

# 유지 시간 한도. 앱이 고르는 눈금(5분 단위, 최대 120분)과 같다 — wire 의 `Field` 도 이 값을
# 거르지만, 도메인이 한 번 더 재는 것은 창구가 늘어도 한도가 채널마다 갈리지 않게 하려서다.
MIN_FEEDBACK_HOLD_MINUTES = 5
MAX_FEEDBACK_HOLD_MINUTES = 120
FEEDBACK_HOLD_STEP_MINUTES = 5

_MINUTES_PER_DAY = 24 * 60


class HoldWindow(BaseModel):
    """유지 시간 창의 좌표와 경계 — `plan_hold` 계산에서만 뜻이 있는 값이라 이 파일에 둔다."""

    model_config = ConfigDict(frozen=True)

    # 창 (누른 시각, 끝) 안에서 함께 밀 전환점들, 시각 오름차순. 설정 온도 전환점만 든다.
    later: list[ZoneSchedule]
    # 복귀 전환점을 세울 시각. `None` 이면 세우지 않는다(규칙 멈춤 · 자동제어 중지 멈춤 ·
    # 끝에 기존 전환점 · 끝이 원래 꺼짐).
    restore_at: time | None
    # 조정이 닫히는 시각. 규칙이나 자동제어 중지에서 멈추면 그 전환점의, 원래 꺼짐으로 끝나면
    # 창을 닫는 그 끄기의 시각이다.
    effective_until: time | None
    interrupted_by_off_run: bool
    stopped_by_rule: bool


class ZoneScheduleFeedbackService:
    """방향 버튼이 지금 구간의 설정 온도를 얼마나 조정하는지(§1)와, 그 조정이 시간표를
    고쳐도 되는지(§2)를 함께 진다 — 모듈 docstring 의 두 규칙이 정확히 이 클래스 하나다.
    """

    def __init__(self, zone_schedule_repository: ZoneScheduleRepository):
        self.zone_schedule_repository = zone_schedule_repository

    # ------------------------------------------------------------------ #
    # §1 얼마나 고치나                                                     #
    # ------------------------------------------------------------------ #

    def adjusted_setpoint(self, current_setpoint_c: int, feedback_type: FeedbackType) -> int:
        """지금 값을 그 버튼이 가리키는 쪽으로 `FEEDBACK_STEP_C` 만큼 조정한 값.

        **끄기(`None`)를 받지 않는다** — 꺼진 구간에는 조정할 값이 없고, 그 판정은 여기 오기 전에
        창구가 진다(`zone_schedule_service.run_of` 가 낸 전환점의 `setpoint_c` 를 본다).

        Args:
            current_setpoint_c: 지금 구간의 설정 온도.
            feedback_type: 손님이 누른 버튼. 어휘의 모든 값이 방향이라 고를 것이 없다.
        Returns:
            조정 후 값. **안전 범위 밖일 수 있다** — 재는 자리는 여기가 아니다(모듈 docstring).
        """
        return current_setpoint_c + _STEP_BY_TYPE[feedback_type]

    def plan_hold(
        self, *, at: time, hold_minutes: int, switches_after: list[ZoneSchedule]
    ) -> HoldWindow | None:
        """누른 시각부터 `hold_minutes` 분 창 안에서 어느 좌표를 밀고 어디서 복귀하는지.

        유지 시간이 없으면 조정은 누른 시각부터 그 요일 끝까지(첫 규칙 전환점 앞까지)이고,
        유지 시간 N분이 있으면 그 N분 구간만이다. 어느 쪽이든 매주 시간표에 남는다.

        값(설정 온도)은 안 낸다 — 좌표와 경계만이다. 복귀 값은 락이 잡은, 아직 아무것도 안
        고친 시간표에서 읽어야 맞으므로 부르는 쪽이 쓰기 콜백 안에서 읽는다. 재료를 인자로
        받아 `ZoneScheduleRepository` 를 안 쓴다.

        - 창 안의 설정 온도 전환점은 민다. 끄기는 건너뛰고 계속 찾는다(`interrupted_by_off_run`).
        - 규칙 전환점을 만나면 거기서 멈추고 복귀가 없다 — 규칙 구간은 이 누름이 못 건드린다.
        - 자동제어를 멈춘 전환점(`MANUAL`)을 만나도 거기서 멈추고 복귀가 없다 — 그 구간에는
          아무것도 쏘지 않으므로 그 안에 전환점을 세우면 안 된다. 규칙과 달리
          `stopped_by_rule` 은 거짓이다.
        - 끝 시각에 이미 전환점이 있으면 그것이 곧 복귀다 — 새로 안 세우고 그것도 안 민다.
        - 조정 전 끝 시각을 지배하던 전환점(창 안의 마지막 것, 없으면 누른 시각의 구간)이
          끄기면 복귀가 없다 — 이미 꺼지는 자리를 켜면 안 된다. 그때 조정은 마지막으로 민
          설정 온도 전환점(없으면 누른 시각) 뒤 첫 끄기에서 닫히고 다시 안 이어지므로,
          `effective_until` 은 그 끄기의 시각이고 `interrupted_by_off_run` 은 그보다 앞선
          끄기만 센다 — 유지 시간이 없을 때의 계산과 같은 뜻이다.

        Args:
            at: 누른 시각(분 눈금). 이 시각의 구간이 설정 온도임은 부르는 쪽이 확인했다.
            hold_minutes: 유지 시간. 한도는 `MIN/MAX_FEEDBACK_HOLD_MINUTES`, 눈금은
                `FEEDBACK_HOLD_STEP_MINUTES`.
            switches_after: 같은 요일에서 `at` 뒤의 전환점 전부(모든 종류), 시각 오름차순 —
                `ZoneScheduleService.switches_after` 가 내는 모양.
        Returns:
            창의 좌표와 경계. 끝이 그 요일 24:00 이상이면 `None` — 창이 곧 "그날 끝까지" 라
            유지 시간이 없을 때와 동작이 같으니 부르는 쪽이 그 경로를 타라는 뜻이다.
        Raises:
            ValueError: 유지 시간이 한도 밖이거나 눈금에 안 맞으면(`ensure_hold_minutes`).
        """
        self.ensure_hold_minutes(hold_minutes)
        end_minutes = at.hour * 60 + at.minute + hold_minutes
        if end_minutes >= _MINUTES_PER_DAY:
            return None
        end = time(end_minutes // 60, end_minutes % 60)

        inside = [switch for switch in switches_after if switch.at < end]
        # 자동제어를 멈춘 전환점이 창 안에 있으면 그 앞까지만 본다 — 그 뒤는 이 누름이 닿지 않는다.
        manual_switch = next((switch for switch in inside if switch.kind is ScheduleKind.MANUAL), None)
        if manual_switch is not None:
            inside = [switch for switch in inside if switch.at < manual_switch.at]
        rule_switch = next((switch for switch in inside if switch.kind is ScheduleKind.RULE), None)
        if rule_switch is not None:
            inside = [switch for switch in inside if switch.at < rule_switch.at]
        later = [switch for switch in inside if switch.kind is ScheduleKind.SETPOINT]
        interrupted = any(switch.kind is ScheduleKind.OFF for switch in inside)
        if rule_switch is not None:
            return HoldWindow(
                later=later,
                restore_at=None,
                effective_until=rule_switch.at,
                interrupted_by_off_run=interrupted,
                stopped_by_rule=True,
            )
        if inside and inside[-1].kind is ScheduleKind.OFF:
            last_at = later[-1].at if later else at
            closing_at = next(switch.at for switch in inside if switch.at > last_at)
            return HoldWindow(
                later=later,
                restore_at=None,
                effective_until=closing_at,
                interrupted_by_off_run=any(
                    switch.kind is ScheduleKind.OFF and switch.at < closing_at for switch in inside
                ),
                stopped_by_rule=False,
            )
        if manual_switch is not None:
            return HoldWindow(
                later=later,
                restore_at=None,
                effective_until=manual_switch.at,
                interrupted_by_off_run=interrupted,
                stopped_by_rule=False,
            )
        occupied = any(switch.at == end for switch in switches_after)
        return HoldWindow(
            later=later,
            restore_at=None if occupied else end,
            effective_until=end,
            interrupted_by_off_run=interrupted,
            stopped_by_rule=False,
        )

    def ensure_hold_minutes(self, hold_minutes: int) -> None:
        """유지 시간이 한도(`MIN/MAX_FEEDBACK_HOLD_MINUTES`) 안이고 눈금
        (`FEEDBACK_HOLD_STEP_MINUTES`)에 맞는지 본다.

        지금 구간의 종류와 무관한 규칙이라 `plan_hold` 와 따로 부를 수 있게 서 있다 — 꺼진
        구간·규칙 구간·존 없는 누름은 창을 안 계산하지만, 한도 밖 값을 받아 주면 그대로
        접수되고 감사 로그에 남는다.

        Raises:
            ValueError: 한도 밖이거나 눈금에 안 맞으면.
        """
        if (
            not MIN_FEEDBACK_HOLD_MINUTES <= hold_minutes <= MAX_FEEDBACK_HOLD_MINUTES
            or hold_minutes % FEEDBACK_HOLD_STEP_MINUTES != 0
        ):
            raise ValueError(
                f"유지 시간은 {MIN_FEEDBACK_HOLD_MINUTES}~{MAX_FEEDBACK_HOLD_MINUTES}분, "
                f"{FEEDBACK_HOLD_STEP_MINUTES}분 단위여야 합니다: {hold_minutes}"
            )

    # ------------------------------------------------------------------ #
    # §2 고쳐도 되나                                                       #
    # ------------------------------------------------------------------ #

    def ensure_cooldown_passed(
        self,
        last_applied_at: datetime | None,
        now: datetime,
        cooldown_seconds: int = DEFAULT_FEEDBACK_COOLDOWN_SECONDS,
    ) -> None:
        """직전에 시간표를 조정한 뒤로 충분히 기다렸는지 본다.

        **잰 적 없는 존은 통과한다**(`last_applied_at` 이 `None`) — 첫 피드백을 막을 이유가 없다.

        경계는 **같은 순간을 포함**한다: 정확히 쿨다운만큼 지난 순간은 통과다. 막는 쪽으로 한 칸
        밀면 *"10분 뒤에 다시"* 라고 안내해 놓고 그 10분째에 또 거절하게 된다.

        **좌표가 아니라 시각을 받는다.** 이 판정의 재료는 시간표가 아니라 이력 표
        (`ZoneScheduleChangeRepository.find_last_feedback_adjusted_at`)에서 오고, 그 포트는
        이 서비스가 안 든다 — 그래서 형제 슬롯과 달리 스스로 읽지 않고 부르는 쪽이 읽어 넘긴다.

        **무엇을 센 시각인지는 그 슬롯이 정한다.** 사장님이 누른 계열(직접 누른 조정과 그
        승인으로 함께 번진 것)만 세고, 편집 창구가 고친 것과 이관은 안 센다 — 이 가드가 막는
        것이 *"자기가 옮긴 결과를 보기 전의 재조작"* 이라 누른 적 없는 변경에는 근거가 없다
        (2026-09-16 결정).

        Args:
            last_applied_at: 사장님이 누른 계열이 이 존의 시간표를 **실제로 조정한** 마지막 시각.
                누르기만 하고 아무것도 안 바뀐 건은 여기 안 온다 — 그런 건까지 세면 거절이 다음
                거절을 낳는다. tz-aware 여야 한다.
            now: 판정 시각. tz-aware 여야 한다 — naive 를 섞어 넘기면 비교에서 터진다.
            cooldown_seconds: 기다림. 기본값의 근거는 `DEFAULT_FEEDBACK_COOLDOWN_SECONDS`.
        Raises:
            ValueError: 아직 덜 기다렸으면. 남은 초를 메시지에 실어 채널이 그대로 안내하게 한다.
        """
        if last_applied_at is None:
            return
        elapsed = now - last_applied_at
        cooldown = timedelta(seconds=cooldown_seconds)
        if elapsed >= cooldown:
            return
        remaining = ceil((cooldown - elapsed).total_seconds())
        raise ValueError(f"아직 기다릴 시간이 남았습니다: {remaining}초 뒤에 다시 누를 수 있습니다")

    def expandable_runs(
        self,
        *,
        store_id: UUID,
        zone_id: UUID,
        setpoint_c: int | None,
        origin: tuple[int, time],
    ) -> list[ZoneSchedule]:
        """그 값을 들고 있는 **다른** 전환점들 — *"다른 시간대도 같이 바꿀까요"* 가 물을 대상.

        전환점 하나가 곧 구간이므로 여기서 내는 것은 전환점 목록이다.

        **기준값을 인자로 받는다.** 확장은 피드백이 이미 조정한 **뒤**에 오므로, 지금 목록에서
        그 구간을 찾아 값을 읽으면 새 값(조정 후)이 나오고 형제 구간들은 아직 옛 값이라 **하나도
        안 잡힌다.** 기준은 *"조정 전 값"* 이고 그것을 아는 것은 이력 행(`before_c`)이다 —
        부르는 쪽이 거기서 읽어 넘긴다.

        **`origin` 은 빠진다.** 그 좌표는 피드백이 이미 조정한 자리라 다시 물을 대상이 아니다.

        **찾는 범위는 그 존의 전량이다. 요일로 좁히지 않는다.** 고객 매장 평일이 월~금 모두 `07:00 →
        23` 과 `16:00 → 23` 을 드는 모양이라, 같은 값이 한 요일 안에만 있다고 보면 확장이 실제로
        번져야 할 자리의 대부분을 못 찾는다.

        **끄기는 빈 목록이다.** 기준값이 `None` 이면 조정할 값이 없었다는 뜻이고, 같은 `None` 을
        든 다른 전환점을 함께 집으면 *"안 켜는 시간대를 한꺼번에 켜자"* 가 되어 사장님이 승인한
        적 없는 일이 된다. 그때는 저장소를 읽지도 않는다.

        **순서를 못박는다**(`(iso_weekday, at)` 오름차순) — 이 목록이 그대로 승인 화면에 뜨므로,
        부를 때마다 순서가 흔들리면 같은 물음이 매번 다르게 보인다.

        Args:
            store_id: 경계. `zones` 조인으로 걸린다 — 남의 매장 존이면 빈 목록이다.
            zone_id: 번질 대상 존.
            setpoint_c: 기준 설정 온도 — **조정 전** 값이다. `None`(끄기)이면 빈 목록.
            origin: 피드백이 조정한 좌표 `(iso_weekday, at)`. 결과에서 뺀다.
        Returns:
            같은 설정 온도를 든 다른 전환점들. 없거나 기준이 끄기면 빈 목록.
        """
        if setpoint_c is None:
            return []
        schedules = self.zone_schedule_repository.find_all(store_id=store_id, zone_id=zone_id)
        others = [
            schedule
            for schedule in schedules
            if schedule.setpoint_c == setpoint_c and (schedule.iso_weekday, schedule.at) != origin
        ]
        return sorted(others, key=lambda schedule: (schedule.iso_weekday, schedule.at))
