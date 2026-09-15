"""domain · Service — 전환점 목록에서 "그 시각의 설정" 을 읽는다."""

from datetime import datetime, time, timedelta
from uuid import UUID

from app.core.domain.models.zone.schedule import ScheduledSetpoint, ZoneSchedule
from app.core.ports.repositories.zone_schedule_repository import ZoneScheduleRepository

# 요일이 바뀌는 자리. 각 요일은 이 시각에 꺼진 상태로 시작하므로(`ZoneSchedule` 모듈
# docstring) 창을 펼칠 때 그 규칙이 계단 한 칸으로 드러난다 — 리터럴 `time(0, 0)` 을
# 판정 옆에 두면 그것이 자정인지 그냥 이른 시각인지 읽는 사람이 다시 세야 한다.
DAY_START = time(0, 0)


class ZoneScheduleService:
    """존 하나의 전환점 전량을 읽어 *"그 요일 그 시각"* 을 판정한다.

    슬롯 전부가 공유하는 것 셋:

    - `store_id` 는 경계다. `zones` 조인으로 걸려 남의 매장 존이면 빈 목록이고, 빈 시간표와
      존 부재도 그 빈 목록으로 합쳐진다 — 둘을 가르는 자리는 창구다.
    - **시간대를 여기서 안 접는다.** 좌표 슬롯은 (요일, 시각) 을, 구간 슬롯은 이미 매장
      벽시계(KST)로 접힌 datetime 을 받는다. 접는 자리는 `now` 를 쥔 바깥이다.
    - **각 요일은 00:00 에 꺼진 상태로 시작한다**(`ZoneSchedule` 모듈 docstring). 앞선
      전환점이 없으면 `None` 인 것도, 창이 자정을 넘을 때 계단이 서는 것도 그 규칙이다.
    """

    def __init__(self, zone_schedule_repository: ZoneScheduleRepository):
        self.zone_schedule_repository = zone_schedule_repository

    def resolve_setpoint(
        self,
        *,
        store_id: UUID,
        zone_id: UUID,
        iso_weekday: int,
        at: time,
    ) -> ScheduledSetpoint | None:
        """그 요일 그 시각을 지배하는 설정. **전환점이 하나도 없는 존이면 답이 없다.**

        `at` 보다 앞선(같은 시각 포함) 마지막 전환점의 값이다. **끄기와 미설정이 같은 답으로
        합쳐진다** — 제어가 쏘는 것은 어느 쪽이든 끄기라 여기서 가를 필요가 없다.

        **합치지 않는 것은 그 존에 시간표가 있느냐다.** 전환점이 하나도 없으면 자동으로 따를
        규칙 자체가 없다는 뜻이라 값이 아니라 `None` 이 나간다. 5분 틱이 매 틱마다 이 답을
        다시 쏘므로(`DispatchZoneScheduleUsecase`), 빈 시간표를 여기서 끄기로 접으면
        사장님이 리모컨으로 켠 에어컨이 5분마다 꺼진다.

        Args:
            store_id: 경계(클래스 docstring).
            zone_id: 판정할 존.
            iso_weekday: 1=월 … 7=일.
            at: 판정할 시각.
        Returns:
            지금을 지배하는 설정. 그 안의 `setpoint_c` 가 `None` 이면 꺼진 구간이고,
            **답 자체가 `None` 이면 그 존에 전환점이 하나도 없다.**
        """
        schedules = self.zone_schedule_repository.find_all(store_id=store_id, zone_id=zone_id)
        if not schedules:
            return None
        switch = self._run_in(schedules, iso_weekday=iso_weekday, at=at)
        return ScheduledSetpoint(setpoint_c=switch.setpoint_c if switch is not None else None)

    def run_of(
        self,
        *,
        store_id: UUID,
        zone_id: UUID,
        iso_weekday: int,
        at: time,
    ) -> ZoneSchedule | None:
        """그 시각을 지배하는 **전환점 자체** — 그 요일에서 `at` 보다 앞선(같은 시각 포함) 마지막 것.

        전환점 하나가 곧 다음 전환점까지의 구간이라, 여기서 내는 것이 *"지금 도는 run"* 이다.
        값만 필요한 `resolve_setpoint` 와 같은 판정을 `_run_in` 으로 나눠 쓰되 **좌표를 낸다** —
        값으로는 그것이 어느 좌표의 것인지 못 짚어서, run 을 **고쳐야** 하는 자리(피드백 조정 ·
        확장의 지금 구간 빼기)가 못 쓴다.

        **`None` 과 "찾았는데 그 값이 끄기" 를 합치지 않는다.** 부르는 쪽이 둘을 같게 다루더라도
        그 판단은 부르는 쪽 것이다.

        Args:
            store_id: 경계(클래스 docstring).
            zone_id: 판정할 존.
            iso_weekday: 1=월 … 7=일.
            at: 판정할 시각. 이 시각과 같은 전환점은 지금 구간이다.
        Returns:
            지금 구간을 여는 전환점. 앞선 것이 아예 없으면 None.
        """
        schedules = self.zone_schedule_repository.find_all(store_id=store_id, zone_id=zone_id)
        return self._run_in(schedules, iso_weekday=iso_weekday, at=at)

    @staticmethod
    def _run_in(schedules: list[ZoneSchedule], *, iso_weekday: int, at: time) -> ZoneSchedule | None:
        """이미 읽어 둔 목록에서 그 좌표를 지배하는 전환점 — 두 슬롯이 같은 판정을 나눠 쓴다.

        목록을 인자로 받는 것이 요점이다. 각자 읽으면 한 존의 시간표를 두 번 조회한다.
        """
        earlier = [s for s in schedules if s.iso_weekday == iso_weekday and s.at <= at]
        return max(earlier, key=lambda s: s.at, default=None)

    def switch_in_window(
        self,
        *,
        store_id: UUID,
        zone_id: UUID,
        start: datetime,
        end: datetime,
    ) -> ZoneSchedule | None:
        """창 `[start, end)` 안에서 **마지막으로 일어난** 전환점. 하나도 없으면 None. **호출자는 0이다.**

        *"그 구간에 전환이 있었나"* 를 묻는 자리다 — 5분 틱이 쓰던 슬롯인데, 그 틱이 지금은
        구간이 아니라 좌표를 묻는다(`resolve_setpoint`). 좌표 하나가 아니라 구간을 받는 것은
        창이 요일을 걸칠 수 있어서다 — 자정을 낀 창은 앞 요일의 늦은 시각과 뒤 요일의 이른
        시각을 함께 봐야 한다.

        **마지막 것 하나만 낸다.** 한 창에 전환점이 둘이면(07:00 켜기 · 07:03 올리기) 창이
        끝난 시점에 도는 구간은 뒤엣것이다.

        **경계가 앞은 포함, 뒤는 배제다**(`start <= 전환 시각 < end`). 잇닿은 두 창이 같은
        전환점을 두 번 집거나 둘 다 놓치지 않게 한쪽만 포함한다.

        Args:
            store_id: 경계(클래스 docstring).
            zone_id: 판정할 존.
            start: 창의 시작. **이 순간의 전환점은 포함한다.**
            end: 창의 끝. **이 순간의 전환점은 다음 창 것이라 포함하지 않는다.**
        Returns:
            그 창에서 마지막으로 일어난 전환점. 창이 빈 시간표를 지나거나 그 사이에
            전환점이 하나도 없으면 None.
        Raises:
            ValueError: `end` 가 `start` 보다 앞서거나 같으면. 빈 창은 답이 없는 것이 아니라
                물음이 안 선 것이라 조용히 None 으로 접지 않는다.
        """
        if end <= start:
            raise ValueError("end must be later than start (빈 창 금지)")

        schedules = self.zone_schedule_repository.find_all(store_id=store_id, zone_id=zone_id)
        latest: ZoneSchedule | None = None
        latest_moment: datetime | None = None

        # 창이 걸치는 날짜를 하루씩 밟는다 — 창이 짧아도 자정을 낀 날은 이틀이 된다.
        # 전환점의 (요일, 시각) 을 그 날짜 위에 얹어 실제 순간으로 만든 뒤 창과 견준다.
        day = start.date()
        while day <= end.date():
            for schedule in schedules:
                if schedule.iso_weekday != day.isoweekday():
                    continue
                moment = datetime.combine(day, schedule.at, tzinfo=start.tzinfo)
                if not (start <= moment < end):
                    continue
                if latest_moment is None or moment > latest_moment:
                    latest, latest_moment = schedule, moment
            day += timedelta(days=1)
        return latest

    def setpoints_in_window(
        self,
        *,
        store_id: UUID,
        zone_id: UUID,
        start: datetime,
        end: datetime,
    ) -> list[tuple[datetime, int | None]]:
        """창 `[start, end)` 를 지나는 **설정값 계단 전부** — 시각과 그때부터의 값, 시각 오름차순.

        요일·시각으로만 적힌 전환점을 창 안의 실제 순간으로 옮긴다. 통계 탭 그래프가 실측
        곡선 위에 계단을 겹쳐 그리는 자리가 쓴다.

        **첫 칸이 언제나 `start` 다.** 창이 시작되는 순간을 지배하던 값을 안 실으면 화면이
        창 왼쪽 끝을 못 그린다 — 창 안에 전환점이 없으면 이 한 칸만 나간다.

        ⚠️ **자정이 계단이다.** 창이 자정을 넘으면 그 순간 값이 끄기로 떨어지고 그 날의 첫
        전환점이 다시 연다. 그 칸을 안 세우면 화면이 앞 요일의 값을 다음 날 아침까지 이어
        그려, 같은 시각에 존 목록이 내는 *"지금 꺼짐"*(`run_of`)과 갈린다. 그 자리에 진짜
        전환점이 있으면 그것이 이기고, 이미 꺼진 채로 넘으면 세울 계단이 없다.

        **표에 있는 전환점은 값이 앞 칸과 같아도 그대로 낸다** — 사장님이 실제로 찍은
        자리다. 끄기 전환점도 거르지 않는다.

        Args:
            store_id: 경계(클래스 docstring). 빈 목록이면 첫 칸의 값이 `None` 이다.
            zone_id: 펼칠 존.
            start: 창의 시작. **이 순간의 전환점은 첫 칸에 접힌다** — 따로 세우지 않는다.
            end: 창의 끝. **이 순간의 전환점은 다음 창 것이라 안 든다.**
        Returns:
            `(시각, 설정 온도)` 목록, 시각 오름차순. 첫 칸의 시각은 `start` 이고 값이
            `None` 이면 그때 꺼져 있었다는 뜻이다.
        Raises:
            ValueError: `end` 가 `start` 보다 앞서거나 같으면. 빈 창은 답이 없는 것이 아니라
                물음이 안 선 것이라 조용히 한 칸으로 접지 않는다(`switch_in_window` 와 같은 자리).
        """
        if end <= start:
            raise ValueError("end must be later than start (빈 창 금지)")

        opening = self.run_of(
            store_id=store_id, zone_id=zone_id, iso_weekday=start.isoweekday(), at=start.time()
        )
        schedules = self.zone_schedule_repository.find_all(store_id=store_id, zone_id=zone_id)

        # 셋째 값은 **표에 있는 전환점인가 내가 세운 자정인가** 다. 아래에서 그 둘을 다르게
        # 다룬다 — 표에 있는 것은 값이 앞 칸과 같아도 그대로 내고(사장님이 실제로 찍은
        # 전환점이다), 자정은 값을 바꿀 때만 세운다.
        candidates: list[tuple[datetime, int | None, bool]] = []
        # 창이 걸치는 날짜를 하루씩 밟는다 — 창이 짧아도 자정을 낀 날은 이틀이 된다
        # (`switch_in_window` 와 같은 걸음). 그 날짜 위에 (요일, 시각) 을 얹어 실제 순간으로
        # 만든 뒤 창과 견준다.
        day = start.date()
        while day <= end.date():
            same_day = [s for s in schedules if s.iso_weekday == day.isoweekday()]
            midnight = datetime.combine(day, DAY_START, tzinfo=start.tzinfo)
            # 그 자리에 진짜 전환점이 있으면 그것이 이긴다 — 같은 순간에 칸이 둘 설 수 없다.
            if start < midnight < end and not any(s.at == DAY_START for s in same_day):
                candidates.append((midnight, None, True))
            for schedule in same_day:
                moment = datetime.combine(day, schedule.at, tzinfo=start.tzinfo)
                if start < moment < end:
                    candidates.append((moment, schedule.setpoint_c, False))
            day += timedelta(days=1)

        steps: list[tuple[datetime, int | None]] = [(start, opening.setpoint_c if opening else None)]
        for moment, setpoint_c, is_midnight in sorted(candidates, key=lambda candidate: candidate[0]):
            # 이미 꺼져 있는 채로 자정을 넘으면 세울 계단이 없다 — 세우면 빈 시간표 하나가
            # 값이 같은 칸을 날짜 수만큼 만든다.
            if is_midnight and steps[-1][1] is None:
                continue
            steps.append((moment, setpoint_c))
        return steps

    def switches_after(
        self,
        *,
        store_id: UUID,
        zone_id: UUID,
        iso_weekday: int,
        at: time,
    ) -> list[ZoneSchedule]:
        """그 요일에서 `at` **뒤에 오는 전환점 전부**, 시각 오름차순. 없으면 빈 목록.

        같은 시각은 안 든다 — 그것은 `run_of` 가 답하는 "지금" 이다.

        *"오늘 남은 시간을 함께 조정한다"* 가 이 목록을 쓴다. 전환점 하나는 다음 전환점까지만
        지배하므로, 그 시각 뒤가 전부 따라오지 않으면 조정이 다음 전환점에서 끊긴다.
        **자정을 넘겨 찾지 않고, 끄기도 안 거른다** — 무엇을 건드릴지는 부르는 쪽이 정한다.

        Args:
            store_id: 경계(클래스 docstring).
            zone_id: 판정할 존.
            iso_weekday: 1=월 … 7=일.
            at: 기준 시각. 이 시각은 포함하지 않는다.
        Returns:
            그 시각 뒤의 전환점들, 시각 오름차순.
        """
        schedules = self.zone_schedule_repository.find_all(store_id=store_id, zone_id=zone_id)
        later = [s for s in schedules if s.iso_weekday == iso_weekday and s.at > at]
        return sorted(later, key=lambda s: s.at)

    def next_switch(
        self,
        *,
        store_id: UUID,
        zone_id: UUID,
        iso_weekday: int,
        at: time,
    ) -> ZoneSchedule | None:
        """그 요일에서 `at` **뒤에 오는 첫** 전환점. 그 뒤가 없으면 None. **호출자는 아직 0이다.**

        같은 시각은 집지 않는다 — 그것은 `run_of` 가 답한 "지금" 이다.
        값이 아니라 전환점 자체를 내는 것은 부르는 쪽이 시각을 쓸 때도 값을 쓸 때도 있어서다.

        Args:
            store_id: 경계(클래스 docstring).
            zone_id: 판정할 존.
            iso_weekday: 1=월 … 7=일.
            at: 기준 시각. 이 시각은 포함하지 않는다.
        Returns:
            다음 전환점. 그 요일에 뒤따르는 것이 없으면 None(자정을 넘겨 찾지 않는다).
        """
        later = self.switches_after(store_id=store_id, zone_id=zone_id, iso_weekday=iso_weekday, at=at)
        return later[0] if later else None
