"""모바일 앱 '최근 이벤트' 피드 유스케이스.

핵심 책임:
- **표시 대상이 무엇인가**를 정하고(아래 `DISPLAYABLE_*`), 그 판정을 값으로 조회 포트에
  넘긴다 — 규칙의 정본은 여기 하나이고 SQL 에 사본이 안 생긴다.
- 원천 소스(comfort_feedback / device_commands)를 사용자 표시용 dict로 투영한다.

주요 협력자:
- 포트: app.core.ports.queries.feedback_queries.FeedbackQueries (원천 조회 계약)
- read model: app.core.ports.contracts.store.RecentEventSourceView (투영 대상 값)
- contract: app.core.ports.contracts.command.Command (IR 모드 계약 — 라벨표의 정본)
- application: auth.MobileSession (요청자의 store_id 스코프)

⚠️ **2026-08-03: 거르기와 페이지네이션이 SQL 로 내려갔다.** 전 판본은 조회 포트가 최신 500행을
하드캡으로 잘라 주고 여기서 파이썬으로 걸렀다 — 그 500칸을 표시 대상 아닌 행이 대부분 먹어
한 매장에서 표시 가능한 549건 중 481건이 **어떤 커서로도 도달 불가**였다. 거르기와 자르기가
다른 층에 있으면 자르는 쪽이 무엇을 자르는지 모른다.

⚠️ **커서는 유지한다.** 캡을 걷고 나니 커서가 실제로 값을 하고(깊은 과거로 갈 수 있다),
모바일 앱이 이미 이 토큰으로 무한 스크롤한다 — 형식을 바꾸면 배포 순간 진행 중인 세션이
깨진다. 다만 정렬키 재조립·인코딩·위조 방어는 `common/pagination.CursorCodec` 으로 옮겼고
(다른 목록 엔드포인트도 쓸 자리다), 정렬 자체는 SQL 이 한다.
"""

from datetime import datetime
from typing import Any, Optional

from app.common.error import AppException, MobileErrorCode
from app.common.pagination import CursorCodec
from pydantic import BaseModel, Field
from app.core.domain.models.auth.values.session import MobileSession
from app.core.ports.contracts.command import Command
from app.core.ports.contracts.store import RecentEventSourceView
from app.core.ports.queries.feedback_queries import FeedbackQueries


# 표시 대상 판정 — **이 셋이 정본이다.** 조회 포트가 이 값을 받아 SQL 술어로 옮긴다(그쪽
# docstring). 여기 두는 이유는 "무엇을 손님에게 보여주나" 가 저장 계약이 아니라 화면 규칙이라서다.
# 이 엔드포인트의 커서 규격 — 정렬 키 이름과 실패 코드를 한 자리에 묶는다.
# `fields` 순서는 어댑터의 `ORDER BY`·keyset 튜플과 **같아야 한다**(그쪽 주석 참조).
RECENT_EVENTS_CURSOR = CursorCodec(
    fields=("created_at", "source_type", "source_id"),
    invalid=MobileErrorCode.INVALID_MOBILE_RECENT_EVENTS_CURSOR,
)

DISPLAYABLE_COMMAND_STATUSES = ("ACKED",)  # 실제로 기기에 닿아 수신확인된 것만
DISPLAYABLE_COMMAND_TYPES = ("IR_SEND",)

STATUS_LABELS = {
    "reflected": "요청 반영",
    "applied": "적용 완료",
}

# 저장된 `payload["mode"]` 는 **펌웨어 계약상 uint** 다(protocol.h:96). 그 매핑의 정본은
# `Command._IR_MODE_MAP`(문자열→uint) 하나이고, 여기서는 그것을 **뒤집어서** 쓴다 —
# 표를 손으로 한 벌 더 두면 계약이 바뀔 때 화면만 낡는다.
#
# ⚠️ 전 판본은 소문자 문자열 키 표(`{"cool": "냉방", …}`)였고, 그 모양을 만드는 프로덕션
# 코드가 없었다 — 그 문자열의 생산자는 이 표 자신과 `dev_seed.py` 뿐이었다. 즉 **개발용
# 시드의 모양을 계약으로 착각한 것**이고, 실 payload(int)가 오면 `isinstance(mode, str)` 이
# 거짓이라 전부 기본값 '냉방' 으로 떨어졌다(2026-08-03 실측: 프로덕션 ACKED IR_SEND 660건
# 중 43건이 이미 오표기, 그중 33건은 전원 끄기가 "냉방 적용"으로 나가던 것).
#
# 그래서 이 표는 손으로 안 적고 계약에서 파생시킨다. 그 계약을 누가 함께 쓰는지 재는 명령:
#     grep -rHn "_IR_MODE_MAP" app/ --include=*.py
_MODE_LABELS_BY_CONTRACT: dict[str, str] = {
    "AUTO": "자동",
    "COOL": "냉방",
    "HEAT": "난방",
    "DRY": "제습",
    "FAN": "송풍",
}
MODE_LABELS = {Command._IR_MODE_MAP[key]: label for key, label in _MODE_LABELS_BY_CONTRACT.items()}

# 손님 쾌적도 피드백 종류별 고정 문구 테이블. 피드백은 "접수/반영" 사실만 전하므로
# 온도·모드 같은 동적 값 없이 정적 투영으로 충분하다.
FEEDBACK_PROJECTIONS = {
    "TOO_HOT": {
        "event_type": "comfort_feedback_reflected",
        "action": "더워요 요청 반영",
        "title": "더워요 요청이 반영됐습니다",
        "body": "더워요 요청이 시스템에 반영됐습니다.",
    },
    "TOO_COLD": {
        "event_type": "comfort_feedback_reflected",
        "action": "추워요 요청 반영",
        "title": "추워요 요청이 반영됐습니다",
        "body": "추워요 요청이 시스템에 반영됐습니다.",
    },
    "PAUSE_AUTOMATION": {
        "event_type": "automation_pause_reflected",
        "action": "자동제어 중지 요청 반영",
        "title": "자동제어 중지 요청이 반영됐습니다",
        "body": "자동제어 중지 요청이 시스템에 반영됐습니다.",
    },
}

# 문구 테이블에 없는 피드백 타입은 어차피 화면에 못 올린다 — 즉 **키 집합이 곧 표시 대상**이다.
# 목록을 손으로 한 벌 더 적으면 문구를 추가하면서 여기를 빼먹는 날 그 이벤트가 조용히 사라진다.
DISPLAYABLE_FEEDBACK_TYPES = tuple(FEEDBACK_PROJECTIONS)


# ────────────────────────────────────────────────────────────────────────────
# application · Result — 모바일 '최근 이벤트' 피드 응답 본문
# ────────────────────────────────────────────────────────────────────────────
#
# `GetMobileRecentEventsUsecase.execute` 의 반환이고, 라우터가 `success()` 로 **그대로**
# 내보낸다(어댑터에 응답 타입을 따로 두지 않는다 — 두면 같은 모양이 두 벌이 된다).
#
# 값의 출처: 조회 포트가 준 `RecentEventSourceView` 에서 **필요한 것만 골라** 옮겨 담는다.
# 통째로 품지 않는다 — `payload`·`command_source` 같은 내부 필드는 밖으로 안 나간다.
#
# ⚠️ **필드가 곧 외부 계약이다.** 이름·순서·구조를 바꾸면 소비자가 깨진다(모바일 앱이 이
# 모양을 파싱한다). 선언 순서가 그대로 응답 JSON 의 키 순서이고, wire 스냅샷이 그 바이트를 잰다.
# ⚠️ **View 와 다른 경계다.** `RecentEventSourceView` 는 저장소 → usecase 의 입구 타입이고
# 이 셋은 usecase → 채널 밖의 출구 타입이다. 같은 파일에 두면 안 된다(부품 규율 `Result`).


class RecentEventDetailRowResult(BaseModel):
    """상세 한 줄 — 화면이 그대로 찍는다."""

    label: str
    value: str


class RecentEventResult(BaseModel):
    """피드 한 항목.

    앱이 무엇을 파싱하고 무엇을 그냥 뿌리는지가 갈린다(2026-08-03 앱 레포 실측):
      · 파싱  `event_type` · `status` — enum 으로 받고 모르는 값은 `unknown` 폴백
      · 표시  `action` · `title` · `body` · `detail_rows` — 한국어 문자열을 그대로 찍는다
    그래서 앞의 둘은 값을 함부로 못 바꾸고, 뒤의 것들은 문구를 고쳐도 앱이 안 깨진다.
    """

    id: str
    event_type: str
    created_at: str
    location: Optional[str] = None
    action: str
    status: str
    title: str
    body: str
    detail_rows: list[RecentEventDetailRowResult] = Field(default_factory=list)


class RecentEventsPageResult(BaseModel):
    """피드 한 페이지. `next_cursor` 가 `None` 이면 마지막이다.

    ⚠️ 전 판본은 생 dict 를 뱉었다. 그러면 `next_cursor` 키를 빠뜨리거나 오타를 내도 조용히
    통과한다 — 라우터가 `success()` 로 직행시켜 응답 DTO 가 런타임에 안 돌기 때문이다.
    타입으로 세우면 그 자리를 pydantic 이 잡는다(실측: `nextCursor=` 오타가 이제 빨개진다).
    """

    items: list[RecentEventResult] = Field(default_factory=list)
    next_cursor: Optional[str] = None


class GetMobileRecentEventsUsecase:
    def __init__(self, feedback_repository: FeedbackQueries):
        self.feedback_repository = feedback_repository

    def execute(self, session: MobileSession, limit: int, cursor: str | None) -> RecentEventsPageResult:
        # 스코프는 세션의 store_id로 한정 — 남의 매장 이벤트가 새지 않도록.
        # 표시 대상 판정(아래 세 상수)은 **여기가 정본**이고, 조회 포트는 그 값을 술어로
        # 옮기기만 한다. 거르기가 SQL 에서 일어나야 페이지가 표시 가능한 집합 위에서 돈다 —
        # 전 판본은 파이썬에서 걸러서 잘린 창(500 하드캡) 위에 페이지를 얹고 있었다.
        after = self._decode_cursor(cursor) if cursor else None
        # `limit + 1` — 한 개가 더 오면 다음 페이지가 있다는 뜻이다. 그 여분은 응답에서 자른다.
        # 이 판정이 없으면 마지막 페이지에도 `next_cursor` 가 나가 클라이언트가 빈 페이지를
        # 한 번 더 부른다(무해하지만 거짓 신호다).
        sources = self.feedback_repository.list_recent_event_sources(
            store_id=session.store_id,
            command_statuses=DISPLAYABLE_COMMAND_STATUSES,
            command_types=DISPLAYABLE_COMMAND_TYPES,
            feedback_types=DISPLAYABLE_FEEDBACK_TYPES,
            limit=limit + 1,
            after=after,
        )
        has_more = len(sources) > limit
        page = sources[:limit]
        # SQL 이 이미 표시 대상만 줬으므로 `_project` 는 여기서 None 을 낼 수 없다.
        return RecentEventsPageResult(
            items=[self._project(source) for source in page],
            next_cursor=self._encode_cursor(page[-1]) if has_more and page else None,
        )

    @staticmethod
    def _decode_cursor(cursor: str) -> tuple[datetime, str, str]:
        """토큰 → 정렬 키. 시각 파싱은 여기 몫이다(헬퍼는 문자열까지만 본다)."""
        key = RECENT_EVENTS_CURSOR.decode(cursor)
        try:
            created_at = datetime.fromisoformat(key["created_at"])
        except ValueError:
            raise AppException(MobileErrorCode.INVALID_MOBILE_RECENT_EVENTS_CURSOR)
        return (created_at, key["source_type"], key["source_id"])

    @staticmethod
    def _encode_cursor(source: RecentEventSourceView) -> str:
        return RECENT_EVENTS_CURSOR.encode(
            created_at=source.created_at.isoformat(),
            source_type=source.source_type,
            source_id=source.source_id,
        )

    def _project(self, source: RecentEventSourceView) -> RecentEventResult | None:
        # 원천 종류에 따라 서로 다른 투영 규칙으로 분기. 미지원 종류는 None(=피드에서 제외).
        if source.source_type == "comfort_feedback":
            return self._project_feedback(source)
        if source.source_type == "device_commands":
            return self._project_device_command(source)
        return None

    def _project_feedback(self, source: RecentEventSourceView) -> RecentEventResult | None:
        projection = FEEDBACK_PROJECTIONS.get(source.feedback_type or "")
        # 테이블에 없는 피드백 타입은 표시 대상 아님.
        if projection is None:
            return None
        return self._event(
            source=source,
            event_type=projection["event_type"],
            action=projection["action"],
            status="reflected",
            title=projection["title"],
            body=projection["body"],
            location=None,
            details=[
                ("동작", projection["action"]),
                ("상태", STATUS_LABELS["reflected"]),
            ],
        )

    def _project_device_command(self, source: RecentEventSourceView) -> RecentEventResult | None:
        # 표시 대상 필터(ACKED · IR_SEND)는 **SQL 이 이미 걸렀다**(`DISPLAYABLE_*` 를 조회
        # 포트에 넘긴다). 여기 같은 술어를 한 번 더 두면 규칙이 두 벌이 되고, 둘 중 하나만
        # 바뀌는 날 조용히 갈린다 — 그래서 안 둔다.

        payload = source.payload or {}
        mode_label = self._mode_label(payload.get("mode"))
        temp_label = self._temp_label(payload.get("temp"))
        actor_label = "자동제어"
        event_type = "automation_applied"

        # 전원 끄기는 `{"power": False}` 하나로 표현된다(`Command.build_ir_command` 계약) —
        # 모드·온도가 없다. 여기서 모드 문구를 빌리면 "껐는데 켰다"고 말하게 된다.
        # 프로덕션에서 `mode` 키 없는 37건 중 33건이 이 모양이다(2026-08-03 실측).
        if payload.get("power") is False:
            action = f"{actor_label}가 전원을 끔"
            body = f"{actor_label}가 전원을 껐습니다."
            operation = "전원 끄기"
        else:
            # 모드를 못 읽으면(계약 밖 값·키 없음) 모드를 **말하지 않는다** — 틀린 모드를
            # 말하는 것보다 안 말하는 쪽이 낫다.
            subject = f"{mode_label} " if mode_label else ""
            if temp_label:
                action = f"{actor_label}가 {subject}{temp_label}로 설정"
                body = f"{actor_label}가 {subject}온도를 {temp_label}로 설정했습니다."
            else:
                action = f"{actor_label}가 {subject}설정 적용".replace("  ", " ")
                body = f"{actor_label}가 {subject}설정을 적용했습니다.".replace("  ", " ")
            operation = f"{subject}설정".strip()

        details = []
        if source.location is not None:
            details.append(("대상", source.location))
        details.append(("동작", operation))
        if temp_label is not None and payload.get("power") is not False:
            details.append(("설정 온도", temp_label))
        details.append(("상태", STATUS_LABELS["applied"]))

        return self._event(
            source=source,
            event_type=event_type,
            action=action,
            status="applied",
            title=f"{actor_label} 설정이 적용됐습니다",
            body=body,
            location=source.location,
            details=details,
        )

    def _event(
        self,
        *,
        source: RecentEventSourceView,
        event_type: str,
        action: str,
        status: str,
        title: str,
        body: str,
        location: str | None,
        details: list[tuple[str, str]],
    ) -> RecentEventResult:
        # 두 투영 경로가 공유하는 최종 조립기. id는 종류:원천ID로 안정적 유일키를 만든다.
        # ⚠️ 필드 순서가 곧 wire 키 순서다 — `RecentEventResult` 선언 순서를 따른다.
        created_at = source.created_at.isoformat()
        return RecentEventResult(
            id=f"{source.source_type}:{source.source_id}",
            event_type=event_type,
            created_at=created_at,
            location=location,
            action=action,
            status=status,
            title=title,
            body=body,
            detail_rows=[
                RecentEventDetailRowResult(label="발생 시각", value=created_at),
                *[RecentEventDetailRowResult(label=label, value=value) for label, value in details],
            ],
        )

    def _mode_label(self, mode: Any) -> str | None:
        """계약 uint → 한글. 모르는 값이면 `None`(= 모드를 말하지 않는다).

        ⚠️ **기본값을 두지 마라.** 전 판본은 못 읽는 값에 '냉방' 을 냈고, 그 기본값이 실
        payload 전체를 삼켰다. 모르면 모른다고 하는 쪽이 틀린 말을 하는 쪽보다 낫다 —
        문구 조립이 `None` 을 받으면 모드를 뺀 문장을 만든다.
        """
        if isinstance(mode, bool) or not isinstance(mode, int):
            return None
        return MODE_LABELS.get(mode)

    def _temp_label(self, temp: Any) -> str | None:
        # 온도 미지정(송풍 등)이면 라벨 없음 → 상위 분기가 "모드만" 문구를 택한다.
        if temp is None:
            return None
        return f"{self._number_label(temp)}도"

    def _number_label(self, value: Any) -> str:
        # 24.0 → "24"처럼 불필요한 소수부를 정리해 사람이 읽기 좋은 온도 문자열로.
        number = float(value)
        if number.is_integer():
            return str(int(number))
        return str(number).rstrip("0").rstrip(".")
