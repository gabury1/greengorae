"""domain · Service — 전환점 목록에서 "그 시각의 설정" 을 읽는다.

어떤 판정을 소유하는가: 어느 슬롯도 `ZoneSchedule` 한 인스턴스로는 답이 안 나온다 — 형제
전환점 전부를 함께 봐야 *"앞선 마지막"* 도 *"다음"* 도 *"창 안의 마지막"* 도 *"창에 펼친
계단"* 도 정해진다.
그래서 엔티티가 아니라 여기가 진다.

**목록을 인자로 안 받고 좌표를 받아 스스로 읽는다.** 어느 슬롯도 존 하나의 전환점 전량이
있어야 답이 나오므로, 부르는 쪽이 그 목록을 손에 쥘 이유가 없다 — 쥐면 창구마다 `find_all` 한 줄이
같은 모양으로 늘어서고 그 줄이 판정과 갈린 자리에 산다. **읽는 메서드와 목록을 받는 메서드를
한 클래스에 섞지 않는다** — 섞이면 부르는 쪽이 슬롯마다 어느 쪽인지 확인해야 한다.

- **시간대 변환이 여기 없다.** 이 레포에서 `ZoneInfo` 를 여는 파일은
  `app.common.clock`(`to_kst`) 하나뿐이고 그 수를 늘리지 않는다. KST 로 접는 것은
  `now` 를 쥔 바깥의 일이고, 여기는 그 결과만 받는다 — 좌표 슬롯은 (요일, 시각) 으로,
  구간 슬롯(`switch_in_window`·`setpoints_in_window`)은 이미 접힌 KST datetime 으로 받는다.
- 실패는 `ValueError` 다 — `AppException` 을 던지지 않는다(근거의 정본은
  `domain/models/zone/schedule.py` 모듈 docstring). 채널 어휘로 옮기는 것은 유즈케이스 몫이다.

**경계를 둘로 가른다** — `resolve_setpoint` 는 `at` 과 **같은 시각을 포함**하고(`at <= ?`),
`next_switch`·`switches_after` 는 **포함하지 않는다**(`at > ?`). 갈라야 전환점 위에 정확히 선 시각이 둘 다에
잡히거나 둘 다에서 빠지지 않는다. 앞쪽 술어는 저장 질의(`... WHERE at <= ? ORDER BY at DESC
LIMIT 1`)와 같은 것이라, 나중에 판정을 SQL 로 내려도 답이 같다.
`switch_in_window` 는 그 가름을 구간의 양 끝에 나눠 건다 — 앞은 포함, 뒤는 배제라 잇닿은 두
창이 같은 전환점을 두 번 집지도 둘 다 놓치지도 않는다.

**같은 좌표가 둘 있으면 어느 것이 뽑히는지 정하지 않는다.** 그 상태를 막는 것은 저장 PK
(`pk_zone_schedules`)와 저장소의 좌표 선판정이지 조회 함수가 아니다 — 여기서 임의로 하나를
고르면 겹침이 답을 내며 조용히 지나간다.

주요 협력자
- `ZoneScheduleRepository`(포트): 전환점 정본. 존 하나의 전량 조회(`find_all`)만 빌린다 —
  이 서비스는 아무것도 저장하지 않는다.
"""

from datetime import datetime, time, timedelta
from uuid import UUID

from app.core.domain.models.zone.schedule import ZoneSchedule
from app.core.ports.repositories.zone_schedule_repository import ZoneScheduleRepository

# 요일이 바뀌는 자리. 각 요일은 이 시각에 꺼진 상태로 시작하므로(`ZoneSchedule` 모듈
# docstring) 창을 펼칠 때 그 규칙이 계단 한 칸으로 드러난다 — 리터럴 `time(0, 0)` 을
# 판정 옆에 두면 그것이 자정인지 그냥 이른 시각인지 읽는 사람이 다시 세야 한다.
DAY_START = time(0, 0)


class ZoneScheduleService:
    """존 하나의 전환점 전량을 읽어 *"그 요일 그 시각"* 을 판정한다."""

    def __init__(self, zone_schedule_repository: ZoneScheduleRepository):
        self.zone_schedule_repository = zone_schedule_repository

    def resolve_setpoint(
        self,
        *,
        store_id: UUID,
        zone_id: UUID,
        iso_weekday: int,
        at: time,
    ) -> int | None:
        """그 요일 그 시각의 설정 온도. `None` 이면 끈 상태다.

        `at` 보다 앞선(같은 시각 포함) 마지막 전환점의 값을 그대로 낸다. **앞선 전환점이 아예
        없으면 `None`** — 각 요일은 00:00 에 꺼진 상태로 시작한다는 규칙이 여기 산다.

        **끄기와 미설정이 같은 답(`None`)으로 합쳐진다.** 제어가 쏘는 것은 어느 쪽이든 "끄기" 라
        여기서는 가를 필요가 없다. 둘을 갈라야 하는 자리는 따로 있고(빈 시간표 = 설정을 안 한
        것이라 제어를 시작하지 않는다), 그 판정은 목록이 비었는지로 창구가 진다.

        **조회는 한 번이다** — `run_of` 를 부르고 그 결과에서 값만 꺼낸다.

        NOTE **5분 틱이 섰는데도 프로덕션 호출자는 아직 0이다.** 틱은 창 안의 전환점을
        묻고(`switch_in_window`) 그 전환점이 든 값을 그대로 쓰므로 이 좁히기를 안 지난다.
        남겨 두는 것은 *"지금 몇 도로 도는가"* 를 화면이 묻는 날을 위해서다.
        세는 명령: `grep -rn "resolve_setpoint" app/ --include=*.py`

        Args:
            store_id: 경계. `zones` 조인으로 걸린다 — 남의 매장 존이면 빈 목록이다.
            zone_id: 판정할 존.
            iso_weekday: 1=월 … 7=일.
            at: 판정할 시각.
        Returns:
            설정 온도. 끈 상태(앞선 전환점이 없거나 그 값이 끄기)면 None.
        """
        switch = self.run_of(store_id=store_id, zone_id=zone_id, iso_weekday=iso_weekday, at=at)
        return switch.setpoint_c if switch is not None else None

    def run_of(
        self,
        *,
        store_id: UUID,
        zone_id: UUID,
        iso_weekday: int,
        at: time,
    ) -> ZoneSchedule | None:
        """그 시각을 지배하는 **전환점 자체** — 그 요일에서 `at` 보다 앞선(같은 시각 포함) 마지막 것.

        전환점 하나가 곧 다음 전환점까지의 구간이므로, 여기서 내는 것이 *"지금 도는 run"* 이다.
        **탐색의 본체가 여기다.** `resolve_setpoint` 는 이 결과에서 값만 꺼내는 좁히기다 —
        술어가 같아서 둘로 갈라 두면 한쪽만 고칠 위험이 생긴다. 값만으로는 그것이 어느 좌표의
        것인지 못 짚어서, 그 run 을 고쳐야 하는 자리(피드백이 조정하는 구간 · 확장이 빼야 하는
        지금 구간)가 답을 못 쓴다.

        **앞선 전환점이 없으면 None** 이고 그것은 *"각 요일은 00:00 에 꺼진 상태로 시작한다"* 는
        규칙이다. `None` 과 *"찾았는데 그 값이 끄기(`setpoint_c is None`)"* 는 서로 다른 사실이라
        여기서 합치지 않는다 — 부르는 쪽이 둘을 같게 다루더라도 그 판단은 부르는 쪽 것이다.

        **빈 시간표와 존 부재를 안 가른다** — 저장소가 둘 다 빈 목록으로 답하고(그 포트 모듈
        docstring), 여기서는 둘 다 `None` 이 된다. 가르는 자리는 창구다.

        Args:
            store_id: 경계. 남의 매장 존이면 빈 목록이라 `None` 이다.
            zone_id: 판정할 존.
            iso_weekday: 1=월 … 7=일.
            at: 판정할 시각. 이 시각과 같은 전환점은 지금 구간이다.
        Returns:
            지금 구간을 여는 전환점. 앞선 것이 아예 없으면 None.
        """
        schedules = self.zone_schedule_repository.find_all(store_id=store_id, zone_id=zone_id)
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
        """창 `[start, end)` 안에서 **마지막으로 일어난** 전환점. 하나도 없으면 None.

        5분 틱이 *"직전 창에 전환이 있었나"* 를 묻는 자리다. 형제 셋과 달리 좌표 하나가
        아니라 구간을 받는데, 그 구간이 요일을 걸칠 수 있어 (요일, 시각) 한 벌로는 물음
        자체가 안 서기 때문이다 — 자정을 낀 창은 앞 요일의 늦은 시각과 뒤 요일의 이른 시각을
        함께 봐야 한다.

        **마지막 것 하나만 낸다.** 한 창에 전환점이 둘이면(07:00 켜기 · 07:03 올리기) 창이
        끝난 시점에 도는 구간은 뒤엣것이고, 앞엣것은 이미 덮인 값이다 — 둘을 다 내면 부르는
        쪽이 "어느 것이 지금인가" 를 다시 판정하게 되고 그 판정이 여기 있는 것과 갈린다.
        `run_of` 가 *"앞선 마지막"* 을 내는 것과 같은 규칙을 구간에 적용한 것이다.

        **경계가 앞은 포함, 뒤는 배제다**(`start <= 전환 시각 < end`). 잇닿은 두 창이 같은
        전환점을 두 번 집거나 둘 다 놓치지 않으려면 한쪽만 포함해야 하고, 앞을 고른 것은
        `resolve_setpoint` 와 같은 방향이다 — 전환점 위에 정확히 선 시각은 그 전환점이 이미
        시작된 순간이다.

        **시간대를 여기서 안 접는다.** `start`·`end` 는 이미 매장 벽시계(KST)로 접힌 값이어야
        하고, 접는 자리는 `now` 를 쥔 바깥이다(모듈 docstring). 둘의 `tzinfo` 가 서로 다르면
        비교에서 그대로 터진다 — 여기서 맞춰 주지 않는다.

        Args:
            store_id: 경계. 남의 매장 존이면 빈 목록이라 None 이다.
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

        **첫 칸이 언제나 `start` 다.** 창이 시작되는 순간을 지배하던 값을 안 실으면 창
        왼쪽 끝에서 계단이 어디서 오는지 알 길이 없다 — 창 안에 전환점이 하나도 없으면
        이 한 칸만 나간다. 그 값의 판정은 `run_of` 가 지고 여기서 술어를 베끼지 않는다.

        **자정이 계단이다.** 각 요일은 00:00 에 꺼진 상태로 시작하므로(`ZoneSchedule` 모듈
        docstring), 창이 자정을 넘으면 그 순간 값이 끄기로 떨어지고 그 날의 첫 전환점이
        다시 연다. 그 칸을 안 세우면 화면이 앞 요일의 값을 다음 날 아침까지 이어 그려,
        같은 시각에 존 목록이 내는 *"지금 꺼짐"*(`run_of`)과 갈린다. 그 자리에 진짜
        전환점이 있으면 그것이 이기고, 이미 꺼진 채로 자정을 넘으면 세울 계단이 없어
        아무 칸도 안 선다 — **표에 있는 전환점은 그렇게 안 거른다**: 값이 앞 칸과 같아도
        그대로 내는 것은 그것이 사장님이 실제로 찍은 자리이기 때문이다.

        **끄기 전환점을 안 거른다** — `setpoint_c` 가 `None` 인 칸도 그대로 나간다. 화면이
        그 구간을 안 그리는 것과 그 칸이 없는 것은 다르다(`switches_after` 와 같은 자리).

        **조회가 둘이다** — 시작 값은 `run_of` 가 자기 세션에서 읽고, 펼치기는 여기서 한 번
        더 읽는다. 존 하나의 전환점이라 행 수가 작고, 술어를 베껴 한 번으로 줄이면 *"앞선
        마지막"* 이 두 곳에 적혀 한쪽만 고치는 날이 온다.

        **시간대를 여기서 안 접는다.** `start`·`end` 는 이미 매장 벽시계(KST)로 접힌 값이어야
        한다 — 접는 자리는 `now` 를 쥔 바깥이다(모듈 docstring). 요일도 그 값에서 읽으므로
        UTC 로 넣으면 자정 언저리에 하루가 어긋난다.

        Args:
            store_id: 경계. 남의 매장 존이면 빈 목록이라 첫 칸의 값이 `None` 이다.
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

        같은 시각의 전환점은 안 든다 — 그것은 `run_of` 가 답하는 "지금" 이다. 술어가
        `next_switch` 와 같은 것이고, 그래서 그쪽이 이 목록의 첫 칸을 꺼낸다.

        *"오늘 남은 시간을 함께 조정한다"* 가 이 목록을 쓴다 — 전환점 하나는 다음 전환점
        까지만 지배하므로, 그 시각 뒤가 전부 따라오지 않으면 조정이 다음 전환점에서 끊긴다.
        **자정을 넘겨 찾지 않는다**: 각 요일은 00:00 에 꺼진 상태로 시작하고, 다음 날은
        그 날의 시간표가 연다.

        **끄기를 걸러내지 않는다.** `setpoint_c` 가 `None` 인 전환점도 그 요일에 남은
        전환이라 목록에 든다 — 그중 무엇을 건드릴지는 부르는 쪽이 정한다.

        Args:
            store_id: 경계. 남의 매장 존이면 빈 목록이다.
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
        """그 요일에서 `at` **뒤에 오는 첫** 전환점. 그 뒤가 없으면 None.

        같은 시각의 전환점은 집지 않는다 — 그것은 이미 `resolve_setpoint` 가 답한 "지금" 이다.

        **값을 안 내고 전환점 자체를 낸다** — 부르는 쪽이 필요로 하는 것이 시각(`at`)일 때도
        있고 값(`setpoint_c`)일 때도 있어서다.

        **술어는 `switches_after` 가 든다** — 이 슬롯은 그 목록의 첫 칸을 꺼낸다. 둘로 갈라
        적으면 한쪽만 고치는 날 *"다음"* 과 *"뒤에 오는 전부"* 가 서로 안 맞는다.

        NOTE **5분 틱이 섰는데도 프로덕션 호출자는 아직 0이다.** 틱은 *"다음이 언제인가"* 가
        아니라 *"직전 창에 무엇이 있었나"* 를 묻는다(`switch_in_window`). 남은 점유자 후보는
        *"오늘 영업 끝까지"* 를 다음 끄기 전환점 시각으로 푸는 복귀 예약 프리셋인데 그것이
        아직 제품에 없다. 세는 명령: `grep -rn "next_switch" app/ --include=*.py`

        Args:
            store_id: 경계. 남의 매장 존이면 빈 목록이라 `None` 이다.
            zone_id: 판정할 존.
            iso_weekday: 1=월 … 7=일.
            at: 기준 시각. 이 시각은 포함하지 않는다.
        Returns:
            다음 전환점. 그 요일에 뒤따르는 것이 없으면 None(자정을 넘겨 찾지 않는다).
        """
        later = self.switches_after(store_id=store_id, zone_id=zone_id, iso_weekday=iso_weekday, at=at)
        return later[0] if later else None
