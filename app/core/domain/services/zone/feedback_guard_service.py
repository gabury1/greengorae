"""피드백이 시간표를 고치기 전에 통과해야 하는 가드들.

손님의 "덥다·춥다" 는 그 구간(run)의 설정 온도를 ±1℃ 씩 **영구히** 조정한다. 잘못 조정한
값은 누가 고칠 때까지 실제로 쏘이므로, 조정하는 순간에 재는 것이 여기 있다.

| 가드 | 무엇을 막나 |
|---|---|
| `ensure_cooldown_passed` | 연타 — 에어컨이 반응하기도 전에 여러 칸이 조정된다 |
| `expandable_runs` | 확장이 번질 범위 — 승인 없이 다른 구간까지 조정되는 일 |

🔧 **정정 (2026-08-24)**: 극단값(18℃ 아래·30℃ 위) 가드는 여기 없다. 예전엔
`ensure_within_hard_limit` 이 `ZoneSchedule` 의 범위 상수를 다시 가져와 같은 비교를
손으로 또 했는데(`< MIN or > MAX`), **규칙 소유자는 이미 `ZoneSchedule` 하나**고
(`Field(ge=, le=)`), 상수만 재사용할 뿐 비교 로직 자체는 두 벌이었다 — 은수 지적으로
없앴다. 지금은 유즈케이스가 실제 엔티티에 그 값을 실어 보고 `pydantic.ValidationError` 를
잡아 채널 어휘로 옮긴다 — 판정 로직 자체는 한 곳(`ZoneSchedule`)에만 산다.

**그 판정을 어디서 실행하나는 경로마다 다르다.** 피드백 접수는 **존 락 안**에서 잠긴 값에
대입해 보고(`CreateFeedbackUsecase._apply_adjust` 의 콜백), 확장은 저장 전에 조정 후 전환점을
미리 만들어 본다. 앞엣것이 락 안인 이유는 조정 폭의 재료가 *"락이 잡은 진짜 값"* 이어야
해서다 — 락 밖에서 계산한 절대값을 대입하면 그 사이 남의 저장이 시간표에서 조용히 사라진다.

NOTE **일일 상한(*"오늘은 이미 한 번 누르셨어요"*)은 여기 없고, 만들지 않는다.** 상한을 뺀
잘못 누른 값을 정정하는 길은 **반대로 누르는 것**이고, `±1℃ 가 대칭`이라 그 왕복이 정확히
원위치다(`feedback_adjust_service` 가 그 대칭을 지고, 그 파일이 *"대칭이 일일 상한을 뺀
근거의 한 축"* 이라고 적어 뒀다).

상한을 두면 그 왕복 자체가 막힌다 — *"눌러도 안 올라간다"* 가 1차 파일럿 불만 #4 였고, 그
다음 수순은 리모컨 직접 조작 → 재단언이 그것을 되돌림 → 안양 사고의 경로다. 게다가 이 가드는
이미 한 번 깨진 적이 있다 — 단위는 존인데 저장 키가 `node_id|date` 라 센서 5개짜리 존은
상한이 실질 5배였다.

지금 오조작을 막는 것은 셋이다: **하드리밋**(극단값, `ZoneSchedule` 이 진다) + **쿨다운**
(연타, 아래 슬롯) + **±1℃ 대칭**(정정).

- 실패는 `ValueError` 다 — `AppException` 을 던지지 않는다(근거의 정본은
  `domain/models/zone/schedule.py` 모듈 docstring). 쿨다운은 429 로 옮겨지는데 그 번역은
  채널 어휘를 아는 유즈케이스 몫이다.

주요 협력자
- `ZoneScheduleRepository`(포트): 전환점 정본. `expandable_runs` 가 존 하나의 전량 조회
  (`find_all`)만 빌린다 — 이 서비스는 아무것도 저장하지 않는다.
"""

from datetime import datetime, time, timedelta
from math import ceil
from uuid import UUID

from app.core.domain.models.zone.schedule import ZoneSchedule
from app.core.ports.repositories.zone_schedule_repository import ZoneScheduleRepository


# 같은 존을 다시 조정할 수 있게 되기까지의 기다림. 10분인 근거는 사람이 아니라 기계 쪽이다 —
# 설정 온도를 1℃ 옮긴 결과가 실내에 나타나기 전에 다시 누르면 손님은 자기가 방금 조정한 것의
# 효과를 못 보고 또 조정한다. 프로덕션 comfort_feedback 의 연타가 전부 초 단위였고 그중 넷은
# 마이크로초까지 같아 사람 입력이 아니었다 — 그 표는 값의 근거로 못 쓰고, 여기 값은 "체감보다 짧지 않게"
# 하나로 정해져 있다. 창구가 다른 값을 쥐고 있으면 그것을 넘기면 된다.
DEFAULT_FEEDBACK_COOLDOWN_SECONDS = 600


class FeedbackGuardService:
    """피드백이 시간표를 고치기 전에 통과해야 하는 가드 둘을 진다."""

    def __init__(self, zone_schedule_repository: ZoneScheduleRepository):
        self.zone_schedule_repository = zone_schedule_repository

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

        **찾는 범위는 그 존의 전량이다. 요일로 좁히지 않는다.** 본죽 평일이 월~금 모두 `07:00 →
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
