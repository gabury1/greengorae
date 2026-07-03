"""TG-148 사이클3 통합 테스트 — tick 파이프라인 (R·K·P·F 그룹).

로컬 Postgres(compose)가 떠 있을 때만 실행. 없으면 pytest.skip.
Alembic head(20260703_0001 포함)까지 마이그레이션이 적용돼 있어야 한다.

테스트 전략:
  - AutoControlUsecase는 실 Postgres repos(override_repo, store_repo) + Fake device/sensor repos 조합.
  - 에어컨·허브·센서 등 물리 장치는 FakeDeviceRepo / FakeSensorService로 대체 —
    DB에 실 device 행 없이도 tick 로직만 검증한다.
  - now를 고정 datetime으로 주입 → 결정론적 테스트.

케이스:
  R1  last_occupied=NULL(첫 배포) → OK (엣지 판정 보류, decide 실행)
  R2  last_occupied=True, occupied=False → 하강엣지 OFF 1회 발행 + FELL_EDGE
  R3  last_occupied=False, occupied=False → false steady, 발행 0 + FALSE_STEADY
  R4  하강엣지 발행 후 다음 tick → FALSE_STEADY (이중발행 없음)

  K1  off override active(steady) → OFF_STEADY, 발행 0
  K2  off override 진입엣지 → OFF_GATE, IR OFF 발행
  K3  off 해제(cancel) 후 다음 tick → resolve 복귀 (OK 또는 FALSE_STEADY)

  P1  probe override 진입엣지 → PROBE_TRACK, phase=PROBING 진입
  P2  probe 2번째 tick → 매tick ProbeProgress 리셋 없음 (step_index 이어받음)
  P3  off 생성 중 probe 활성 → probe cancel + OFF_GATE
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, text

from app.core.adapters.outbound.in_memory_controller_state_repository import (
    InMemoryControllerStateRepository,
)
from app.core.adapters.outbound.postgres_control_override_repository import (
    PostgresControlOverrideRepository,
)
from app.core.adapters.outbound.postgres_repo import PostgresRepository
from app.core.application.control.auto_control_usecase import AutoControlUsecase
from app.core.domain.models.composite import AirconWithNodes
from app.core.domain.models.device import Hub
from app.core.domain.models.schedule import (
    OperatingHourGroup,
    OperatingSchedule,
    StoreSchedule,
)
from app.core.domain.services.aircon_service import AirconService
from app.core.domain.services.control_mapping import ControlMappingConfig
from app.core.domain.services.hub_service import HubService
from app.core.domain.services.report_service import ReportService
from greengorae_control.domain.types import ControllerPhase

DB_URL = "postgresql+psycopg://tempio:tempio@localhost:5432/tempio"
STORE_ID = UUID("019700ff-0000-7000-8001-00000000014c")

# 2026-07-03 10:00 UTC = 19:00 KST (금요일)
_NOW = datetime(2026, 7, 3, 10, 0, 0, tzinfo=timezone.utc)

# 금요일(5) 09:00-23:00 영업 → _NOW 기준 occupied=True
_FRIDAY_SCHEDULE = StoreSchedule(
    operating=OperatingSchedule(
        hours=[OperatingHourGroup(days=[5], open="09:00", close="23:00")]
    )
)
# 비영업 스케줄(빈 → occupied=False)
_EMPTY_SCHEDULE = StoreSchedule()


# ─────────────────────────────────────────────────────────────────────────────
# Fake 인프라
# ─────────────────────────────────────────────────────────────────────────────

_HUB_ID = uuid4()
_HUB_MAC = "TICK-TEST-HUB-1"
_SENSOR_MAC = "TICK-S1"
_IR_MAC = "TICK-IR1"


def _make_fake_awn() -> AirconWithNodes:
    from datetime import datetime, timezone
    from uuid import uuid4 as _uuid4
    from app.core.domain.models.device import Node, Aircon

    now = datetime.now(timezone.utc)

    def _aircon():
        return Aircon(
            id=_uuid4(), store_id=STORE_ID, name="테스트에어컨",
            brand="TEST", protocol="IR", model="TEST", created_at=now, updated_at=now,
        )

    def _node(mac: str, ntype: str):
        return Node(
            id=_uuid4(), hub_id=_HUB_ID, mac_address=mac,
            node_type=ntype, firmware_version="1.0",
            status="ONLINE", created_at=now, updated_at=now,
        )

    return AirconWithNodes(
        aircon=_aircon(),
        sensor_node=_node(_SENSOR_MAC, "SENSOR_NODE"),
        ir_node=_node(_IR_MAC, "IR_NODE"),
    )


# 모듈 레벨 고정 — 실DB처럼 같은 에어컨 id를 반환해야 한다.
# tick마다 새 UUID면 R2 차원 가드가 "구성 변경"으로 보고 state를 재생성한다(정당한 동작).
_FIXED_AWN = _make_fake_awn()


class _FakeDeviceRepo:
    def find_aircons_with_nodes(self, store_id):
        return [_FIXED_AWN]

    def find_hubs_by_store(self, store_id):
        now = datetime.now(timezone.utc)
        return [Hub(id=_HUB_ID, name="hub", mac_address=_HUB_MAC,
                    created_at=now, updated_at=now)]


class _Rec:
    def __init__(self, node_id, temperature):
        self.node_id = node_id
        self.temperature = temperature


class _FakeSensorRepo:
    def get_latest_by_node(self):
        return {_SENSOR_MAC: _Rec(_SENSOR_MAC, 29.0)}


class _FakeCommandService:
    def __init__(self): self.sent = []
    async def send_command(self, hub_mac, commands):
        self.sent.append((hub_mac, [c.payload for c in commands]))


# ─────────────────────────────────────────────────────────────────────────────
# DB 기반 헬퍼
# ─────────────────────────────────────────────────────────────────────────────

def _make_engine():
    engine = create_engine(DB_URL)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
            exists = conn.execute(
                text(
                    "SELECT EXISTS(SELECT 1 FROM information_schema.tables "
                    "WHERE table_name = 'control_overrides')"
                )
            ).scalar()
            if not exists:
                pytest.skip("control_overrides table not found")
    except Exception:
        pytest.skip("local postgres unavailable")
    return engine


def _ensure_store(engine, schedule=None) -> None:
    import json
    schedule_json = json.dumps((schedule or _FRIDAY_SCHEDULE).model_dump())
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO stores (id, name, address, region, store_type, status, schedule)
                VALUES (:id, 'TG148 tick 통합테스트', '주소', '지역', 'CAFE', 'ACTIVE',
                        cast(:schedule as jsonb))
                ON CONFLICT (id) DO UPDATE
                  SET schedule = EXCLUDED.schedule,
                      last_occupied = NULL
                """
            ),
            {"id": str(STORE_ID), "schedule": schedule_json},
        )


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text("DELETE FROM control_overrides WHERE store_id = cast(:id as uuid)"),
            {"id": str(STORE_ID)},
        )
        conn.execute(
            text("DELETE FROM stores WHERE id = cast(:id as uuid)"),
            {"id": str(STORE_ID)},
        )


def _make_usecase(engine, cmd=None, state_repo=None, schedule=None) -> tuple[AutoControlUsecase, _FakeCommandService]:
    repo = PostgresRepository(DB_URL)
    override_repo = PostgresControlOverrideRepository(engine)

    if schedule is not None:
        # store_repo를 스케줄 오버라이드용 래퍼로 감쌈
        class _ScheduleOverrideRepo:
            def get_store_schedule(self, _store_id): return schedule
            def get_last_occupied(self, store_id): return repo.get_last_occupied(store_id)
            def save_last_occupied(self, store_id, occ): return repo.save_last_occupied(store_id, occ)
        store_repo = _ScheduleOverrideRepo()
    else:
        store_repo = repo

    cmd = cmd or _FakeCommandService()
    sr = state_repo or InMemoryControllerStateRepository()

    fake_device_repo = _FakeDeviceRepo()
    fake_sensor_repo = _FakeSensorRepo()

    uc = AutoControlUsecase(
        aircon_service=AirconService(fake_device_repo),
        hub_service=HubService(fake_device_repo),
        report_service=ReportService(repo=fake_sensor_repo, device_registration=None),
        state_repo=sr,
        command_service=cmd,
        config=ControlMappingConfig(setpoint=26.0, inner_band=1.0, outer_band=2.0, seed_gain=0.5),
        store_repo=store_repo,
        override_repo=override_repo,
    )
    return uc, cmd


def _insert_override(engine, kind: str, status: str = "active",
                     effective_from: datetime | None = None,
                     effective_until: datetime | None = None,
                     payload: dict | None = None) -> str:
    """control_overrides에 단건 직접 INSERT. id 반환."""
    import json
    ov_id = str(uuid4())
    eff_from = effective_from or _NOW - timedelta(minutes=5)
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO control_overrides (id, store_id, kind, payload, effective_from, effective_until, status)
                VALUES (cast(:id as uuid), cast(:store_id as uuid), :kind,
                        cast(:payload as jsonb), :effective_from, :effective_until, :status)
                """
            ),
            {
                "id": ov_id,
                "store_id": str(STORE_ID),
                "kind": kind,
                "payload": json.dumps(payload) if payload is not None else None,
                "effective_from": eff_from,
                "effective_until": effective_until,
                "status": status,
            },
        )
    return ov_id


# ─────────────────────────────────────────────────────────────────────────────
# R 그룹: reconcile (맞춤주기)
# ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_R1_first_boot_null_last_occupied_continues():
    """R1: last_occupied=NULL (첫 배포) → 엣지 판정 보류, decide 실행 → OK."""
    engine = _make_engine()
    _ensure_store(engine, schedule=_FRIDAY_SCHEDULE)
    try:
        uc, cmd = _make_usecase(engine, schedule=_FRIDAY_SCHEDULE)
        # last_occupied=NULL 상태에서 시작
        result = await uc.run_cycle(str(STORE_ID), ambient_temperature=31.0, now=_NOW)
        assert result.status == "OK", f"첫 배포 시 OK여야 함: {result.status}"
        assert result.commands_sent >= 0
    finally:
        _cleanup(engine)


@pytest.mark.asyncio
async def test_R2_falling_edge_emits_off():
    """R2: last_occupied=True → occupied=False (빈 스케줄) → 하강엣지 OFF 발행."""
    engine = _make_engine()
    _ensure_store(engine, schedule=_EMPTY_SCHEDULE)
    try:
        # last_occupied=True 직접 세팅
        with engine.begin() as conn:
            conn.execute(
                text("UPDATE stores SET last_occupied = TRUE WHERE id = cast(:id as uuid)"),
                {"id": str(STORE_ID)},
            )

        uc, cmd = _make_usecase(engine, schedule=_EMPTY_SCHEDULE)
        result = await uc.run_cycle(str(STORE_ID), ambient_temperature=31.0, now=_NOW)

        assert result.status == "FELL_EDGE", f"하강엣지여야 함: {result.status}"
        assert len(cmd.sent) == 1
        _, payloads = cmd.sent[0]
        assert payloads[0] == {"power": False}
    finally:
        _cleanup(engine)


@pytest.mark.asyncio
async def test_R3_false_steady_no_emit():
    """R3: last_occupied=False, occupied=False → false steady, 발행 0."""
    engine = _make_engine()
    _ensure_store(engine, schedule=_EMPTY_SCHEDULE)
    try:
        with engine.begin() as conn:
            conn.execute(
                text("UPDATE stores SET last_occupied = FALSE WHERE id = cast(:id as uuid)"),
                {"id": str(STORE_ID)},
            )

        uc, cmd = _make_usecase(engine, schedule=_EMPTY_SCHEDULE)
        result = await uc.run_cycle(str(STORE_ID), ambient_temperature=31.0, now=_NOW)

        assert result.status == "FALSE_STEADY"
        assert len(cmd.sent) == 0
    finally:
        _cleanup(engine)


@pytest.mark.asyncio
async def test_R4_no_double_off_emit():
    """R4: 하강엣지 발행 후 다음 tick → FALSE_STEADY (이중발행 없음)."""
    engine = _make_engine()
    _ensure_store(engine, schedule=_EMPTY_SCHEDULE)
    try:
        with engine.begin() as conn:
            conn.execute(
                text("UPDATE stores SET last_occupied = TRUE WHERE id = cast(:id as uuid)"),
                {"id": str(STORE_ID)},
            )

        uc, cmd1 = _make_usecase(engine, schedule=_EMPTY_SCHEDULE)
        r1 = await uc.run_cycle(str(STORE_ID), ambient_temperature=31.0, now=_NOW)
        assert r1.status == "FELL_EDGE"

        # 다음 tick — last_occupied=False로 저장됐으므로 FALSE_STEADY
        cmd2 = _FakeCommandService()
        uc2, _ = _make_usecase(engine, cmd=cmd2, schedule=_EMPTY_SCHEDULE)
        r2 = await uc2.run_cycle(str(STORE_ID), ambient_temperature=31.0, now=_NOW + timedelta(minutes=5))
        assert r2.status == "FALSE_STEADY"
        assert len(cmd2.sent) == 0
    finally:
        _cleanup(engine)


# ─────────────────────────────────────────────────────────────────────────────
# K 그룹: off override
# ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_K1_off_steady_no_emit():
    """K1: off override steady(newly_activated=[]) + last_occupied=False → OFF_STEADY, 발행 0.

    C2 이후: steady 분기에서 last_occupied=False(이전 진입엣지 성공 상태)여야 OFF_STEADY.
    last_occupied=False는 이전 tick의 IR OFF 전량 성공을 의미한다.
    """
    engine = _make_engine()
    _ensure_store(engine, schedule=_FRIDAY_SCHEDULE)
    try:
        # off override를 이미 active 상태로 직접 INSERT (effective_from = 10분 전)
        _insert_override(engine, "off", status="active",
                         effective_from=_NOW - timedelta(minutes=10))

        # C2: last_occupied=False 설정 (이전 진입엣지에서 IR OFF 전량 성공했음을 시뮬레이션)
        with engine.begin() as conn:
            conn.execute(
                text("UPDATE stores SET last_occupied = FALSE WHERE id = cast(:id as uuid)"),
                {"id": str(STORE_ID)},
            )

        uc, cmd = _make_usecase(engine)
        result = await uc.run_cycle(str(STORE_ID), ambient_temperature=31.0, now=_NOW)

        assert result.status == "OFF_STEADY"
        assert len(cmd.sent) == 0
    finally:
        _cleanup(engine)


@pytest.mark.asyncio
async def test_K2_off_entry_edge_emits_off():
    """K2: off override scheduled → now 도달 → 진입엣지 → IR OFF 발행."""
    engine = _make_engine()
    _ensure_store(engine, schedule=_FRIDAY_SCHEDULE)
    try:
        # scheduled override: effective_from=_NOW (지금 발화)
        _insert_override(engine, "off", status="scheduled",
                         effective_from=_NOW)

        uc, cmd = _make_usecase(engine)
        result = await uc.run_cycle(str(STORE_ID), ambient_temperature=31.0, now=_NOW)

        assert result.status == "OFF_GATE"
        assert len(cmd.sent) == 1
        _, payloads = cmd.sent[0]
        assert payloads[0] == {"power": False}
    finally:
        _cleanup(engine)


@pytest.mark.asyncio
async def test_K3_off_cancelled_resumes_resolve():
    """K3: off override cancel 후 다음 tick → resolve 결과(FALSE_STEADY or OK)."""
    engine = _make_engine()
    _ensure_store(engine, schedule=_EMPTY_SCHEDULE)
    try:
        ov_id = _insert_override(engine, "off", status="active",
                                  effective_from=_NOW - timedelta(minutes=10))

        # off 활성 중: OFF_STEADY (last_occupied=False인 경우) or OFF_GATE (C2: 재시도)
        uc, _ = _make_usecase(engine, schedule=_EMPTY_SCHEDULE)
        r1 = await uc.run_cycle(str(STORE_ID), ambient_temperature=31.0, now=_NOW)
        assert r1.status in ("OFF_STEADY", "OFF_GATE"), f"off 활성 중 예상 외 상태: {r1.status}"

        # off cancel
        from app.core.adapters.outbound.postgres_control_override_repository import (
            PostgresControlOverrideRepository,
        )
        PostgresControlOverrideRepository(engine).cancel(ov_id)

        # 다음 tick: off 없음 → 빈 스케줄이면 FALSE_STEADY (last_occupied 저장 안 됐으므로 NULL)
        uc2, cmd2 = _make_usecase(engine, schedule=_EMPTY_SCHEDULE)
        r2 = await uc2.run_cycle(str(STORE_ID), ambient_temperature=31.0,
                                  now=_NOW + timedelta(minutes=5))
        # off 해제 후 스케줄이 빈(occupied=False) + last_occupied=NULL → OK (엣지판정 보류)
        assert r2.status in ("OK", "FALSE_STEADY", "SKIPPED_MISSING_READING")
    finally:
        _cleanup(engine)


# ─────────────────────────────────────────────────────────────────────────────
# P 그룹: probe override
# ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_P1_probe_entry_sets_probing_phase():
    """P1: probe override 진입엣지 → PROBE_TRACK, state.phase=PROBING."""
    engine = _make_engine()
    _ensure_store(engine, schedule=_FRIDAY_SCHEDULE)
    try:
        # probe override scheduled → 지금 발화
        _insert_override(engine, "probe", status="scheduled",
                         effective_from=_NOW)

        state_repo = InMemoryControllerStateRepository()
        uc, cmd = _make_usecase(engine, state_repo=state_repo)
        result = await uc.run_cycle(str(STORE_ID), ambient_temperature=31.0, now=_NOW)

        assert result.status == "PROBE_TRACK"
        saved_state = state_repo.load(str(STORE_ID))
        assert saved_state is not None
        assert saved_state.phase == ControllerPhase.PROBING
        assert saved_state.probe_progress is not None
        assert saved_state.probe_progress.step_index == 0
    finally:
        _cleanup(engine)


@pytest.mark.asyncio
async def test_P2_probe_progress_not_reset_on_next_tick():
    """P2: probe 2번째 tick → ProbeProgress 리셋 없음(진입엣지 1회만 주입)."""
    engine = _make_engine()
    _ensure_store(engine, schedule=_FRIDAY_SCHEDULE)
    try:
        # probe override를 이미 active 상태로 INSERT
        _insert_override(engine, "probe", status="scheduled",
                         effective_from=_NOW)

        state_repo = InMemoryControllerStateRepository()
        uc, _ = _make_usecase(engine, state_repo=state_repo)

        # Tick 1: 진입엣지 → PROBE_TRACK, step_index=0, cycles_in_step=0
        r1 = await uc.run_cycle(str(STORE_ID), ambient_temperature=31.0, now=_NOW)
        assert r1.status == "PROBE_TRACK"
        s1 = state_repo.load(str(STORE_ID))
        assert s1.probe_progress.step_index == 0

        # Tick 2: steady probe(already active) → ProbeProgress 이어받아 cycles_in_step 증가
        r2 = await uc.run_cycle(str(STORE_ID), ambient_temperature=31.0,
                                 now=_NOW + timedelta(minutes=5))
        assert r2.status == "PROBE_TRACK"
        s2 = state_repo.load(str(STORE_ID))
        assert s2.probe_progress is not None, "probe_progress가 None이면 안 됨"
        # P2-7 단조증가 검증: 매 tick cycles_in_step이 정확히 1씩 증가해야 함 (리셋 회귀 방지)
        assert s1.probe_progress.cycles_in_step == 1, (
            f"tick1 후 cycles==1 이어야 함: {s1.probe_progress.cycles_in_step}"
        )
        assert s2.probe_progress.cycles_in_step == 2, (
            f"tick2 후 cycles==2 이어야 함: {s2.probe_progress.cycles_in_step}"
        )
    finally:
        _cleanup(engine)


@pytest.mark.asyncio
async def test_P3_off_during_probe_cancels_probe():
    """P3: probe 활성 중 off override 진입 → probe cancel + OFF_GATE."""
    engine = _make_engine()
    _ensure_store(engine, schedule=_FRIDAY_SCHEDULE)
    try:
        # probe를 먼저 active로
        _insert_override(engine, "probe", status="scheduled",
                         effective_from=_NOW - timedelta(minutes=5))

        state_repo = InMemoryControllerStateRepository()
        uc, _ = _make_usecase(engine, state_repo=state_repo)

        # Tick 1: probe 진입엣지 → PROBE_TRACK
        r1 = await uc.run_cycle(str(STORE_ID), ambient_temperature=31.0,
                                 now=_NOW - timedelta(minutes=5))
        assert r1.status == "PROBE_TRACK"

        # off override 진입 (scheduled → 지금 발화)
        _insert_override(engine, "off", status="scheduled", effective_from=_NOW)

        # Tick 2: off 진입엣지 → probe cancel + OFF_GATE
        cmd2 = _FakeCommandService()
        uc2, _ = _make_usecase(engine, cmd=cmd2, state_repo=state_repo)
        r2 = await uc2.run_cycle(str(STORE_ID), ambient_temperature=31.0, now=_NOW)

        assert r2.status == "OFF_GATE"
        assert len(cmd2.sent) == 1
        _, payloads = cmd2.sent[0]
        assert payloads[0] == {"power": False}

        # state가 CONTROLLING으로 전환됐는지
        saved_state = state_repo.load(str(STORE_ID))
        if saved_state is not None:
            # off가 PROBING state를 CONTROLLING으로 전환함
            assert saved_state.phase == ControllerPhase.CONTROLLING
    finally:
        _cleanup(engine)


# ─────────────────────────────────────────────────────────────────────────────
# 신규 회귀 테스트 (사이클3 보강 — C1·C2·P1-5)
# ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_C1_leaked_probing_reset():
    """C1 회귀: probe active→PROBING state 저장 → override cancel → 다음 tick CONTROLLING 복귀."""
    engine = _make_engine()
    _ensure_store(engine, schedule=_FRIDAY_SCHEDULE)
    try:
        # probe override scheduled → 진입엣지 → PROBING state 저장
        ov_id = _insert_override(engine, "probe", status="scheduled", effective_from=_NOW)

        state_repo = InMemoryControllerStateRepository()
        uc, _ = _make_usecase(engine, state_repo=state_repo)
        r1 = await uc.run_cycle(str(STORE_ID), ambient_temperature=31.0, now=_NOW)
        assert r1.status == "PROBE_TRACK"
        s1 = state_repo.load(str(STORE_ID))
        assert s1 is not None and s1.phase == ControllerPhase.PROBING

        # probe override cancel (DB에서 cancelled로 전이)
        from app.core.adapters.outbound.postgres_control_override_repository import (
            PostgresControlOverrideRepository,
        )
        PostgresControlOverrideRepository(engine).cancel(ov_id)

        # 다음 tick: probe active 없음 + state=PROBING → C1 가드 → CONTROLLING 복귀
        uc2, cmd2 = _make_usecase(engine, state_repo=state_repo)
        r2 = await uc2.run_cycle(str(STORE_ID), ambient_temperature=31.0,
                                  now=_NOW + timedelta(minutes=5))
        # 정상 트랙(C1 리셋 후) → OK 또는 FALSE_STEADY (스케줄 dependent)
        assert r2.status in ("OK", "FALSE_STEADY", "SKIPPED_MISSING_READING"), (
            f"C1 리셋 후 예상 외 상태: {r2.status}"
        )
        # state가 CONTROLLING으로 복귀했는지 확인
        s2 = state_repo.load(str(STORE_ID))
        if s2 is not None:
            assert s2.phase == ControllerPhase.CONTROLLING, (
                f"C1: CONTROLLING 복귀 실패 → {s2.phase}"
            )
    finally:
        _cleanup(engine)


@pytest.mark.asyncio
async def test_C2_off_steady_resend():
    """C2 회귀: off steady + last_occupied!=False → IR OFF 재발행(OFF_GATE)."""
    engine = _make_engine()
    _ensure_store(engine, schedule=_FRIDAY_SCHEDULE)
    try:
        # off override를 already active 상태로 INSERT (진입엣지 없이 steady)
        _insert_override(engine, "off", status="active",
                         effective_from=_NOW - timedelta(minutes=10))
        # last_occupied=NULL (진입엣지 때 발행 실패 시뮬레이션 — 미갱신 상태)
        # _ensure_store가 last_occupied=NULL로 초기화하므로 추가 설정 불필요

        uc, cmd = _make_usecase(engine)
        result = await uc.run_cycle(str(STORE_ID), ambient_temperature=31.0, now=_NOW)

        # C2: steady이지만 last_occupied!=False → 재발행 → OFF_GATE
        assert result.status == "OFF_GATE", f"C2 재발행 예상 OFF_GATE: {result.status}"
        assert len(cmd.sent) == 1
        _, payloads = cmd.sent[0]
        assert payloads[0] == {"power": False}

        # 재발행 성공 → last_occupied=False로 갱신 확인
        with engine.connect() as conn:
            lo = conn.execute(
                text("SELECT last_occupied FROM stores WHERE id = cast(:id as uuid)"),
                {"id": str(STORE_ID)},
            ).scalar()
        assert lo is False, f"재발행 성공 후 last_occupied=False 예상: {lo}"
    finally:
        _cleanup(engine)


@pytest.mark.asyncio
async def test_P15_stale_scheduled_cancelled():
    """P1-5 회귀: 30분 초과 stale scheduled → status=cancelled (놓친 예약 유예)."""
    engine = _make_engine()
    _ensure_store(engine, schedule=_FRIDAY_SCHEDULE)
    try:
        # 31분 전 scheduled → 유예 30분 초과 → cancelled 처리되어야 함
        stale_id = _insert_override(
            engine, "off", status="scheduled",
            effective_from=_NOW - timedelta(minutes=31),
        )

        uc, cmd = _make_usecase(engine)
        result = await uc.run_cycle(str(STORE_ID), ambient_temperature=31.0, now=_NOW)

        # stale override는 cancelled로 처리 → off gate에 active 없음 → 정상 트랙
        assert result.status != "OFF_GATE", (
            f"stale override가 cancel되지 않고 발화됨: {result.status}"
        )
        # DB에서 cancelled 확인
        with engine.connect() as conn:
            status = conn.execute(
                text("SELECT status FROM control_overrides WHERE id = cast(:id as uuid)"),
                {"id": stale_id},
            ).scalar()
        assert status == "cancelled", f"stale scheduled이 cancelled 아님: {status}"
    finally:
        _cleanup(engine)


@pytest.mark.asyncio
async def test_P15_multi_overdue_same_axis():
    """P1-5 회귀: 같은 축 scheduled 2건 동시 overdue → 최신 1개만 active, 나머지 cancelled."""
    engine = _make_engine()
    _ensure_store(engine, schedule=_FRIDAY_SCHEDULE)
    try:
        # 같은 축(off) scheduled 2건: 하나는 오래된 것, 하나는 최신
        older_id = _insert_override(
            engine, "off", status="scheduled",
            effective_from=_NOW - timedelta(minutes=10),  # 10분 전 (유예 내)
        )
        newer_id = _insert_override(
            engine, "off", status="scheduled",
            effective_from=_NOW - timedelta(minutes=2),   # 2분 전 (유예 내, 더 최신)
        )

        uc, cmd = _make_usecase(engine)
        await uc.run_cycle(str(STORE_ID), ambient_temperature=31.0, now=_NOW)

        # 오래된 것은 cancelled, 최신 것은 active
        with engine.connect() as conn:
            older_status = conn.execute(
                text("SELECT status FROM control_overrides WHERE id = cast(:id as uuid)"),
                {"id": older_id},
            ).scalar()
            newer_status = conn.execute(
                text("SELECT status FROM control_overrides WHERE id = cast(:id as uuid)"),
                {"id": newer_id},
            ).scalar()

        assert older_status == "cancelled", f"오래된 overdue가 cancelled 아님: {older_status}"
        assert newer_status == "active", f"최신 overdue가 active 아님: {newer_status}"
    finally:
        _cleanup(engine)
