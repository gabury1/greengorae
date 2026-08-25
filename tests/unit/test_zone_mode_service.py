"""domain/services/zone — 모드 행 목록에서 "지금 어느 모드인가" 를 읽는 판정의 경계 테스트.

행 하나로는 못 답하는 것만 여기 있다 — 한 행의 불변식과 취소 전이는
`tests/unit/test_zone_operation_mode_entity.py` 가 진다. 여기서 못박는 것은 넷이다.

1. **아무 지시가 없으면 AUTO 인가** — 존이 태어나자마자 모드 행이 0개다. 여기서 답이 없으면
   창구마다 "행이 없을 때" 를 따로 정해 기본값이 경로마다 갈린다.
2. **미래 행이 지금으로 새지 않는가** — 복귀 예약이 미래 `auto` 행이라, 이 경계가 무너지면
   *"8시간 뒤 자동"* 이 누른 즉시 자동으로 돌아간다.
3. **취소된 행이 안 잡히는가** — 취소는 소프트라 행이 남는다. 걸러지지 않으면 무른 예약이
   나중에 되살아난다.
4. **경계가 `effective_at <= now` 인가** — 저장 질의(`... WHERE effective_at <= now()
   AND cancelled_at IS NULL ORDER BY effective_at DESC LIMIT 1`)와 같은 술어라야,
   나중에 판정을 SQL 로 내려도 답이 같다.

시각을 안 쥐는 형태도 여기서 지켜진다 — 이 파일은 DB 도 `utc_now` 도 안 쓰고 `now` 를 넘긴다.
"""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from app.core.domain.models.zone.enums.operation_mode import OperationMode
from app.core.domain.models.zone.operation_mode import ZoneOperationMode
from app.core.domain.services.zone.zone_mode_service import ZoneModeService


# 포트를 안 드는 판정이라 세우는 데 재료가 없고, 호출 사이에 남는 값도 없다 —
# 한 인스턴스를 파일 전체가 나눠 써도 답이 갈리지 않는다.
SERVICE = ZoneModeService()

NOW = datetime(2026, 8, 21, 12, 0, tzinfo=timezone.utc)
ZONE_ID = uuid4()


def _row(
    mode: OperationMode,
    effective_at: datetime,
    *,
    cancelled_at: datetime | None = None,
) -> ZoneOperationMode:
    return ZoneOperationMode(
        id=uuid4(),
        zone_id=ZONE_ID,
        mode=mode,
        effective_at=effective_at,
        cancelled_at=cancelled_at,
        actor_member_id=None,
        created_at=NOW - timedelta(days=1),
    )


class TestResolveMode:
    def test_행이_하나도_없으면_자동이다(self):
        assert SERVICE.resolve_mode([], NOW) is OperationMode.AUTO

    def test_앞선_행이_하나도_없으면_자동이다(self):
        # 미래 예약만 있는 상태 — 아직 아무것도 발동하지 않았다.
        rows = [_row(OperationMode.MANUAL, NOW + timedelta(minutes=1))]

        assert SERVICE.resolve_mode(rows, NOW) is OperationMode.AUTO

    def test_효력_시각과_같은_순간은_포함한다(self):
        # 경계 포함 — 5분 틱이 정각에 도는 물건이라 이 시각이 늘 경계에 선다.
        rows = [_row(OperationMode.MANUAL, NOW)]

        assert SERVICE.resolve_mode(rows, NOW) is OperationMode.MANUAL

    def test_앞선_것_중_가장_늦은_행이_이긴다(self):
        # 순서가 섞여 와도 답이 같다.
        rows = [
            _row(OperationMode.MANUAL, NOW - timedelta(hours=3)),
            _row(OperationMode.AUTO, NOW - timedelta(hours=5)),
            _row(OperationMode.MANUAL, NOW - timedelta(hours=8)),
        ]

        assert SERVICE.resolve_mode(rows, NOW) is OperationMode.MANUAL

    def test_복귀_예약이_지나면_자동으로_돌아온다(self):
        # "8시간 뒤 자동" 이 발동하는 자리 — 만료 시각에 무엇을 실행시키지 않는다.
        rows = [
            _row(OperationMode.MANUAL, NOW - timedelta(hours=9)),
            _row(OperationMode.AUTO, NOW - timedelta(hours=1)),
        ]

        assert SERVICE.resolve_mode(rows, NOW) is OperationMode.AUTO

    def test_복귀_예약_전에는_수동_그대로다(self):
        rows = [
            _row(OperationMode.MANUAL, NOW - timedelta(hours=1)),
            _row(OperationMode.AUTO, NOW + timedelta(hours=7)),
        ]

        assert SERVICE.resolve_mode(rows, NOW) is OperationMode.MANUAL

    def test_취소된_행은_안_잡힌다(self):
        # 무른 수동 지시가 남아 있어도 지금은 자동이다.
        rows = [
            _row(
                OperationMode.MANUAL,
                NOW - timedelta(hours=1),
                cancelled_at=NOW - timedelta(minutes=30),
            )
        ]

        assert SERVICE.resolve_mode(rows, NOW) is OperationMode.AUTO

    def test_취소된_행_뒤에는_그_앞_행이_이어진다(self):
        # 되돌아갈 자리는 "취소 안 된 것 중 가장 늦은 것" 이지 무조건 자동이 아니다.
        rows = [
            _row(OperationMode.MANUAL, NOW - timedelta(hours=5)),
            _row(
                OperationMode.AUTO,
                NOW - timedelta(hours=1),
                cancelled_at=NOW - timedelta(minutes=30),
            ),
        ]

        assert SERVICE.resolve_mode(rows, NOW) is OperationMode.MANUAL
