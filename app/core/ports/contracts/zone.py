"""ports · View — 존 하나로는 답할 수 없는 조회 투영들.

넷이 산다. `ZoneWithAirconsView` 는 존 + 배정 에어컨, `ZoneWithModeView` 는 존 +
*"지금 무슨 모드로 도나"*, `ZoneScheduleRunView` 는 존 + *"지금 몇 도로 돌고 언제 바뀌나"*,
`ZoneScheduleChangeView` 는 *"그 존의 시간표를 누가 언제 어떻게 고쳤나"* 다. 한 파일에 두는
근거는 축이 같아서다 — 넷 다 존을 주어나 좌표로 삼고 다른 표를 얹은 투영이라, 존의 조회
어휘를 찾는 사람이 한 곳만 보면 된다.

## 존과 그 존에 배정된 에어컨

존 하나로는 답할 수 없는 모양이다. 관계 방향이 반대라(`aircons.zone_id` 가 존을 가리킨다)
`Zone` 엔티티는 자기 에어컨 목록을 품지 않고, 품게 만들면 엔티티가 다른 테이블을 알게 된다
— 그래서 조합은 경계 계약인 여기서 한다(`AirconWithNodesView` 와 같은 자리·같은 근거).

- 도메인 엔티티(`Zone`·`Aircon`)를 그대로 품고 관계만 얹으며, 불변식을 새로 강제하지
  않는다(validator 0).
- **빈 존이 정상 상태다.** 존을 먼저 만들고 에어컨을 나중에 배정하는 것이 실제 순서라
  `aircons` 는 빈 리스트일 수 있다.
"""

from datetime import datetime, time
from typing import Optional
from uuid import UUID

from pydantic import BaseModel

from app.core.domain.models.device.aircon import Aircon
from app.core.domain.models.zone.enums.operation_mode import OperationMode
from app.core.domain.models.zone.enums.schedule_change_cause import ScheduleChangeCause
from app.core.domain.models.zone.enums.schedule_change_kind import ScheduleChangeKind
from app.core.domain.models.zone.enums.schedule_kind import ScheduleKind
from app.core.domain.models.zone.values.rule import ZoneScheduleRule
from app.core.domain.models.zone.zone import Zone


class ZoneWithAirconsView(BaseModel):
    """존 하나 + 거기 배정된 에어컨 전량.

    에어컨을 슬롯(센서/IR 같은)으로 접지 않고 목록 그대로 든다 — 존↔에어컨은 1:N 이고
    개수 상한이 없다(SOMA 12F 는 존마다 2대지만 그것은 그 매장의 사실이지 계약이 아니다).
    """

    zone: Zone
    # 배정 0대인 존도 유효 → 가변 기본값이지만 pydantic 이 인스턴스마다 새 리스트를 만들어
    # 공유 위험 없음(`HubWithNodesView.nodes` 와 같은 자리).
    aircons: list[Aircon] = []


class ZoneWithModeView(BaseModel):
    """존 하나 + 그 존이 **지금** 도는 모드, 그리고 그것이 언제까지인가.

    존 목록 화면 한 줄이 이 모양이다 — *"홀 · 20:00 까지 수동"*. `ZoneWithAirconsView` 와
    달리 `Zone` 엔티티를 통째로 싣지 않고 이름만 든다: 모드 배지를 그리는 데 필요한 것이
    식별자와 이름뿐이고, 엔티티를 실으면 이 투영이 존의 상태·좌표까지 함께 옮기게 되어
    화면이 무엇을 근거로 그렸는지가 흐려진다.

    **모드는 컬럼이 아니라 판정이다.** `zone_operation_modes` 에 쌓인 지시 중 *"앞선 마지막
    살아 있는 것"* 이고, 그런 지시가 없으면 `AUTO` 다 — 그 기본값의 정본은
    `ZoneModeService.resolve_mode` 이며 이 투영을 세우는 구현이 같은 규칙을 쓴다.
    """

    zone_id: UUID
    zone_name: str

    # 그 존이 지금 도는 모드. 지시가 하나도 없는 존은 `AUTO` 다(행 0개가 정상 상태다).
    mode: OperationMode
    # 그 모드가 **언제부터** 인가. 지시가 없어 `AUTO` 인 존은 `None` 이다 — 시작점이 없는
    # 것이지 "아주 오래전부터" 가 아니다. 화면이 *"07:00 부터 수동"* 을 그리는 자리이고,
    # 여기에 임의의 시각을 지어 넣으면 사장님이 누르지 않은 시각이 화면에 뜬다.
    effective_at: Optional[datetime] = None
    # 그 존의 **다음 미래 지시**가 효력을 갖는 시각. 화면의 *"20:00 까지"* 가 이 값이다.
    # 예약이 없으면 `None` — *"해제할 때까지"* 이고, 그것이 기본이다(난방철처럼 이 시스템이
    # 할 일이 없는 계절 정지가 정상 운영의 일부다).
    #
    # NOTE **모드와 짝지어 읽는 값이지 모드에 매인 값이 아니다.** `AUTO` 인 존에도 미래
    # 지시가 있을 수 있고(*"내일 아침부터 수동"*) 그때도 이 칸이 찬다. 무엇을 그릴지는
    # 화면이 정한다 — 여기서 모드를 보고 접으면 그 판정이 투영 안에 숨는다.
    until: Optional[datetime] = None


class ZoneScheduleRunView(BaseModel):
    """존 하나 + **지금 도는 구간의 종류·설정 온도**, 그리고 그 요일에 올 다음 전환 시각.

    점주 앱 존 목록 한 줄의 아래 두 줄이 이 모양이다 — *"지금 26℃로 돌고 있어요 / 오후
    10시에 꺼져요"*. `ZoneWithModeView` 와 같은 자리·같은 근거로 `Zone` 엔티티를 안 싣는다:
    이 값을 그리는 데 필요한 것이 존 식별자뿐이다.

    **비어 있는 두 칸의 뜻이 서로 다르다.** 둘을 한 칸으로 합치면 *"지금 설정 온도로
    도는 중이 아님"* 과 *"그 요일 끝까지 안 바뀜"* 이 같은 모양이 되어 화면이 두 문장을
    못 가른다. `setpoint_c` 가 빈 사정 자체는 `kind` 가 더 갈라 말한다(아래 필드 주석).

    **판정은 전환점 목록 전체를 봐야 나온다** — *"앞선 마지막"* 도 *"다음"* 도 형제를 함께
    봐야 정해진다(`ZoneScheduleService` 모듈 docstring). 그 서비스는 존 하나씩 읽으므로
    목록 화면이 쓰면 N+1 이라, 같은 술어를 문장으로 내린 것이 이 투영이다 — 술어가 같다는
    사실은 그 서비스 모듈 docstring 이 미리 적어 뒀다(*"나중에 판정을 SQL 로 내려도 답이
    같다"*).
    """

    zone_id: UUID

    # 지금 도는 구간의 종류(S2). **답이 없는 존(그 요일에 전환점이 아예 없는 존)도 `OFF`
    # 다** — "지금은 냉방을 안 하는 구간" 이라는 뜻이 전환점의 부재와 끄기 전환점 둘 다에서
    # 같으므로, 구현(`PostgresZoneScheduleQueries.find_runs_by_store`)이 그 자리를 `OFF` 로
    # 채운다. 늘 채워진 값이라 `Optional` 이 아니다 — `setpoint_c`·`next_switch_at` 과
    # 달리 "모른다" 라는 상태가 없다.
    kind: ScheduleKind

    # 지금 도는 구간의 설정 온도(℃). `SETPOINT` 구간일 때만 값이 있다 — **`None` 이 곧
    # "지금은 냉방을 안 하는 구간" 은 아니다**(S3). `OFF` 구간(그 요일의 앞선 전환점이
    # 아예 없거나 앞선 마지막 전환점이 끄기인 경우)과 `RULE` 구간(조건이 맡는 구간, S4) 이
    # 둘 다 이 칸을 비운다 — 무엇이 비었는지는 `kind` 로 가른다. `RULE` 이면 화면이
    # "꺼져 있어요" 가 아니라 `rule`·`rule_status` 로 지금 실제 값을 읽는다.
    setpoint_c: Optional[int] = None

    # 그 요일에 올 **다음** 전환점의 시각. 매장 벽시계(KST)의 (요일, 시각) 좌표 중 시각
    # 쪽이고, 날짜를 안 붙인다 — 전환점은 특정 날짜가 아니라 요일에 매인 값이라 여기서
    # 날짜를 지어 붙이면 저장에 없는 사실이 하나 생긴다.
    #
    # **`None` 은 "그 요일 끝까지 안 바뀜"** 이다. 자정을 넘겨 찾지 않는다 — 다음 날은
    # 그 날의 시간표가 연다(`ZoneSchedule` 모듈 docstring).
    next_switch_at: Optional[time] = None

    # 그 다음 전환점의 종류와 설정 온도 — *"오후 3시에 24℃로 바뀌어요"* 가 이 두 값이다.
    # `next_switch_at` 이 `None` 이면 둘 다 `None` 이다. 온도는 `SETPOINT` 일 때만 있고,
    # `RULE` 이면 실온을 봐야 정해지므로 미리 말하지 않는다(`kind`·`setpoint_c` 와 같은 짝).
    next_schedule_kind: Optional[ScheduleKind] = None
    next_setpoint_c: Optional[int] = None

    # 지금 도는 구간의 규칙(S4) — `kind=RULE` 일 때만 값이 있다. 존 목록이 이 값을 조회
    # 시점 실온으로 다시 판정해 `rule_status` 를 낸다(`ZoneScheduleRuleJudgementService.judge`) —
    # 발사기와 같은 함수를 쓴다. `setpoint_c` 와 마찬가지로 신선도 판정의 정본은 도메인
    # 이지 이 조회가 아니다.
    rule: Optional[ZoneScheduleRule] = None


class ZoneScheduleChangeView(BaseModel):
    """이력 한 줄 + 그 존의 이름 + 누른 사람의 이름 — 운영자 추적 목록 한 줄이 이 모양이다.

    *"홀 · 월 07:00 · 23 → 24℃ · 더워요 · 김사장"*. `ZoneScheduleChange` 엔티티를 통째로
    싣지 않고 필요한 칸만 옮긴다 — 엔티티를 실으면 이름 둘이 그 옆에 붙어 *"어디까지가
    저장된 값이고 어디부터가 조인해 온 값인가"* 가 흐려진다(`ZoneWithModeView` 와 같은
    자리·같은 근거).

    **이름 둘 다 비어 있을 수 있다.** 존이 지워지면 귀속이 풀려 `zone_id` 와 `zone_name` 이
    함께 `None` 이고, 이관·시스템이 만든 행에는 누른 사람이 없다. 그때도 목록에서 빼지
    않는다 — 빼면 *"존을 지웠더니 그 존을 고친 기록이 통째로 사라졌다"* 가 되어 이력을
    남긴 이유가 무너진다.

    **`kind` 가 좌표 두 벌을 한 낱말로 요약한다.** `after_c` 만 비어 있는 것은 *"끄기로
    바꿨다"*(`UPDATED`)이고 `after_at` 까지 빈 것은 *"전환점을 지웠다"*(`DELETED`)다 —
    전환점 모델에서 둘은 다른 사건이라(끄기는 그 시각에 끄고, 삭제는 앞선 값이 그 구간을
    이어 간다) 화면이 그 둘을 다르게 그려야 한다. `MOVED` 는 좌표가 옮겨진 줄이다.
    """

    id: UUID
    # 한 번의 저장이 남긴 행들의 묶음. 화면이 *"이 셋은 한 번에 바뀌었다"* 를 묶어 그리는 축이고, 확장
    # 창구가 받는 경로 인자가 이 값이다.
    group_id: UUID

    # 존이 지워지면 둘 다 비고, 매장 귀속만 남는다.
    zone_id: Optional[UUID] = None
    zone_name: Optional[str] = None

    # 바뀐 전환점의 좌표 — **전·후 두 벌이다.** 시간표 화면과 같은 어휘라 사람이 대조할 수
    # 있고, 두 벌인 것은 전환점이 다른 시각으로 옮겨지는 편집이 한 줄로 오기 때문이다.
    # 한쪽이 통째로 비어 있는 것이 생성(`before` 없음)·삭제(`after` 없음)다.
    before_iso_weekday: Optional[int] = None  # 1=월 … 7=일
    before_at: Optional[time] = None
    after_iso_weekday: Optional[int] = None
    after_at: Optional[time] = None

    kind: ScheduleChangeKind
    # 끄기가 `None` 이다 — 위 docstring 의 `kind` 와 짝지어 읽는다.
    before_c: Optional[int] = None
    after_c: Optional[int] = None
    cause: ScheduleChangeCause

    # 누른 사람. 이관·시스템이 만든 행에는 둘 다 없다.
    actor_member_id: Optional[UUID] = None
    actor_name: Optional[str] = None
    created_at: datetime
