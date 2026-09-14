"""모드 전환 창구의 단위 테스트 — Fake 저장소로 돈다.

여기서 재는 것은 **유즈케이스가 소유한 것들**이다: 복귀 예약이 *"두 행"* 으로 서는가,
복귀가 없을 때 *"해제할 때까지"* 한 행인가, 과거 시각과 자동에 건 예약을 어느 어휘로
접는가, 그 거절이 **저장 전에** 나가는가, 남의 매장 존을 막는가, 그리고 주입된 시계를
실제로 쓰는가.

**여기서 안 재는 것**: 발행 SQL·락 순서·미래 행 취소의 트랜잭션 경계
(`tests/unit/test_zone_operation_mode_repository_contract.py` ·
`tests/integration/test_postgres_zone_operation_mode_repository_db.py`)와 응답 바이트
(`tests/wire/`).

NOTE `FakeZoneOperationModeRepository` 를 이 파일에 두고 `tests/conftest.py` 로 안 올린 것은
    오늘 쓰는 테스트가 여기뿐이기 때문이다(형제 파일의 `FakeZoneScheduleRepository` 와 같은
    근거). 두 번째 소비자가 생기면 그때 올린다.
"""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.common.dependencies import get_current_session, get_dashboard_admin_session
from app.common.error import AppException, ZoneErrorCode
from app.common.error.error_handler import register_error_handlers
from app.core.adapters.inbound.api_v1_router import api_v1_router
from app.core.application.zone.zone.create_zone_usecase import CreateZoneUsecase
from app.core.application.zone.mode.set_zone_operation_mode_usecase import SetZoneOperationModeUsecase
from app.core.domain.models.auth.values.session import DashboardSession, MobileSession
from app.core.domain.models.zone.enums.operation_mode import OperationMode
from app.core.domain.models.zone.operation_mode import ZoneOperationMode
from app.core.domain.services.zone.zone_mode_service import ZoneModeService
from app.core.domain.services.zone.zone_service import ZoneService
from app.core.ports.repositories.zone_operation_mode_repository import ZoneOperationModeRepository
from tests.conftest import FakeStoreQueries, FakeZoneRepository

ADMIN = DashboardSession(
    member_id="019700aa-0000-7000-8000-0000000000a1", email="a@example.com", is_platform_admin=True
)
NOW = datetime(2026, 8, 21, 9, 0, 0, tzinfo=timezone.utc)
UNTIL = NOW + timedelta(hours=8)


class FakeZoneOperationModeRepository(ZoneOperationModeRepository):
    """모드 저장 포트의 대역 — **취소가 슬롯 안에 있다**는 계약을 실물과 같이 든다.

    `schedule` 이 살아 있는 미래 행을 먼저 접고 새 지시를 넣는다. 이 대역이 취소를 빼면
    *"지난 예약의 `AUTO` 가 나중에 발동한다"* 는 사고가 테스트 세상에서만 안 난다.

    존 부재를 **빈 목록**으로 말하는 것도 실물과 같다(존 락 0행) — 그것을 404 로 옮기는
    것이 창구의 일이고, 이 대역이 재는 계약이다.
    """

    def __init__(self, zones: FakeZoneRepository, clock):
        self.zones = zones
        self.clock = clock
        self.rows: dict[UUID, list[ZoneOperationMode]] = {}

    def find_effective(self, *, zone_id: UUID, now: datetime):
        alive = [
            row for row in self.rows.get(zone_id, []) if row.cancelled_at is None and row.effective_at <= now
        ]
        return max(alive, key=lambda row: row.effective_at, default=None)

    def schedule(self, *, zone_id: UUID, rows: list[ZoneOperationMode]) -> list[ZoneOperationMode]:
        # 실물은 존 락 SELECT 로 부재를 본다 — 대역은 존 대역에 물어 같은 세상을 본다.
        if not any(zone.id == zone_id for zone in self.zones.zones.values()):
            return []
        now = self.clock()
        for row in self.rows.get(zone_id, []):
            if row.cancelled_at is None and row.effective_at > now:
                row.cancel(now=now)
        # 좌표의 존 축은 인자가 정한다 — 엔티티가 든 값을 읽으면 잠근 존 밖으로 지시가 저장된다.
        seated = [row.model_copy(update={"zone_id": zone_id}) for row in rows]
        self.rows.setdefault(zone_id, []).extend(seated)
        return seated


@pytest.fixture
def store_id() -> UUID:
    return uuid4()


@pytest.fixture
def session(store_id) -> MobileSession:
    return MobileSession(member_id=str(uuid4()), store_id=str(store_id), store_role="owner")


@pytest.fixture
def world(fake_zone_repo: FakeZoneRepository, fake_store_queries: FakeStoreQueries, store_id):
    """매장 하나와 그 매장 존 하나가 심긴 세상."""
    fake_store_queries.stores.add(store_id)
    modes = FakeZoneOperationModeRepository(fake_zone_repo, clock=lambda: NOW)
    zone = CreateZoneUsecase(ZoneService(fake_zone_repo, fake_store_queries), clock=lambda: NOW).execute(
        admin=ADMIN, store_id=store_id, name="라운지"
    )
    return {
        "zone_repo": fake_zone_repo,
        "mode_repo": modes,
        "zone_id": zone.id,
        "set": SetZoneOperationModeUsecase(fake_zone_repo, modes, ZoneModeService(), clock=lambda: NOW),
    }


def audit_records(caplog, event: str) -> list:
    return [record for record in caplog.records if getattr(record, "_obs", {}).get("event") == event]


def _set(world, session, mode, *, until=None, zone_id=None):
    return world["set"].execute(
        session=session,
        zone_id=world["zone_id"] if zone_id is None else zone_id,
        mode=mode,
        until=until,
    )


def _seated(world) -> list[ZoneOperationMode]:
    return world["mode_repo"].rows.get(world["zone_id"], [])


# ---------------------------------------------------------------------------
# 전환 — 복귀 예약은 "미래 행" 이다
# ---------------------------------------------------------------------------


def test_복귀_예약은_두_행이다(world, session):
    """**이 판의 요점이다** — 만료를 컬럼이 아니라 행으로 표현한다(닫힌 결정 2026-08-21)."""
    result = _set(world, session, OperationMode.MANUAL, until=UNTIL)

    assert [(row.mode, row.effective_at) for row in _seated(world)] == [
        (OperationMode.MANUAL, NOW),
        (OperationMode.AUTO, UNTIL),
    ]
    assert result.mode is OperationMode.MANUAL
    assert result.until == UNTIL


def test_복귀_시각이_없으면_해제할_때까지다(world, session):
    """무기한이 예외가 아니라 기본이다 — 계절 정지가 정상 운영의 일부다."""
    result = _set(world, session, OperationMode.MANUAL)

    assert [(row.mode, row.effective_at) for row in _seated(world)] == [(OperationMode.MANUAL, NOW)]
    assert result.until is None


def test_자동_전환은_한_행이다(world, session):
    result = _set(world, session, OperationMode.AUTO)

    assert [(row.mode, row.effective_at) for row in _seated(world)] == [(OperationMode.AUTO, NOW)]
    assert result.mode is OperationMode.AUTO
    assert result.until is None


def test_행위자와_지시_시각이_함께_남는다(world, session):
    """*"예약했는데 왜 아직 수동이야"* 에 답하려면 누가 언제 눌렀는지가 있어야 한다."""
    _set(world, session, OperationMode.MANUAL, until=UNTIL)

    assert [str(row.actor_member_id) for row in _seated(world)] == [session.member_id] * 2
    # 한 번의 누름에서 나온 두 행이라 "언제 지시했나" 가 같다. 갈리는 것은 효력 축뿐이다.
    assert {row.created_at for row in _seated(world)} == {NOW}


def test_새_예약이_살아_있는_미래_행을_접는다(world, session):
    """안 접으면 지난 예약의 `AUTO` 가 나중에 발동한다(D5) — 그 취소는 저장소 슬롯 안이다."""
    _set(world, session, OperationMode.MANUAL, until=UNTIL)

    _set(world, session, OperationMode.MANUAL)

    live = [row for row in _seated(world) if row.cancelled_at is None]
    assert [(row.mode, row.effective_at) for row in live] == [
        (OperationMode.MANUAL, NOW),
        (OperationMode.MANUAL, NOW),
    ]


# ---------------------------------------------------------------------------
# 거절 — 전부 저장 앞이다
# ---------------------------------------------------------------------------


def test_지난_복귀_시각은_400이고_저장이_안_된다(world, session):
    with pytest.raises(AppException) as raised:
        _set(world, session, OperationMode.MANUAL, until=NOW - timedelta(minutes=1))

    assert raised.value.error_code is ZoneErrorCode.ZONE_OPERATION_MODE_UNTIL_PAST
    assert _seated(world) == [], "400 인데 지시가 저장됐다"


def test_지금과_같은_시각의_복귀도_접는다(world, session):
    """판정이 `<=` 라 그 예약은 세워지는 순간 이미 지난 것이고, 같은 `effective_at` 둘 중
    무엇이 뽑히는지를 도메인이 정하지 않는다."""
    with pytest.raises(AppException) as raised:
        _set(world, session, OperationMode.MANUAL, until=NOW)

    assert raised.value.error_code is ZoneErrorCode.ZONE_OPERATION_MODE_UNTIL_PAST


def test_자동에_건_복귀_예약은_400이다(world, session):
    """복귀는 *"수동을 언제 놓나"* 의 약속이라 자동에는 놓을 것이 없다."""
    with pytest.raises(AppException) as raised:
        _set(world, session, OperationMode.AUTO, until=UNTIL)

    assert raised.value.error_code is ZoneErrorCode.ZONE_OPERATION_MODE_UNTIL_NOT_ALLOWED
    assert _seated(world) == []


def test_없는_존이면_404고_저장이_안_된다(world, session):
    with pytest.raises(AppException) as raised:
        _set(world, session, OperationMode.MANUAL, zone_id=uuid4())

    assert raised.value.error_code is ZoneErrorCode.ZONE_NOT_FOUND
    assert world["mode_repo"].rows == {}


def test_남의_매장_존은_같은_404다(world):
    """경계를 넘어 보이면 그것만으로 남의 매장 존 id 의 실재가 새어 나간다."""
    stranger = MobileSession(member_id=str(uuid4()), store_id=str(uuid4()), store_role="owner")

    with pytest.raises(AppException) as raised:
        _set(world, stranger, OperationMode.MANUAL)

    assert raised.value.error_code is ZoneErrorCode.ZONE_NOT_FOUND
    assert world["mode_repo"].rows == {}


# ---------------------------------------------------------------------------
# 감사
# ---------------------------------------------------------------------------


def test_전환이_행위자와_복귀_시각을_감사로_남긴다(world, session, caplog):
    with caplog.at_level("INFO"):
        _set(world, session, OperationMode.MANUAL, until=UNTIL)

    records = audit_records(caplog, "zone_operation_mode_set")
    assert len(records) == 1
    payload = records[0]._obs["payload"]
    assert payload["member_id"] == session.member_id
    assert payload["store_id"] == session.store_id
    assert payload["zone_id"] == str(world["zone_id"])
    assert payload["mode"] == "MANUAL"
    assert payload["until"] == UNTIL.isoformat()


def test_거절된_전환은_감사가_안_남는다(world, session, caplog):
    """감사는 저장한 뒤다 — 거절이 "바꿨다" 로 남으면 감사가 거짓말이 된다."""
    with caplog.at_level("INFO"), pytest.raises(AppException):
        _set(world, session, OperationMode.MANUAL, until=NOW - timedelta(minutes=1))

    assert audit_records(caplog, "zone_operation_mode_set") == []


# ---------------------------------------------------------------------------
# 라우터 관통 — wire 가 못 보는 자리
#
# `tests/wire/` 는 유즈케이스를 stub 으로 갈아끼우고 그 stub 이 아무 인자나 받으므로,
# 라우터가 세션을 안 넘기거나 DTO 키를 잘못 풀어도 그쪽은 초록으로 남는다.
# ---------------------------------------------------------------------------


def _wired_client(world, session):
    app = FastAPI()
    app.include_router(api_v1_router)
    register_error_handlers(app)
    app.state.container = SimpleNamespace(set_zone_operation_mode_usecase=world["set"])
    app.dependency_overrides[get_current_session] = lambda: session
    app.dependency_overrides[get_dashboard_admin_session] = lambda: ADMIN
    return TestClient(app, raise_server_exceptions=False)


def test_라우터가_본문을_유즈케이스까지_넘긴다(world, session):
    client = _wired_client(world, session)

    response = client.post(
        f"/api/v1/mobile/zones/{world['zone_id']}/operation-mode",
        json={"mode": "MANUAL", "until": UNTIL.isoformat()},
    )

    assert response.status_code == 200, response.text[:200]
    assert response.json()["data"]["mode"] == "MANUAL"
    assert [(row.mode, row.effective_at) for row in _seated(world)] == [
        (OperationMode.MANUAL, NOW),
        (OperationMode.AUTO, UNTIL),
    ]


def test_라우터가_지난_시각을_400으로_낸다(world, session):
    """유즈케이스의 거절이 무번역 500 으로 새지 않는지 — 이 경로에서만 보인다."""
    client = _wired_client(world, session)

    response = client.post(
        f"/api/v1/mobile/zones/{world['zone_id']}/operation-mode",
        json={"mode": "MANUAL", "until": (NOW - timedelta(hours=1)).isoformat()},
    )

    assert response.status_code == 400, response.text[:200]
    assert response.json()["code"] == "ZONE_OPERATION_MODE_UNTIL_PAST"


def test_오프셋_없는_시각은_422다(world, session):
    """어느 순간인지가 안 정해진 값이라 *"지났나"* 를 물을 수조차 없다 — 모양이라 DTO 가 막는다."""
    client = _wired_client(world, session)

    response = client.post(
        f"/api/v1/mobile/zones/{world['zone_id']}/operation-mode",
        json={"mode": "MANUAL", "until": "2026-08-21T20:00:00"},
    )

    assert response.status_code == 422, response.text[:200]


def test_라우터가_모르는_모드를_422로_막는다(world, session):
    client = _wired_client(world, session)

    response = client.post(
        f"/api/v1/mobile/zones/{world['zone_id']}/operation-mode",
        json={"mode": "PAUSE"},
    )

    assert response.status_code == 422, response.text[:200]
