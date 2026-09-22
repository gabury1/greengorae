"""application · Usecase — 매장의 존 목록(각 존의 배정 에어컨·운영 모드 포함)을 조회한다.

**채널이 둘이고 유즈케이스는 하나다.** 대시보드와 점주 앱이 같은 목록을 읽는데 이
유즈케이스는 세션을 아예 모르므로(`execute(store_id)`) 채널마다 다시 세우지 않는다 —
매장 경계는 각 라우터가 진다. 대신 **나가는 모양은 갈린다**: 점주 앱은 IR 프로토콜 같은
설치·운영자 값을 받지 않으므로 좁힌 한 벌(`MobileZoneListResult`)이 이 파일에 함께 산다.
둘을 함께 두는 것은 존 필드가 하나 늘 때 짝을 한 파일에서 보게 하기 위해서다.
"""

from datetime import datetime, time
from typing import Callable
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.common.clock import to_kst, utc_now
from app.core.application.device.result.aircon_detail_result import AirconDetailResult
from app.core.application.zone.result.zone_detail_result import ZoneDetailResult, ZoneResult
from app.core.domain.models.zone.enums.operation_mode import OperationMode
from app.core.domain.models.zone.enums.schedule_kind import ScheduleKind
from app.core.domain.models.zone.enums.zone_status import ZoneStatus
from app.core.domain.models.zone.values.rule import ZoneScheduleRule
from app.core.domain.models.zone.values.rule_judgement import RuleJudgement
from app.core.domain.services.zone.zone_schedule_rule_judgement_service import (
    ZoneScheduleRuleJudgementService,
)
from app.core.domain.services.zone.zone_mode_service import ZoneModeService
from app.core.domain.services.zone.zone_temperature_service import ZoneTemperatureService
from app.core.ports.contracts.zone import ZoneScheduleRunView, ZoneWithModeView
from app.core.ports.queries.store_queries import StoreQueries
from app.core.ports.queries.zone_mode_queries import ZoneModeQueries
from app.core.ports.queries.zone_queries import ZoneQueries
from app.core.ports.queries.zone_schedule_queries import ZoneScheduleQueries


class ZoneModeBadgeResult(BaseModel):
    """존 목록 한 줄에 붙는 모드 배지 — *"지금 무슨 모드로, 언제부터, 언제까지"*.

    **상태를 늘 보여주기 위한 칸이다.** 수동으로 돌려 둔 것을 잊었느냐고 묻는 알림은 하지
    않기로 했으므로(가을 두 달이면 60번 연속 *"잊으셨나요"* 이고 소음이 신호를 죽인다),
    그 자리를 대신하는 것이 화면에 늘 떠 있는 이 배지다.

    `until` 을 모드로 접지 않는다 — `AUTO` 인 존에도 미래 지시가 있을 수 있고, 무엇을
    그릴지는 화면이 정한다(조회 뷰 `ZoneWithModeView` 와 같은 계약).
    """

    model_config = ConfigDict(frozen=True)

    mode: OperationMode  # 지시가 하나도 없는 존은 `AUTO` 다 — 행 0개가 정상 상태다
    # 그 모드가 **언제부터** 인가. 지시가 없어 `AUTO` 인 존은 `None` 이다 — 시작점이 없는
    # 것이지 "아주 오래전부터" 가 아니다.
    effective_at: datetime | None = None
    # 그 존의 다음 미래 지시가 효력을 갖는 시각. 화면의 *"20:00 까지"* 가 이 값이고,
    # 예약이 없으면 `None`(*"해제할 때까지"*)이다.
    until: datetime | None = None

    @classmethod
    def of(cls, view: ZoneWithModeView) -> "ZoneModeBadgeResult":
        """조회 뷰에서 화면 모양으로 옮긴다 — 필요한 것만 골라서."""
        return cls(mode=view.mode, effective_at=view.effective_at, until=view.until)


class ZoneListItemResult(BaseModel):
    """존 목록 한 줄 — 존 상세에 모드 배지를 얹은 것.

    상세 창구(`GetZoneDetailUsecase`)와 모양이 갈린다. 배지를 `ZoneDetailResult` 에 얹지
    않은 것은 그것을 채우는 재료가 다른 포트(`ZoneModeQueries`)에서 오기 때문이다 — 상세는
    그 포트를 안 읽으므로, 한 타입에 담으면 그 창구에서 늘 비어 있는 칸이 하나 선다.

    존과 에어컨을 **여기서 다시 조립하지 않는다** — `ZoneDetailResult.of` 가 낸 것을 그대로
    받아 옮긴다. 두 벌로 조립하면 존 필드가 하나 늘 때 한 곳만 고치는 사고가 난다.
    """

    model_config = ConfigDict(frozen=True)

    zone: ZoneResult  # 존 본체. 상세·쓰기 응답과 같은 모양이다
    # 배정 0대인 존도 유효 → 가변 기본값이지만 pydantic 이 인스턴스마다 새 리스트를 만들어
    # 공유 위험이 없다(`ZoneDetailResult.aircons` 와 같은 자리).
    aircons: list[AirconDetailResult] = []
    operation_mode: ZoneModeBadgeResult  # 모드 배지. 모드를 모르는 존은 없다(기본값이 `AUTO`)
    # 존 대표 온도(℃) — 배정 에어컨의 stale 아닌 최신 리딩들의 산술 평균이다. 잴 값이 하나도
    # 없으면 `None` 이고, 화면은 그 자리에 `--` 를 그린다.
    #
    # **직렬화에서 뺀다(`exclude=True`).** 이 타입은 대시보드 창구가 응답 본문으로 그대로
    # 내보내는 모양이라(`list_zones` 는 `response_model` 없이 이것을 흘린다), 실리는 순간
    # 그쪽 계약이 바뀐다. 이 값을 그리는 화면은 점주 앱뿐이므로, 모바일 갈래가 속성으로
    # 읽어 자기 칸(`MobileZoneListItemResult.temperature_c`)에 옮겨 담는다.
    temperature_c: float | None = Field(default=None, exclude=True)
    # 지금 도는 시간표 구간의 설정 온도(℃) — `schedule_kind` 가 `SETPOINT` 일 때만 값이
    # 있다. **`None` 이 곧 "지금은 냉방을 안 하는 구간" 은 아니다**(S3) — `OFF` 구간과
    # `RULE` 구간이 둘 다 이 칸을 비우고, 가르는 것은 `schedule_kind` 다.
    # **직렬화에서 뺀다** — 근거는 `temperature_c` 와 같다(대시보드 응답 계약 불변).
    setpoint_c: int | None = Field(default=None, exclude=True)
    # 그 요일에 올 다음 전환점의 시각(매장 벽시계). `None` 은 *"그 요일 끝까지 안 바뀜"* 이다.
    # 역시 직렬화에서 뺀다 — 점주 앱 갈래만 이 값을 그린다.
    next_switch_at: time | None = Field(default=None, exclude=True)
    # 그 다음 전환점의 종류와 설정 온도. `next_switch_at` 이 `None` 이면 둘 다 `None` 이고,
    # 온도는 `SETPOINT` 일 때만 있다. 역시 직렬화에서 뺀다 — 점주 앱 갈래만 이 값을 그린다.
    next_schedule_kind: ScheduleKind | None = Field(default=None, exclude=True)
    next_setpoint_c: int | None = Field(default=None, exclude=True)
    # 지금 도는 시간표 구간의 종류(S2) — `setpoint_c` 의 널 여부로 화면이 종류를 역추론하지
    # 않게 한다. 시간표가 빈 존도 `OFF` 다(`ZoneScheduleRunView.kind` 와 같은 뜻).
    # **직렬화에서 뺀다** — 근거는 `temperature_c` 와 같다(대시보드 응답 계약 불변).
    schedule_kind: ScheduleKind = Field(default=ScheduleKind.OFF, exclude=True)
    # 지금 도는 구간의 규칙(S4) — `schedule_kind` 가 `RULE` 일 때만 값이 있다.
    # **직렬화에서 뺀다** — 근거는 `temperature_c` 와 같다(대시보드 응답 계약 불변).
    rule: ZoneScheduleRule | None = Field(default=None, exclude=True)
    # 그 규칙을 **조회 시점 실온으로 다시 판정한 결과**(S4) — 발사기와 같은 함수
    # (`ZoneScheduleRuleJudgementService.judge`)를 쓴다. 서버는 규칙이 마지막에 무엇을 보냈는지
    # 저장하지 않으므로 `IDLE` 일 때는 에어컨이 지금 몇 도로 도는지 알려줄 수 없다
    # (정본 문서 §2 #3). `rule` 이 없으면(규칙 구간이 아니면) 이 칸도 `None` 이다.
    # **운영 모드가 `MANUAL` 이어도 `None` 이다** — 발사기는 `AUTO` 인 존만 판정하므로
    # (`DispatchZoneScheduleUsecase` 5번 게이트), `MANUAL` 인데 값을 채우면 화면이 발사기가
    # 한 번도 안 쏜 값을 "지금 냉방 중"으로 보여 준다.
    # **직렬화에서 뺀다** — 근거는 `temperature_c` 와 같다(대시보드 응답 계약 불변).
    rule_status: RuleJudgement | None = Field(default=None, exclude=True)

    @classmethod
    def of(
        cls,
        detail: ZoneDetailResult,
        badge: ZoneModeBadgeResult,
        *,
        temperature_c: float | None,
        setpoint_c: int | None,
        next_switch_at: time | None,
        next_schedule_kind: ScheduleKind | None,
        next_setpoint_c: int | None,
        schedule_kind: ScheduleKind,
        rule: ZoneScheduleRule | None,
        rule_status: RuleJudgement | None,
    ) -> "ZoneListItemResult":
        """존 상세와 배지, 그리고 화면이 얹어 그리는 값 여덟을 한 줄로 합친다.

        **값 여덟은 키워드로 받는다** — 전부 `Optional` 이거나 여러 갈래 어휘라 위치로 세면
        순서가 어긋나도 타입이 안 걸러 준다(온도와 설정값이 자리를 바꾸면 화면만 이상해진다).
        """
        return cls(
            zone=detail.zone,
            aircons=detail.aircons,
            operation_mode=badge,
            temperature_c=temperature_c,
            setpoint_c=setpoint_c,
            next_switch_at=next_switch_at,
            next_schedule_kind=next_schedule_kind,
            next_setpoint_c=next_setpoint_c,
            schedule_kind=schedule_kind,
            rule=rule,
            rule_status=rule_status,
        )


class ZoneListResult(BaseModel):
    """존 목록이 응용을 떠나는 모양.

    NOTE 배열을 응답 루트로 내보내지 않는다. `data` 가 배열이면 나중에 무엇도 못 붙인다
    — 총건수·커서·집계를 더하는 순간 응답 모양이 바뀌어 클라이언트가 깨진다. 봉투를
    씌워 두면 그 추가가 무해하다. 형제 `DeviceListResult`(재고 목록)가 같은 이유로
    봉투이고, `ListWorkOrdersUsecase` 는 배열을 그대로 내보낸 자리를 `HACK` 으로
    자백해 뒀다.

    NOTE `total` 은 두지 않는다. 이 조회에는 잘림이 없어(`ZoneQueries` 도 어댑터도
    `limit` 을 받지 않는다) 그 값이 `len(items)` 와 항상 같다 — 지금 넣으면 쓰이지 않는
    칸이 하나 서는 것이고, 페이지네이션이 생기는 날 더하는 것이 무해하다.
    `StoreListResult` 가 같은 이유로 `items` 만 든다.

    돌려주는 유즈케이스가 이 파일 하나뿐이라 여기 산다(Result 규율의 "자리").
    """

    # 응답 본문 그 자체다 — 라우터가 이 타입을 그대로 통과시킨다.
    model_config = ConfigDict(frozen=True)

    items: list[ZoneListItemResult]  # 매장의 존 전부. 없으면 빈 리스트
    # 어느 존에도 안 걸린 매장 에어컨 대수. 존 줄이 아니라 **목록 전체에 하나** 붙는 값이라
    # 봉투가 든다. 재료는 대표 온도와 같은 조회라 문장이 하나도 안 는다.
    #
    # **직렬화에서 뺀다(`exclude=True`).** 근거는 `ZoneListItemResult.temperature_c` 와
    # 같다 — 이 타입이 대시보드 응답 본문 그 자체라, 실리는 순간 그쪽 계약이 바뀐다.
    unassigned_aircon_count: int = Field(default=0, exclude=True)


class MobileZoneAirconResult(BaseModel):
    """존 한 줄에 딸려 나가는 에어컨 — 점주 앱이 *"이 존에 무엇이 걸려 있나"* 를 읽는 둘뿐.

    `AirconDetailResult` 를 빌려 쓰지 않는다. 저쪽은 `protocol`(IR 프로토콜 이름) ·
    `brand` · `rated_kw` 처럼 설치·운영자 관심사를 싣는데, 점주 앱에는 그것을 읽는 화면이
    없다(Result 규율 §2 *"소비자가 필요로 하는 것만 담는다"*). 한번 나가면 되무를 수 없는
    외부 계약이라 안 내보내는 쪽이 기본이다.
    """

    model_config = ConfigDict(frozen=True)

    id: UUID  # 에어컨 uuid7
    name: str  # 매장이 부르는 말. 매장 안에서 유일하다(`uq_aircons_store_id_name`)

    @classmethod
    def of(cls, aircon: AirconDetailResult) -> "MobileZoneAirconResult":
        """채널을 모르는 에어컨 모양에서 점주 앱이 받을 둘만 골라 옮긴다."""
        return cls(id=aircon.id, name=aircon.name)


class MobileZoneListItemResult(BaseModel):
    """점주 앱 존 목록 한 줄 — 존 하나와 배정 에어컨 이름, 그리고 모드 배지.

    대시보드 한 줄(`ZoneListItemResult`)과 갈리는 자리 셋이다. 존을 `zone` 봉투로 한 겹
    싸지 않고 펴서 들고, `store_id`·`created_at`·`updated_at` 을 안 싣고, 에어컨을 얇은
    모양으로 든다 — 매장은 세션이 이미 정하고 나머지는 앱에 읽는 화면이 없다.
    """

    model_config = ConfigDict(frozen=True)

    id: UUID  # 존 uuid7. 앱이 피드백·모드 전환 경로에 실을 값이 이것이다
    name: str  # 매장이 부르는 말. 운영 중인 존끼리는 매장 안에서 유일하다
    # `ACTIVE`(제어 대상) 또는 `INACTIVE`(접힌 존). 접힌 존도 목록에 함께 나가므로
    # 거르려면 읽는 쪽이 이 값으로 판정한다(`ListZonesUsecase.execute` Returns 절).
    status: ZoneStatus
    # 배정 0대인 존도 유효 → 가변 기본값이지만 pydantic 이 인스턴스마다 새 리스트를 만들어
    # 공유 위험이 없다(`ZoneListItemResult.aircons` 와 같은 자리).
    aircons: list[MobileZoneAirconResult] = []
    # 모드 배지. 대시보드와 **같은 타입을 쓴다** — 이미 얇고(모드·시작·복귀 셋), 두 채널이
    # 같은 배지를 그린다. 모드를 모르는 존은 없다(기본값이 `AUTO`).
    operation_mode: ZoneModeBadgeResult
    # 존 대표 온도(℃). 잴 값이 하나도 없으면 `None` 이고 앱이 그 자리에 `--` 를 그린다 —
    # 0.0 으로 위장하지 않는다(그건 "영하에 가까운 실측"과 구분이 안 된다).
    # **대시보드 한 줄에는 이 칸이 없다** — 그쪽 응답 계약을 안 건드리기로 한 자리다
    # (`ZoneListItemResult.temperature_c` 의 `exclude`).
    temperature_c: float | None = None
    # 지금 도는 시간표 구간의 설정 온도(℃) — 홈 B 의 *"지금 26℃로 돌고 있어요"* 가 이 값이다.
    # `schedule_kind` 가 `SETPOINT` 일 때만 값이 있다. **`None` 이 곧 "지금은 냉방을 안
    # 하는 구간" 은 아니다**(S3) — `OFF` 구간(앱이 *"지금은 꺼져 있어요"* 로 그린다)과
    # `RULE` 구간이 둘 다 이 칸을 비운다. 가르는 것은 `schedule_kind` 이고, `RULE` 이면
    # 앱은 `rule_status` 로 지금 실제 값을 읽는다. 아래 칸이 비는 것과도 뜻이 다르다.
    setpoint_c: int | None = None
    # 그 요일에 올 다음 전환점의 시각 — *"오후 10시에 꺼져요"* 가 이 값이다. 매장
    # 벽시계(KST)의 시각이고 날짜가 안 붙는다(전환점은 요일에 매인 값이다).
    #
    # **`None` 은 "그 요일 끝까지 안 바뀜"** 이다 — 위 칸이 비는 것(지금 꺼짐)과 뜻이
    # 다르므로 한 칸으로 합치지 않는다. 자정을 넘겨 찾지 않는다.
    next_switch_at: time | None = None
    # 그 다음 전환점의 종류와 설정 온도 — *"오후 3시에 24℃로 바뀌어요"* 가 이 두 값이다.
    # `next_switch_at` 이 `None` 이면 둘 다 `None` 이다. 온도는 `SETPOINT` 일 때만 있고,
    # `RULE` 이면 `"RULE"`·`null` 이다(실온을 봐야 정해지므로 미리 말하지 않는다).
    # **대시보드 한 줄에는 이 칸이 없다**(`ZoneListItemResult.next_schedule_kind` 의 `exclude`).
    next_schedule_kind: ScheduleKind | None = None
    next_setpoint_c: int | None = None
    # 지금 도는 시간표 구간의 종류(S2) — *"지금 26℃로 돌고 있어요"* 뒤에 숨어 있던 값을
    # 화면이 직접 읽을 수 있게 한다. **늘 실린다**: 시간표가 빈 존도 `OFF` 다.
    # **대시보드 한 줄에는 이 칸이 없다** — 그쪽 응답 계약을 안 건드리기로 한 자리다
    # (`ZoneListItemResult.schedule_kind` 의 `exclude`).
    schedule_kind: ScheduleKind = ScheduleKind.OFF
    # 지금 도는 구간의 규칙(S4) — `schedule_kind` 가 `RULE` 일 때만 값이 있다.
    # **대시보드 한 줄에는 이 칸이 없다**(`ZoneListItemResult.rule` 의 `exclude`).
    rule: ZoneScheduleRule | None = None
    # 그 규칙을 조회 시점 실온으로 다시 판정한 결과 — *"지금 규칙으로 23℃ 냉방 중이에요"*
    # 가 이 값이다(정본 문서 §2 #3). `rule` 이 없으면 이 칸도 `None` 이다.
    # **대시보드 한 줄에는 이 칸이 없다**(`ZoneListItemResult.rule_status` 의 `exclude`).
    rule_status: RuleJudgement | None = None

    @classmethod
    def of(cls, item: ZoneListItemResult) -> "MobileZoneListItemResult":
        """채널을 모르는 한 줄에서 점주 앱이 받을 것만 골라 옮긴다."""
        return cls(
            id=item.zone.id,
            name=item.zone.name,
            status=item.zone.status,
            aircons=[MobileZoneAirconResult.of(aircon) for aircon in item.aircons],
            operation_mode=item.operation_mode,
            temperature_c=item.temperature_c,
            setpoint_c=item.setpoint_c,
            next_switch_at=item.next_switch_at,
            next_schedule_kind=item.next_schedule_kind,
            next_setpoint_c=item.next_setpoint_c,
            schedule_kind=item.schedule_kind,
            rule=item.rule,
            rule_status=item.rule_status,
        )


class MobileZoneListResult(BaseModel):
    """점주 앱 존 목록이 응용을 떠나는 모양 — `ZoneListResult` 를 채널에 맞게 좁힌 것.

    NOTE **유즈케이스가 이것을 돌려주지 않는다.** `ListZonesUsecase` 는 채널을 모르는 한
    벌(`ZoneListResult`)만 내고, 모바일 라우터가 그것을 이 타입의 `of` 로 접어 내보낸다.
    새 유즈케이스를 안 세우는 것은 조회 갈래가 두 채널에서 차이가 0이기 때문이고
    (`execute(store_id)` 가 세션을 아예 모른다), 그래도 모양을 좁히는 것은 `protocol` 이
    점주 앱에 나갈 값이 아니어서다. 접는 코드가 응용층에 남아 있어야 라우터가 필드를 손으로
    옮겨 담지 않는다 — 그 규율은 `mobile_router` 모듈 docstring 이 진다.

    NOTE `total` 을 두지 않는 이유는 `ZoneListResult` 와 같다 — 이 조회에는 잘림이 없어
    그 값이 늘 `len(items)` 와 같다.
    """

    # 응답 본문 그 자체다 — 라우터가 이 타입을 그대로 통과시킨다.
    model_config = ConfigDict(frozen=True)

    items: list[MobileZoneListItemResult]  # 매장의 존 전부. 없으면 빈 리스트
    # 어느 존에도 안 걸린 매장 에어컨 대수 — 앱이 *"구역에 없는 에어컨 N대"* 한 줄을 그리고
    # **0이면 그 줄을 감춘다.** 늘 0인 값이 아니다: 새로 등록된 에어컨은 예외 없이 미배정으로
    # 태어나고(팩토리 둘 `Aircon.register`·`Aircon.register_as_submitted` 가 `zone_id` 를
    # 받지도 세우지도 않는다), 배정 해제와 존 삭제로도 생긴다.
    #
    # **대시보드 응답에는 이 칸이 없다** — `ZoneListResult.unassigned_aircon_count` 의
    # `exclude` 가 그 자리를 막는다.
    unassigned_aircon_count: int

    @classmethod
    def of(cls, result: ZoneListResult) -> "MobileZoneListResult":
        """채널을 모르는 목록을 점주 앱 모양으로 접는다."""
        return cls(
            items=[MobileZoneListItemResult.of(item) for item in result.items],
            unassigned_aircon_count=result.unassigned_aircon_count,
        )


class ListZonesUsecase:
    """한 매장의 존 전부를 각자의 배정 에어컨·운영 모드와 함께 화면 모양으로 낸다."""

    def __init__(
        self,
        zone_queries: ZoneQueries,
        zone_mode_queries: ZoneModeQueries,
        store_queries: StoreQueries,
        zone_schedule_queries: ZoneScheduleQueries,
        zone_mode_service: ZoneModeService,
        zone_temperature_service: ZoneTemperatureService,
        zone_schedule_rule_judgement_service: ZoneScheduleRuleJudgementService,
        clock: Callable[[], datetime] = utc_now,
    ):
        # 조회 포트를 직접 받는다 — 얹을 판정이 없어 도메인 서비스를 지나지 않는다
        # (`ZoneService` 모듈 docstring). 구현체는 배선이 정한다(의존성 역전 유지).
        #
        # 모드 축이 **다른 포트**인 것은 그 판정이 존별 *"앞선 마지막 살아 있는 지시"* 라
        # 존 조회와 다른 조인이기 때문이다(`ZoneModeQueries` docstring). 그것을 `ZoneQueries`
        # 에 얹으면 import-linter 독립성 계약 노드 하나가 두 축을 함께 뜻하게 된다.
        self.zone_queries = zone_queries
        self.zone_mode_queries = zone_mode_queries
        # 대표 온도와 구역 미배정 대수의 재료는 **에어컨별 최신 리딩**이라 매장 축 조회에서
        # 온다(한 문장을 둘이 나눠 쓴다). 존 축 포트에
        # 얹지 않은 것은 그 리딩이 존이 아니라 에어컨에 달려 있어서고(`aircons.zone_id` 로
        # 묶는다), 이 조회가 이미 매장 전체를 한 번에 내므로 존마다 묻는 자리가 안 생긴다.
        self.store_queries = store_queries
        # 시간표 축도 **조회 포트**로 받는다 — 정본 포트(`ZoneScheduleRepository`)를 지나는
        # 도메인 서비스(`ZoneScheduleService`)는 존 하나씩 읽으므로 목록에서 쓰면 N+1 이고,
        # 그 N 은 화면이 그리는 존 수 그대로다. 그 포트가 존별 판정을 매장 단위 문장으로
        # 내려 둔 것이 이 조회다(`ZoneScheduleQueries` 모듈 docstring).
        self.zone_schedule_queries = zone_schedule_queries
        # 판정도 함께 받는다 — 조회에 없는 존의 배지를 그 판정에게 물어 받는다(`_badge`).
        self.zone_mode_service = zone_mode_service
        # 존 대표 온도 판정 — 예전엔 이 파일의 비공개 메서드였다. 도메인 서비스로
        # 승격한 것은 발사기(`DispatchZoneScheduleUsecase`)의 규칙 판정이 같은 계산을
        # 써야 해서다(`ZoneTemperatureService` 모듈 docstring) — 두 벌이면 화면과 실제가
        # 갈린다.
        self.zone_temperature_service = zone_temperature_service
        # 규칙 조건 판정(S4) — 발사기와 같은 인스턴스를 나눠 쓴다. `rule_status` 가 이
        # 서비스로 매 조회마다 다시 낸 값이다(저장하지 않는다, 정본 문서 §2 #3).
        self.zone_schedule_rule_judgement_service = zone_schedule_rule_judgement_service
        # 모드는 컬럼이 아니라 시각으로 갈리는 판정이라 이 창구가 시각을 쥔다.
        self.clock = clock

    def execute(self, store_id: UUID) -> ZoneListResult:
        """매장의 존 전부를 각자의 배정 에어컨·모드 배지와 함께 화면 모양으로 낸다.

        1. 판정 시각을 한 번 읽는다 — 두 조회가 다른 시각을 보면 목록 안에서 과거와 미래가
           어긋난다.
        2. 매장의 존을 배정 에어컨까지 묶어 조회한다.
        3. 같은 매장의 존별 현재 모드를 **한 번에** 조회해 존 축으로 접는다 — 존마다
           물으면 N+1 이고 그 N 은 화면이 그리는 존 수 그대로다.
        4. 같은 매장의 에어컨별 최신 리딩을 **한 번에** 조회한다 — 존별 대표 온도와 구역
           미배정 대수가 이 한 목록에서 나온다.
        5. 그 시각을 매장 벽시계로 접어(`to_kst`) 존별 지금 구간·다음 전환을 **한 번에**
           조회한다 — 요일과 시각이 판정 좌표라 UTC 로 물으면 자정 언저리에 하루가 어긋난다.
        6. 하나씩 결과 타입으로 옮겨 봉투에 담고, 봉투에 미배정 대수를 함께 싣는다.

        존이 없는 매장은 빈 목록이다 — 정상이라 예외로 올리지 않는다. **없는 매장도 빈
        목록**이다: 존재 판정은 조회 갈래의 일이 아니다(`ZoneQueries` 계약).

        접힌(INACTIVE) 존도 함께 나간다. 거르는 축을 안 여는 것은 오늘 거르는 화면이 없어서고,
        읽는 쪽이 빼려면 `status` 로 판정한다.

        대표 온도는 배정 에어컨의 **stale 아닌** 최신 리딩들의 산술 평균이고 소수 첫째
        자리에서 반올림한다. 셀 것이 하나도 없는 존은 `None` 이다 — 화면이 `--` 를 그린다.

        설정값과 다음 전환은 **비는 뜻이 서로 다르다.** `setpoint_c` 가 비면 지금 구간이
        설정 온도로 도는 중이 아니다 — `OFF`(냉방을 안 하는 구간)이거나 `RULE`(조건이
        맡는 구간, S4)이고, 둘을 가르는 것은 `schedule_kind` 다. `next_switch_at` 이 비면
        *"그 요일 끝까지 안 바뀜"* 이다 — 한 줄에서 둘 다 빌 수 있고 그것도 정상이다
        (시간표를 아직 안 짠 존).

        구역 미배정 대수는 존 줄이 아니라 **봉투**에 실린다 — 어느 존에도 안 걸린 에어컨은
        그릴 줄이 없어서다. 배정이 다 끝난 매장은 0 이고, 그것도 정상이다.

        Args:
            store_id: 목록의 경계가 되는 매장.

        Returns:
            존 상세와 모드 배지, 그리고 구역 미배정 에어컨 대수를 담은 봉투.
            `items` 의 정렬은 생성순이다 — 정하는 것은
            조회 어댑터 `PostgresZoneQueries.find_zones_with_aircons` 이고(`zones.created_at`
            오름차순), 이 유즈케이스는 `ZoneRepository` 를 아예 안 만진다.
        """
        now = self.clock()
        views = self.zone_queries.find_zones_with_aircons(store_id)
        badges = {
            view.zone_id: ZoneModeBadgeResult.of(view)
            for view in self.zone_mode_queries.find_modes_by_store(store_id=store_id, now=now)
        }
        # 이 목록을 **여기서 한 번** 읽는다 — 대표 온도와 미배정 대수가 같은 재료를 쓰므로
        # 각자 읽게 두면 같은 화면을 그리는 데 문장이 둘이 된다.
        snapshots = self.store_queries.list_store_aircon_snapshots(str(store_id))
        temperatures = self.zone_temperature_service.temperatures_by_zone(snapshots, now)
        runs = self._runs(store_id, now)
        items: list[ZoneListItemResult] = []
        for view in views:
            # 시간표가 빈 존은 키가 없다 — 그 존의 답은 *"지금 꺼짐 · 다음 전환 없음"* 이라
            # 두 칸이 모두 빈 줄과 같다(그 계약은 `ZoneScheduleQueries` 가 든다).
            run = runs.get(view.zone.id)
            badge = self._badge(badges, view.zone.id, now)
            # `rule` 은 `run.kind` 가 `RULE` 일 때만 값이 있다(`ZoneSchedule` 불변식) —
            # 그렇지 않은 run(또는 run 자체가 없는 존)은 `None` 이다.
            rule = run.rule if run is not None else None
            # `rule_status` 는 **조회할 때마다 다시 낸다**(정본 문서 §2 #3) — 서버는 규칙이
            # 마지막에 무엇을 보냈는지 저장하지 않는다. 발사기와 같은 함수를 쓴다
            # (`ZoneScheduleRuleJudgementService.judge`).
            #
            # ⚠️ **`MANUAL` 이거나 존이 `INACTIVE` 면 `None` 이다.** 발사기는 매장
            # `ACTIVE` → 존 `ACTIVE`(`Zone.is_controllable`) → 모드 `AUTO` 셋을 다 지나야
            # 규칙을 판정한다(`DispatchZoneScheduleUsecase.execute` 1·2·5번 게이트) —
            # 그중 하나라도 안 서면 발사기가 그 존을 건너뛰어 아무것도 안 쏜다.
            # 여기서 게이트를 덜 보고 값을 채우면 화면은 "지금 규칙으로 23℃ 냉방 중이에요"
            # 로 뜨는데 실제로는 에어컨이 그 값을 받은 적이 없다 — 화면과 실제가 갈리는
            # 자리를 이 판이 최대 실패로 다룬다(2026-09-21 검수).
            #
            # NOTE 매장 축 게이트(`Store.is_controllable`)는 아직 안 본다 — 이 유즈케이스는
            # `Store` 를 안 읽는다(`execute(store_id)` 가 세션조차 모른다, 모듈 docstring).
            # 매장이 `ACTIVE` 가 아니면 이 목록 자체가 안 불리는 오늘의 호출 경로에서는
            # 드러나지 않지만, 매장 축을 안전하게 넣으려면 `StoreQueries` 를 새로 받아야
            # 하므로 이번 수선(존 축)과 범위를 분리했다. 매장 상태를 직접 들여다보는 호출
            # 경로가 생기면 이 자리에도 `Store.is_controllable()` 게이트를 더해야 한다.
            rule_status = (
                self.zone_schedule_rule_judgement_service.judge(rule, temperatures.get(view.zone.id))
                if rule is not None and badge.mode is OperationMode.AUTO and view.zone.is_controllable()
                else None
            )
            items.append(
                ZoneListItemResult.of(
                    ZoneDetailResult.of(view),
                    badge,
                    temperature_c=temperatures.get(view.zone.id),
                    setpoint_c=run.setpoint_c if run is not None else None,
                    next_switch_at=run.next_switch_at if run is not None else None,
                    next_schedule_kind=run.next_schedule_kind if run is not None else None,
                    next_setpoint_c=run.next_setpoint_c if run is not None else None,
                    # 시간표가 빈 존(`run is None`)도 `OFF` 다 — `ZoneScheduleRunView.kind`
                    # 가 이미 그 뜻으로 채워 나오지만(포트 계약), 답 자체가 없는 존까지
                    # 그 계약을 지나 여기까지 오지 않으므로 여기서 같은 기본값을 짚는다.
                    schedule_kind=run.kind if run is not None else ScheduleKind.OFF,
                    rule=rule,
                    rule_status=rule_status,
                )
            )
        return ZoneListResult(
            items=items,
            # 미배정은 같은 목록을 한 번 더 훑어 센다 — 존 축으로 접지 않는 값이라
            # `_temperatures` 에 얹으면 그 함수가 두 가지를 돌려주게 된다.
            unassigned_aircon_count=sum(1 for snapshot in snapshots if snapshot.zone_id is None),
        )

    def _runs(self, store_id: UUID, now: datetime) -> dict[UUID, ZoneScheduleRunView]:
        """존별 지금 구간 — 매장 시간표를 한 번 읽어 존 축으로 접는다. KST 로 접는 자리다.

        갈라 둔 것은 `execute` 의 조립부에 시간대 변환이 섞이면 그 식이 안 읽히기 때문이다.
        시각은 `execute` 가 쥔 것을 그대로 받는다 — 여기서 다시 읽으면 배지·대표 온도와
        한 목록 안에서 다른 시각을 본다.
        """
        # 앱 시계는 UTC 고 전환점 좌표는 매장 벽시계다 — `ZoneInfo` 를 여는 파일은
        # `app.common.clock` 하나뿐이라 그 변환을 빌려 쓴다(그 모듈 §8).
        wall = to_kst(now)
        return {
            view.zone_id: view
            for view in self.zone_schedule_queries.find_runs_by_store(
                store_id=store_id, iso_weekday=wall.isoweekday(), at=wall.time()
            )
        }

    def _badge(
        self, badges: dict[UUID, ZoneModeBadgeResult], zone_id: UUID, now: datetime
    ) -> ZoneModeBadgeResult:
        """그 존의 배지 — 모드 조회에 없는 존이면 지시가 하나도 없을 때의 답을 쓴다.

        모드 조회도 존 전량을 주어로 삼으므로(그 포트 계약) 두 조회가 같은 존 집합을 본다.
        갈리는 것은 그 사이에 존이 생기거나 지워진 경우뿐이고, 그때도 목록에서 존이 사라지게
        두지 않는다 — 모드를 모르는 존은 화면에 그릴 수 없다.

        **기본값을 여기서 적지 않는다.** `AUTO` 라는 답의 정본은 도메인이라, 지시가 빈
        목록일 때의 판정을 그대로 물어 받는다(`ZoneModeService.resolve_mode`).
        """
        badge = badges.get(zone_id)
        if badge is not None:
            return badge
        return ZoneModeBadgeResult(mode=self.zone_mode_service.resolve_mode([], now))
