# tempio 자동제어 알고리즘 이식 — Phase 1A 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** tempio-server가 매장별로 센서값을 읽어 `greengorae-control` 패키지의 `decide()`를 호출하고, 그 결과를 노드(에어컨)별 IR 명령으로 발행하는 자동제어 파이프라인을 end-to-end로 동작시킨다 (상태는 메모리 보관, DB 영속화는 Phase 1B).

**Architecture:** 헥사고날(Ports & Adapters). 신규 `application/control/` usecase가 기존 `manual_control_usecase`와 동일한 뼈대로, "사람이 누른 명령" 대신 "`decide()`가 계산한 명령"을 사용한다. 알고리즘 로직은 외부 패키지 `greengorae-control`의 순수 함수 `decide()`를 import해서 쓴다(sim과 single source of truth 공유). `ControllerState`(W·drift·학습)는 사이클 간 캐리되어야 하므로 port(`ControllerStateRepository`)로 추상화하고, Phase 1A에서는 메모리 dict 어댑터를 끼운다 — Phase 1B에서 동일 port의 Postgres 어댑터로 usecase 무수정 교체.

**Tech Stack:** Python 3.12, FastAPI, uv, pydantic, numpy, `greengorae-control` 패키지, pytest / pytest-asyncio.

## Global Constraints

- Python `>=3.12,<3.13` (pyproject 기존 제약 유지).
- 패키지 매니저: uv. 의존성 추가는 `pyproject.toml` + `uv lock`.
- 헥사고날 경계 준수: domain은 순수(I/O·시계·랜덤 없음), 영속화·MQTT는 adapter, 루프·조립은 usecase. (tempio `CLAUDE.md` 아키텍처)
- 기능 구현 사이클(tempio `CLAUDE.md`): 기능 분석 → 엣지/기본 테스트 → RED 확인 → 구현 → GREEN 확인.
- 커밋 메시지: Conventional Commits, 한국어 설명. 예: `feat(control): ...`. 스코프 `control`.
- 브랜치: `feat/control-port-phase1a` (tempio-server에서 분기). ASCII 브랜치명.
- `greengorae-control` 패키지 자체는 **수정하지 않는다** — import해서만 쓴다. 패키지에 결함이 보이면 별도 보고.
- **Phase 1A 의도적 단순화 (실제 정확도 아님, 기능 스모크용)**: ① cold-start probing 생략 → `phase=CONTROLLING`으로 시작하고 `prediction_gain`을 대각 seed로 초기화(온라인 학습이 이후 보정) ② `occupied=True` 고정(영업시간 연동은 Phase 2) ③ 외기 없으면 fallback 상수 ④ zone=aircon 1:1 가정(실험 초기값, 확정 아님). 이 단순화들은 각 코드에 주석으로 명시한다.

---

## File Structure

| 파일 | 책임 | 신규/수정 |
|---|---|---|
| `pyproject.toml` | `greengorae-control` 로컬 path 의존성 추가 | 수정 |
| `app/core/ports/controller_state_repository.py` | ControllerState 로드/저장 **계약(port)** | 신규 |
| `app/core/adapters/outbound/in_memory_controller_state_repository.py` | 메모리 dict 구현(어댑터) | 신규 |
| `app/core/domain/services/control_mapping.py` | 순수 매핑: 센서레코드+에어컨노드 → `ControlInput`, cold-start `ControllerState` 빌더 | 신규 |
| `app/core/application/control/auto_control_usecase.py` | 자동제어 한 사이클 오케스트레이션 | 신규 |
| `app/core/application/control/__init__.py` | export | 신규 |
| `app/common/container.py` | 신규 service·repo·usecase 조립 | 수정 |
| `app/main.py` | 5분 주기 트리거(asyncio task) lifespan 등록 | 수정 |
| `tests/unit/control/test_control_mapping.py` | 매핑 단위 테스트 | 신규 |
| `tests/unit/control/test_in_memory_controller_state_repository.py` | 메모리 어댑터 테스트 | 신규 |
| `tests/unit/control/test_auto_control_usecase.py` | usecase 테스트(전부 fake 주입) | 신규 |

---

## Task 1: greengorae-control 의존성 추가 + import 스모크

**Files:**
- Modify: `pyproject.toml`
- Test: `tests/unit/control/test_package_import.py` (create)

**Interfaces:**
- Produces: tempio 프로세스에서 `from greengorae_control import decide, ControlInput, ControllerState, ControllerConfig, ControllerPhase, ControlDecision` 가능.

> **배경/주의:** `greengorae-control` 패키지는 현재 `greengorae-sim` 레포의 `feat/algorithm` 브랜치 안(`greengorae-sim/greengorae-control/`)에 있고 **아직 독립 레포로 분리·푸시되지 않았다.** Phase 1A는 로컬 개발 스모크가 목표이므로 **로컬 path 의존성**으로 연결한다. Docker/CI에서 도는 것은 Phase 1B 이전에 "패키지를 T-Gates/greengorae-control 독립 레포로 추출" 작업이 선행돼야 한다(아래 Follow-up). 로컬 경로는 개발 머신마다 다를 수 있으므로 환경에 맞춰 조정한다(아래는 본 워크스페이스 기준 `/home/xianxian02/greengorae-sim/greengorae-control`).

- [ ] **Step 1: 실패하는 import 테스트 작성**

`tests/unit/control/__init__.py` (빈 파일)와 아래를 만든다:

```python
# tests/unit/control/test_package_import.py
def test_greengorae_control_public_api_importable():
    from greengorae_control import (
        ControlDecision,
        ControlInput,
        ControllerConfig,
        ControllerPhase,
        ControllerState,
        decide,
    )

    assert callable(decide)
    # 공개 타입들이 실제로 존재하는지 (이름 오타 가드)
    assert ControlInput.__name__ == "ControlInput"
    assert ControllerState.__name__ == "ControllerState"
    assert ControllerConfig.__name__ == "ControllerConfig"
    assert ControllerPhase.__name__ == "ControllerPhase"
    assert ControlDecision.__name__ == "ControlDecision"
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/unit/control/test_package_import.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'greengorae_control'`

- [ ] **Step 3: pyproject에 로컬 path 의존성 추가**

`pyproject.toml`의 `[project].dependencies` 리스트에 `"greengorae-control",`를 추가하고, 파일 끝(또는 `[tool.uv]` 근처)에 source 매핑을 추가한다:

```toml
[tool.uv.sources]
greengorae-control = { path = "/home/xianxian02/greengorae-sim/greengorae-control", editable = true }
```

그리고 잠금/설치:

```bash
uv lock
uv sync
```

> numpy는 `greengorae-control`의 전이 의존성으로 함께 설치된다(별도 명시 불필요).

- [ ] **Step 4: 통과 확인**

Run: `uv run pytest tests/unit/control/test_package_import.py -v`
Expected: PASS

- [ ] **Step 5: 커밋**

```bash
git add pyproject.toml uv.lock tests/unit/control/__init__.py tests/unit/control/test_package_import.py
git commit -m "feat(control): greengorae-control 로컬 의존성 추가 + import 스모크"
```

> **Follow-up (Phase 1B 선행, 이 계획 범위 밖):** `greengorae-control`을 `T-Gates/greengorae-control` 독립 git 레포로 추출 → sim·tempio 모두 git 의존성으로 전환. 그래야 Docker/CI에서 동작.

---

## Task 2: ControlInput 빌더 (순수 매핑)

**Files:**
- Create: `app/core/domain/services/control_mapping.py`
- Test: `tests/unit/control/test_control_mapping.py`

**Interfaces:**
- Consumes: `greengorae_control.ControlInput`; tempio `AirconWithNodes`(`app/core/domain/models/composite.py`), `SensorReportRecord`(`app/core/domain/models/record.py`).
- Produces:
  ```python
  def build_control_input(
      aircons_with_nodes: list[AirconWithNodes],   # 매장 에어컨(=zone, 1:1) 순서 고정
      readings_by_mac: dict[str, float],           # 센서노드 mac → 최신 온도(℃)
      ambient_temperature: float,
      config: "ControlMappingConfig",
  ) -> ControlInput
  ```
  - 정렬 계약: `aircons_with_nodes` 리스트 순서가 곧 zone/aircon 순서(`i`번째 = `aircon_order[i]`). 호출자는 항상 같은 정렬(예: aircon.id 문자열 오름차순)로 넘긴다.
  - 각 에어컨의 `sensor_node.mac_address`로 `readings_by_mac`에서 온도를 찾는다.
  - 센서 노드가 없거나 해당 mac의 온도가 없으면 `MissingReadingError`를 raise(상위 usecase가 매장 1사이클 skip 판단).
  - Also produces dataclass `ControlMappingConfig`(아래 Step 3).

> **주의(검증 필요):** `readings_by_mac`의 키가 펌웨어가 보내는 노드 식별자다. tempio `get_latest_by_node()`는 `dict[node_id, SensorReportRecord]`를 주는데, 이 `node_id`가 노드 mac인지 UUID인지는 통합 단계(Task 7)에서 실측 확인한다. 본 빌더는 "mac → 온도" dict를 받도록 계약을 고정하고, 변환 책임은 usecase에 둔다(테스트는 fake dict로 격리).

- [ ] **Step 1: 실패하는 테스트 작성**

```python
# tests/unit/control/test_control_mapping.py
import numpy as np
import pytest

from app.core.domain.models.composite import AirconWithNodes
from app.core.domain.models.device import Aircon, Node
from app.core.domain.services.control_mapping import (
    ControlMappingConfig,
    MissingReadingError,
    build_control_input,
)


def _aircon(name: str) -> Aircon:
    from datetime import datetime, timezone
    from uuid import uuid4

    now = datetime.now(timezone.utc)
    return Aircon(
        id=uuid4(), store_id=uuid4(), name=name, brand="samsung",
        protocol="samsung_ac", status="ACTIVE", created_at=now, updated_at=now,
    )


def _sensor_node(mac: str) -> Node:
    from datetime import datetime, timezone
    from uuid import uuid4

    now = datetime.now(timezone.utc)
    return Node(
        id=uuid4(), hub_id=uuid4(), mac_address=mac, node_type="SENSOR_NODE",
        firmware_version="1.0", status="ONLINE", created_at=now, updated_at=now,
    )


def _awn(name: str, mac: str) -> AirconWithNodes:
    return AirconWithNodes(aircon=_aircon(name), sensor_node=_sensor_node(mac), ir_node=None)


def test_build_control_input_orders_zones_by_aircon_list_order():
    awns = [_awn("A", "AA:AA"), _awn("B", "BB:BB")]
    readings = {"AA:AA": 27.0, "BB:BB": 25.5}
    cfg = ControlMappingConfig(setpoint=26.0, inner_band=1.0, outer_band=2.0, seed_gain=0.5)

    ci = build_control_input(awns, readings, ambient_temperature=31.0, config=cfg)

    assert np.allclose(ci.zone_temperatures, [27.0, 25.5])
    assert ci.ambient_temperature == 31.0
    assert ci.setpoint == 26.0
    assert ci.inner_band == 1.0
    assert ci.outer_band == 2.0
    assert ci.occupied is True  # Phase 1A 고정


def test_build_control_input_raises_when_reading_missing():
    awns = [_awn("A", "AA:AA"), _awn("B", "BB:BB")]
    readings = {"AA:AA": 27.0}  # B 누락
    cfg = ControlMappingConfig(setpoint=26.0, inner_band=1.0, outer_band=2.0, seed_gain=0.5)

    with pytest.raises(MissingReadingError):
        build_control_input(awns, readings, ambient_temperature=31.0, config=cfg)


def test_build_control_input_raises_when_sensor_node_absent():
    awn = AirconWithNodes(aircon=_aircon("A"), sensor_node=None, ir_node=None)
    cfg = ControlMappingConfig(setpoint=26.0, inner_band=1.0, outer_band=2.0, seed_gain=0.5)

    with pytest.raises(MissingReadingError):
        build_control_input([awn], {"AA:AA": 27.0}, ambient_temperature=31.0, config=cfg)
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/unit/control/test_control_mapping.py -v`
Expected: FAIL — `ModuleNotFoundError`/`ImportError` (control_mapping 없음)

- [ ] **Step 3: 최소 구현**

```python
# app/core/domain/services/control_mapping.py
"""순수 매핑: tempio 도메인 모델 ↔ greengorae_control 입력/상태.

domain 계층(순수) — I/O·시계·랜덤 없음. greengorae_control 타입을 구성만 한다.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from greengorae_control import ControlInput, ControllerConfig, ControllerPhase, ControllerState
from greengorae_control.domain.types import DisturbanceCoeffs, UpdateCounters

from app.core.domain.models.composite import AirconWithNodes


class MissingReadingError(Exception):
    """매장 사이클을 진행하기엔 센서 입력이 부족함 (상위 usecase가 skip)."""


@dataclass(frozen=True)
class ControlMappingConfig:
    """Phase 1A 제어 파라미터(매장 단위). Phase 2에서 control_policies로 대체."""

    setpoint: float
    inner_band: float
    outer_band: float
    seed_gain: float            # cold-start 대각 prediction_gain 초기값(℃/u)
    online_enabled: bool = True
    setback: bool = True
    max_depression: float = 3.0
    round_command: bool = True


def build_control_input(
    aircons_with_nodes: list[AirconWithNodes],
    readings_by_mac: dict[str, float],
    ambient_temperature: float,
    config: ControlMappingConfig,
) -> ControlInput:
    """에어컨 리스트 순서 = zone/aircon 순서. 각 에어컨 sensor_node mac으로 온도 매핑.

    Phase 1A: occupied=True 고정(영업시간 연동은 Phase 2). zone=aircon 1:1 가정.
    """
    temps: list[float] = []
    for awn in aircons_with_nodes:
        node = awn.sensor_node
        if node is None:
            raise MissingReadingError(f"aircon {awn.aircon.id} 에 sensor_node 없음")
        temp = readings_by_mac.get(node.mac_address)
        if temp is None:
            raise MissingReadingError(f"sensor_node {node.mac_address} 최신 온도 없음")
        temps.append(float(temp))

    return ControlInput(
        zone_temperatures=np.asarray(temps, float),
        ambient_temperature=float(ambient_temperature),
        setpoint=config.setpoint,
        inner_band=config.inner_band,
        outer_band=config.outer_band,
        occupied=True,
    )
```

- [ ] **Step 4: 통과 확인**

Run: `uv run pytest tests/unit/control/test_control_mapping.py -v`
Expected: PASS (3 tests)

- [ ] **Step 5: 커밋**

```bash
git add app/core/domain/services/control_mapping.py tests/unit/control/test_control_mapping.py
git commit -m "feat(control): 센서레코드→ControlInput 순수 매핑 빌더"
```

---

## Task 3: cold-start ControllerState 빌더 (순수)

**Files:**
- Modify: `app/core/domain/services/control_mapping.py`
- Test: `tests/unit/control/test_control_mapping.py` (추가)

**Interfaces:**
- Produces:
  ```python
  def build_initial_state(
      aircons_with_nodes: list[AirconWithNodes],   # 순서 = aircon_order
      config: ControlMappingConfig,
  ) -> ControllerState
  ```
  - zone=aircon 1:1 → `N == M == len(aircons_with_nodes)`.
  - `prediction_gain` = `seed_gain * I` (대각, N×M). 온라인 학습이 이후 보정.
  - `phase=CONTROLLING`(probing 생략, Phase 1A 단순화).
  - `previous_temperatures=None`(첫 사이클 drift=0).

- [ ] **Step 1: 실패하는 테스트 추가** (`tests/unit/control/test_control_mapping.py` 하단에)

```python
def test_build_initial_state_seeds_diagonal_gain_and_orders():
    from greengorae_control import ControllerPhase
    from app.core.domain.services.control_mapping import build_initial_state

    awns = [_awn("A", "AA:AA"), _awn("B", "BB:BB")]
    cfg = ControlMappingConfig(setpoint=26.0, inner_band=1.0, outer_band=2.0, seed_gain=0.5)

    state = build_initial_state(awns, cfg)

    assert state.phase == ControllerPhase.CONTROLLING
    assert state.aircon_order == [str(awns[0].aircon.id), str(awns[1].aircon.id)]
    assert state.zone_order == [str(awns[0].aircon.id), str(awns[1].aircon.id)]
    assert state.prediction_gain.shape == (2, 2)
    np.testing.assert_allclose(state.prediction_gain, 0.5 * np.eye(2))
    assert state.previous_temperatures is None
    assert state.last_command.shape == (2,)
    assert state.actuator_latch == [False, False]
    assert state.schema_version == 1


def test_build_initial_state_is_accepted_by_decide():
    """빌더 산출 state가 실제 decide()에 그대로 들어가 동작하는지(계약 정합)."""
    from greengorae_control import decide
    from app.core.domain.services.control_mapping import build_control_input, build_initial_state

    awns = [_awn("A", "AA:AA"), _awn("B", "BB:BB")]
    cfg = ControlMappingConfig(setpoint=26.0, inner_band=1.0, outer_band=2.0, seed_gain=0.5)
    state = build_initial_state(awns, cfg)
    config = _mapping_to_controller_config(cfg)  # Task 3 Step 3에서 추가하는 헬퍼
    ci = build_control_input(awns, {"AA:AA": 29.0, "BB:BB": 29.0}, 31.0, cfg)

    decision = decide(ci, state, config)

    assert decision.commands_on.shape == (2,)
    assert decision.commands_temperature.shape == (2,)
    assert decision.next_state.aircon_order == state.aircon_order
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/unit/control/test_control_mapping.py -v`
Expected: FAIL — `build_initial_state` / `_mapping_to_controller_config` 없음

- [ ] **Step 3: 구현 추가** (`control_mapping.py`에 함수 2개 추가)

```python
def controller_config(config: ControlMappingConfig) -> ControllerConfig:
    """ControlMappingConfig → greengorae_control.ControllerConfig."""
    return ControllerConfig(
        setback=config.setback,
        online_enabled=config.online_enabled,
        map_center="target",
        max_depression=config.max_depression,
        round_command=config.round_command,
    )


# 테스트 호환 별칭 (test가 _mapping_to_controller_config로 호출)
_mapping_to_controller_config = controller_config


def build_initial_state(
    aircons_with_nodes: list[AirconWithNodes],
    config: ControlMappingConfig,
) -> ControllerState:
    """cold-start ControllerState. Phase 1A: probing 생략, 대각 seed gain.

    zone=aircon 1:1 → N==M. prediction_gain = seed_gain * I.
    """
    order = [str(awn.aircon.id) for awn in aircons_with_nodes]
    m = len(order)
    return ControllerState(
        phase=ControllerPhase.CONTROLLING,
        aircon_order=list(order),
        zone_order=list(order),                       # 1:1 가정
        prediction_gain=config.seed_gain * np.eye(m),
        drift=np.zeros(m),
        previous_temperatures=None,                   # 첫 사이클 drift=0
        last_command=np.zeros(m),
        actuator_latch=[False] * m,
        command_hysteresis=np.round(np.full(m, config.setpoint)),
        disturbance_coeffs=DisturbanceCoeffs(
            ambient=np.full(m, 0.001),
            solar=np.zeros(m),
            internal=np.zeros(m),
        ),
        excitation_buffer=[],
        online_previous=None,
        update_counters=UpdateCounters(0, 0),
        schema_version=1,
    )
```

> `command_hysteresis` 초기값은 `round_command=True`+`command_hysteresis_threshold` 기본이면 parity에 영향 없음(패키지 README 주석 참조). seed로 `round(setpoint)` 사용.

- [ ] **Step 4: 통과 확인**

Run: `uv run pytest tests/unit/control/test_control_mapping.py -v`
Expected: PASS (5 tests)

- [ ] **Step 5: 커밋**

```bash
git add app/core/domain/services/control_mapping.py tests/unit/control/test_control_mapping.py
git commit -m "feat(control): cold-start ControllerState 빌더(대각 seed gain)"
```

---

## Task 4: ControllerState repository — port + 메모리 어댑터

**Files:**
- Create: `app/core/ports/controller_state_repository.py`
- Create: `app/core/adapters/outbound/in_memory_controller_state_repository.py`
- Test: `tests/unit/control/test_in_memory_controller_state_repository.py`

**Interfaces:**
- Produces (port):
  ```python
  class ControllerStateRepository(ABC):
      def load(self, store_id: str) -> Optional[ControllerState]: ...
      def save(self, store_id: str, state: ControllerState) -> None: ...
  ```
- Produces (adapter): `InMemoryControllerStateRepository()` — dict 기반, 같은 인스턴스 내 save→load 왕복.

> Phase 1A는 메모리. Phase 1B에서 동일 port를 구현하는 `PostgresControllerStateRepository`(controller_states 테이블, JSONB는 패키지 `serialization.state_to_dict`/`state_from_dict` 사용)로 교체 — usecase 무수정.

- [ ] **Step 1: 실패하는 테스트 작성**

```python
# tests/unit/control/test_in_memory_controller_state_repository.py
from app.core.adapters.outbound.in_memory_controller_state_repository import (
    InMemoryControllerStateRepository,
)
from app.core.domain.services.control_mapping import ControlMappingConfig, build_initial_state
from tests.unit.control.test_control_mapping import _awn


def _state():
    awns = [_awn("A", "AA:AA")]
    cfg = ControlMappingConfig(setpoint=26.0, inner_band=1.0, outer_band=2.0, seed_gain=0.5)
    return build_initial_state(awns, cfg)


def test_load_returns_none_when_absent():
    repo = InMemoryControllerStateRepository()
    assert repo.load("store-x") is None


def test_save_then_load_roundtrip():
    repo = InMemoryControllerStateRepository()
    state = _state()
    repo.save("store-x", state)
    loaded = repo.load("store-x")
    assert loaded is state  # 메모리 어댑터는 동일 객체 보관


def test_stores_are_isolated_by_id():
    repo = InMemoryControllerStateRepository()
    repo.save("store-x", _state())
    assert repo.load("store-y") is None
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/unit/control/test_in_memory_controller_state_repository.py -v`
Expected: FAIL — 모듈 없음

- [ ] **Step 3: 구현**

```python
# app/core/ports/controller_state_repository.py
from abc import ABC, abstractmethod
from typing import Optional

from greengorae_control import ControllerState


class ControllerStateRepository(ABC):
    """매장별 ControllerState 로드/저장 계약. (구현: 메모리 / Postgres)"""

    @abstractmethod
    def load(self, store_id: str) -> Optional[ControllerState]: ...

    @abstractmethod
    def save(self, store_id: str, state: ControllerState) -> None: ...
```

```python
# app/core/adapters/outbound/in_memory_controller_state_repository.py
from typing import Optional

from greengorae_control import ControllerState

from app.core.ports.controller_state_repository import ControllerStateRepository


class InMemoryControllerStateRepository(ControllerStateRepository):
    """Phase 1A: 프로세스 메모리 보관. 재시작 시 소실(의도). Phase 1B에서 Postgres로 교체."""

    def __init__(self) -> None:
        self._states: dict[str, ControllerState] = {}

    def load(self, store_id: str) -> Optional[ControllerState]:
        return self._states.get(store_id)

    def save(self, store_id: str, state: ControllerState) -> None:
        self._states[store_id] = state
```

- [ ] **Step 4: 통과 확인**

Run: `uv run pytest tests/unit/control/test_in_memory_controller_state_repository.py -v`
Expected: PASS (3 tests)

- [ ] **Step 5: 커밋**

```bash
git add app/core/ports/controller_state_repository.py app/core/adapters/outbound/in_memory_controller_state_repository.py tests/unit/control/test_in_memory_controller_state_repository.py
git commit -m "feat(control): ControllerStateRepository port + 메모리 어댑터"
```

---

## Task 5: AutoControlUsecase — 한 사이클 오케스트레이션

**Files:**
- Create: `app/core/application/control/__init__.py`
- Create: `app/core/application/control/auto_control_usecase.py`
- Test: `tests/unit/control/test_auto_control_usecase.py`

**Interfaces:**
- Consumes:
  - `device_repo.find_aircons_with_nodes(store_id: UUID) -> list[AirconWithNodes]`
  - `sensor_repo.get_latest_by_node() -> dict[str, SensorReportRecord]` (전역; usecase가 매장 노드로 필터)
  - `state_repo: ControllerStateRepository` (Task 4)
  - `command_service.send_command(hub_id: str, commands: list[Command]) -> Awaitable` (`Command(target=ir_node_mac, type="IR_SEND", payload=dict)`)
  - `control_mapping.build_control_input / build_initial_state / controller_config` (Task 2·3)
  - `greengorae_control.decide`
- Produces:
  ```python
  class AutoControlUsecase:
      def __init__(self, device_repo, sensor_repo, state_repo, command_service, config: ControlMappingConfig): ...
      async def run_cycle(self, store_id: str, ambient_temperature: float) -> AutoControlCycleResult
  ```
  - `AutoControlCycleResult(status: str, aircon_count: int, commands_sent: int)`; status ∈ `{"OK","SKIPPED_NO_AIRCONS","SKIPPED_MISSING_READING"}`.
  - 흐름: 에어컨노드 조회 → (없으면 skip) → 센서 dict → mac별 온도 → `build_control_input`(MissingReading이면 skip) → state load(없으면 `build_initial_state`) → `decide` → 에어컨별 IR 명령 발행 → `state_repo.save(next_state)`.
  - IR payload 매핑: `commands_on[i]` False → `{"power":"OFF"}`; True → `{"power":"ON","mode":"COOL","temp":int(round(commands_temperature[i]))}`. ir_node 없으면 그 에어컨은 발행 skip(경고 로그)이되 사이클은 진행.
  - mac 키 변환은 usecase가 담당: `readings_by_mac = {rec.node_id: rec.temperature ...}` → 단, node_id 키 의미는 Task 7에서 실측 확인(현재는 sensor_node.mac_address 기준 매핑을 가정하고, sensor_repo가 mac-keyed라고 본다). 테스트는 fake로 격리.

- [ ] **Step 1: 실패하는 테스트 작성**

```python
# tests/unit/control/test_auto_control_usecase.py
import pytest

from app.core.application.control.auto_control_usecase import (
    AutoControlCycleResult,
    AutoControlUsecase,
)
from app.core.adapters.outbound.in_memory_controller_state_repository import (
    InMemoryControllerStateRepository,
)
from app.core.domain.models.composite import AirconWithNodes
from app.core.domain.services.control_mapping import ControlMappingConfig
from tests.unit.control.test_control_mapping import _aircon, _sensor_node

pytestmark = pytest.mark.asyncio


def _ir_node(mac: str):
    from datetime import datetime, timezone
    from uuid import uuid4
    from app.core.domain.models.device import Node

    now = datetime.now(timezone.utc)
    return Node(id=uuid4(), hub_id=uuid4(), mac_address=mac, node_type="IR_NODE",
                firmware_version="1.0", status="ONLINE", created_at=now, updated_at=now)


class _FakeDeviceRepo:
    def __init__(self, awns): self._awns = awns
    def find_aircons_with_nodes(self, store_id): return self._awns


class _Rec:
    def __init__(self, node_id, temperature):
        self.node_id = node_id
        self.temperature = temperature


class _FakeSensorRepo:
    def __init__(self, by_id): self._by_id = by_id
    def get_latest_by_node(self): return self._by_id


class _FakeCommandService:
    def __init__(self): self.sent = []   # list[(hub_id, commands)]
    async def send_command(self, hub_id, commands): self.sent.append((hub_id, commands))


def _cfg():
    return ControlMappingConfig(setpoint=26.0, inner_band=1.0, outer_band=2.0, seed_gain=0.5)


def _awn(name, sensor_mac, ir_mac):
    return AirconWithNodes(aircon=_aircon(name), sensor_node=_sensor_node(sensor_mac),
                           ir_node=_ir_node(ir_mac))


async def test_run_cycle_skips_when_no_aircons():
    uc = AutoControlUsecase(_FakeDeviceRepo([]), _FakeSensorRepo({}),
                            InMemoryControllerStateRepository(), _FakeCommandService(), _cfg())
    result = await uc.run_cycle("store-x", ambient_temperature=31.0)
    assert result.status == "SKIPPED_NO_AIRCONS"


async def test_run_cycle_skips_when_reading_missing():
    awns = [_awn("A", "S1", "I1")]
    sensor = _FakeSensorRepo({})   # S1 온도 없음
    uc = AutoControlUsecase(_FakeDeviceRepo(awns), sensor,
                            InMemoryControllerStateRepository(), _FakeCommandService(), _cfg())
    result = await uc.run_cycle("store-x", ambient_temperature=31.0)
    assert result.status == "SKIPPED_MISSING_READING"


async def test_run_cycle_emits_one_command_per_aircon_and_persists_state():
    awns = [_awn("A", "S1", "I1"), _awn("B", "S2", "I2")]
    sensor = _FakeSensorRepo({"S1": _Rec("S1", 29.0), "S2": _Rec("S2", 29.0)})
    state_repo = InMemoryControllerStateRepository()
    cmd = _FakeCommandService()
    uc = AutoControlUsecase(_FakeDeviceRepo(awns), sensor, state_repo, cmd, _cfg())

    result = await uc.run_cycle("store-x", ambient_temperature=31.0)

    assert result.status == "OK"
    assert result.aircon_count == 2
    assert result.commands_sent == 2
    # 각 에어컨의 hub로 IR_SEND 1건씩
    assert len(cmd.sent) == 2
    for _hub, commands in cmd.sent:
        assert len(commands) == 1
        assert commands[0].type == "IR_SEND"
        assert "power" in commands[0].payload
    # 상태가 다음 사이클용으로 저장됐는지
    assert state_repo.load("store-x") is not None


async def test_run_cycle_reuses_persisted_state_across_cycles():
    awns = [_awn("A", "S1", "I1")]
    sensor = _FakeSensorRepo({"S1": _Rec("S1", 29.0)})
    state_repo = InMemoryControllerStateRepository()
    uc = AutoControlUsecase(_FakeDeviceRepo(awns), sensor, state_repo,
                            _FakeCommandService(), _cfg())

    await uc.run_cycle("store-x", ambient_temperature=31.0)
    first = state_repo.load("store-x")
    await uc.run_cycle("store-x", ambient_temperature=31.0)
    second = state_repo.load("store-x")

    # 두 번째 사이클이 첫 사이클 상태를 이어받아 갱신(update_counters 증가 등)
    assert second is not first
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/unit/control/test_auto_control_usecase.py -v`
Expected: FAIL — usecase 모듈 없음

- [ ] **Step 3: 구현**

```python
# app/core/application/control/__init__.py
from app.core.application.control.auto_control_usecase import (
    AutoControlCycleResult,
    AutoControlUsecase,
)

__all__ = ["AutoControlUsecase", "AutoControlCycleResult"]
```

```python
# app/core/application/control/auto_control_usecase.py
"""자동제어 한 사이클: 센서 → decide() → 노드별 IR 발행 (Phase 1A).

manual_control_usecase와 같은 뼈대 — 사람이 누른 명령 대신 decide()가 계산한 명령.
"""
import logging
from dataclasses import dataclass

from app.core.ports.models import Command
from app.core.domain.services.control_mapping import (
    ControlMappingConfig,
    MissingReadingError,
    build_control_input,
    build_initial_state,
    controller_config,
)

from greengorae_control import decide

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AutoControlCycleResult:
    status: str            # OK / SKIPPED_NO_AIRCONS / SKIPPED_MISSING_READING
    aircon_count: int = 0
    commands_sent: int = 0


class AutoControlUsecase:
    def __init__(self, device_repo, sensor_repo, state_repo, command_service,
                 config: ControlMappingConfig):
        self.device_repo = device_repo
        self.sensor_repo = sensor_repo
        self.state_repo = state_repo
        self.command_service = command_service
        self.config = config

    async def run_cycle(self, store_id: str, ambient_temperature: float) -> AutoControlCycleResult:
        awns = self.device_repo.find_aircons_with_nodes(store_id)
        if not awns:
            return AutoControlCycleResult(status="SKIPPED_NO_AIRCONS")

        # 정렬 계약: aircon.id 문자열 오름차순으로 zone/aircon 순서 고정
        awns = sorted(awns, key=lambda a: str(a.aircon.id))

        readings_by_mac = {
            rec.node_id: rec.temperature
            for rec in self.sensor_repo.get_latest_by_node().values()
            if rec.temperature is not None
        }

        try:
            control_input = build_control_input(
                awns, readings_by_mac, ambient_temperature, self.config)
        except MissingReadingError as exc:
            logger.info("auto control skip store=%s: %s", store_id, exc)
            return AutoControlCycleResult(status="SKIPPED_MISSING_READING",
                                          aircon_count=len(awns))

        state = self.state_repo.load(store_id)
        if state is None:
            state = build_initial_state(awns, self.config)

        decision = decide(control_input, state, controller_config(self.config))

        sent = await self._emit(store_id, awns, decision)
        self.state_repo.save(store_id, decision.next_state)
        return AutoControlCycleResult(status="OK", aircon_count=len(awns), commands_sent=sent)

    async def _emit(self, store_id, awns, decision) -> int:
        sent = 0
        for i, awn in enumerate(awns):
            ir_node = awn.ir_node
            if ir_node is None:
                logger.warning("auto control: aircon %s ir_node 없음 — 발행 skip", awn.aircon.id)
                continue
            on = bool(decision.commands_on[i])
            if on:
                payload = {"power": "ON", "mode": "COOL",
                           "temp": int(round(float(decision.commands_temperature[i])))}
            else:
                payload = {"power": "OFF"}
            command = Command(target=ir_node.mac_address, type="IR_SEND", payload=payload)
            try:
                # hub_id: command_service는 MQTT topic용 hub 식별자를 받는다.
                # Phase 1A는 ir_node가 속한 hub의 mac을 써야 하나, AirconWithNodes에
                # hub mac이 직접 없으면 Task 7 통합에서 hub mac 해석을 연결한다.
                await self.command_service.send_command(str(ir_node.hub_id), [command])
                sent += 1
            except Exception:
                logger.exception("auto control 발행 실패 store=%s aircon=%s", store_id, awn.aircon.id)
        return sent
```

> **알려진 통합 갭(Task 7에서 해소):** `command_service.send_command(hub_id, ...)`의 첫 인자는 manual_control 기준 **hub의 MQTT topic 식별자(hub mac)**다. `AirconWithNodes`에는 ir_node의 `hub_id`(UUID)만 있고 hub mac이 없다. Task 5 단위테스트는 fake라 통과하지만, Task 7 실통합 전 `find_aircons_with_nodes`가 hub mac을 포함하도록(또는 hub mac 조회 추가) 연결해야 실제 발행이 된다. 이 갭은 Task 7 Step에 체크로 포함.

- [ ] **Step 4: 통과 확인**

Run: `uv run pytest tests/unit/control/test_auto_control_usecase.py -v`
Expected: PASS (4 tests)

- [ ] **Step 5: 전체 단위 테스트 회귀 확인**

Run: `uv run pytest tests/unit/control -v`
Expected: PASS (전체 control 단위 테스트)

- [ ] **Step 6: 커밋**

```bash
git add app/core/application/control/ tests/unit/control/test_auto_control_usecase.py
git commit -m "feat(control): AutoControlUsecase 한 사이클 오케스트레이션(decide→IR 발행→상태저장)"
```

---

## Task 6: 컨테이너 DI 배선

**Files:**
- Modify: `app/common/container.py`

**Interfaces:**
- Consumes: 기존 `device_repo`, `repo`(SensorRepository), `command_service`(Task 5 요구), `Settings`.
- Produces: `AppContainer.auto_control_usecase: AutoControlUsecase`, `AppContainer.controller_state_repository: ControllerStateRepository`. 매장 제어 파라미터는 Phase 1A 기본값(아래)로 주입.

> 이 Task는 단위 테스트 대상이 아니라 조립이다. 검증은 "앱이 import·기동되는가"(Step 3).

- [ ] **Step 1: import 추가** (`container.py` 상단 import 블록)

```python
from app.core.adapters.outbound.in_memory_controller_state_repository import (
    InMemoryControllerStateRepository,
)
from app.core.application.control import AutoControlUsecase
from app.core.domain.services.control_mapping import ControlMappingConfig
```

- [ ] **Step 2: AppContainer 필드 + 조립 추가**

`AppContainer` dataclass에 필드 추가:

```python
    auto_control_usecase: AutoControlUsecase
    controller_state_repository: InMemoryControllerStateRepository
```

`build_app_container()` 본문에서 `command_service` 생성 이후, `return AppContainer(...)` 직전에:

```python
    controller_state_repository = InMemoryControllerStateRepository()
    # Phase 1A 기본 제어 파라미터(전 매장 공통). Phase 2에서 control_policies로 대체.
    default_control_config = ControlMappingConfig(
        setpoint=26.0, inner_band=1.0, outer_band=2.0, seed_gain=0.5,
    )
    auto_control_usecase = AutoControlUsecase(
        device_repo=device_repo,
        sensor_repo=repo,
        state_repo=controller_state_repository,
        command_service=command_service,
        config=default_control_config,
    )
```

그리고 `return AppContainer(...)`에 두 인자 추가:

```python
        auto_control_usecase=auto_control_usecase,
        controller_state_repository=controller_state_repository,
```

- [ ] **Step 3: 앱 import·조립 스모크**

Run: `uv run python -c "from app.common.container import build_app_container; print('container import OK')"`
Expected: 출력 `container import OK`, 예외 없음.
(DB 연결이 필요해 실패하면, import만 검증: `uv run python -c "import app.common.container; import app.main; print('import OK')"`)

- [ ] **Step 4: 커밋**

```bash
git add app/common/container.py
git commit -m "feat(control): AutoControlUsecase·상태저장소 컨테이너 배선"
```

---

## Task 7: 5분 주기 트리거 (lifespan asyncio)

**Files:**
- Modify: `app/main.py`

**Interfaces:**
- Consumes: `app.state.container.auto_control_usecase`, 활성 매장 목록(`repo.list_dashboard_store_summaries()` → `store_id`), MQTT subscriber와 동일한 lifespan 패턴.
- Produces: 백그라운드 태스크가 `settings.control_interval_seconds`(신규, 기본 300)마다 활성 매장을 순회하며 `run_cycle` 실행.

> subscriber와 같은 `asyncio.create_task` 패턴. 단일 프로세스 가정(다중 worker 중복 실행 방지는 Phase 1B 영속화/락에서). 외기는 Phase 1A에서 fallback 상수(`control_ambient_fallback`, 기본 31.0) 사용 — weather 연동은 Phase 2.

- [ ] **Step 1: 설정값 추가** (`app/common/config.py`의 `Settings`에 필드 2개)

```python
    control_interval_seconds: int = 300
    control_ambient_fallback: float = 31.0
```

- [ ] **Step 2: 제어 루프 코루틴 + lifespan 등록** (`app/main.py`)

`lifespan` 안, `sub_task = asyncio.create_task(...)` 다음에 제어 루프 태스크를 추가하고, 종료부에서 취소한다. 루프 코루틴을 파일에 추가:

```python
async def _control_loop(app: FastAPI, settings: Settings) -> None:
    container = app.state.container
    while True:
        try:
            summaries = container.repo.list_dashboard_store_summaries()
            for summary in summaries:
                try:
                    result = await container.auto_control_usecase.run_cycle(
                        store_id=str(summary.store_id),
                        ambient_temperature=settings.control_ambient_fallback,
                    )
                    logger.info("control cycle store=%s -> %s", summary.store_id, result.status)
                except Exception:
                    logger.exception("control cycle 실패 store=%s", summary.store_id)
        except Exception:
            logger.exception("control loop 반복 실패")
        await asyncio.sleep(settings.control_interval_seconds)
```

> `summary.store_id` 속성명은 `DashboardStoreSummary` 정의에 맞춘다(다르면 해당 필드명 사용). `container.repo`가 노출돼 있지 않으면 `AppContainer`에 `repo`를 필드로 추가하거나, `auto_control_usecase` 쪽에 매장목록 조회를 위임한다.

`lifespan` 본문 수정(발췌):

```python
    sub_task = asyncio.create_task(container.subscriber.run())
    control_task = asyncio.create_task(_control_loop(app, settings))
    logger.info("MQTT connected: %s:%d", settings.mqtt_broker_host, settings.mqtt_broker_port)
    yield
    control_task.cancel()
    sub_task.cancel()
    for task in (control_task, sub_task):
        try:
            await task
        except asyncio.CancelledError:
            pass
    await container.publisher.disconnect()
```

- [ ] **Step 3: hub mac 발행 갭 해소 확인 (Task 5 알려진 갭)**

`AutoControlUsecase._emit`이 `command_service.send_command`에 넘기는 첫 인자가 실제 MQTT가 받는 hub 식별자인지 확인한다. manual_control은 `target.hub_mac`(mac 문자열)을 쓴다. 현재 `_emit`은 `str(ir_node.hub_id)`(UUID)를 넘기므로 **실발행은 안 된다**. 해소: `find_aircons_with_nodes`가 hub mac을 포함하도록 확장하거나, usecase가 `device_repo.find_hub(...)`로 hub mac을 조회해 `send_command(hub_mac, ...)`로 넘기도록 `_emit`을 수정한다. (단위테스트 fake는 무관하므로, 이 Step에서 실제 경로를 맞춘 뒤 회귀 재실행.)

- [ ] **Step 4: 앱 import 스모크 + 전체 테스트**

Run: `uv run python -c "import app.main; print('main import OK')"`
Expected: `main import OK`

Run: `uv run pytest -q`
Expected: 기존 테스트 + 신규 control 테스트 전부 PASS

- [ ] **Step 5: 로컬 런타임 스모크 (수동, 선택)**

`make up`(또는 compose) 로 Postgres+Mosquitto+서버 기동 후 로그에서 `control cycle store=... -> SKIPPED_NO_AIRCONS|OK`가 주기적으로 찍히는지 확인. (실 에어컨/센서 데이터 없으면 SKIPPED가 정상.)

- [ ] **Step 6: 커밋**

```bash
git add app/main.py app/common/config.py app/core/application/control/auto_control_usecase.py
git commit -m "feat(control): 5분 주기 자동제어 트리거(lifespan) + hub mac 발행 경로 연결"
```

---

## Self-Review

**Spec coverage (사용자 지시 대비):**
- "센서값 받으면 → 각 노드에 컨트롤 정보 전달" → Task 2(입력)·5(decide+발행)·7(주기). ✅
- "decide() import로" → Task 1. ✅
- "DB 저장은 아직 안 정함, port만" → Task 4 port + 메모리 어댑터, Postgres는 Phase 1B로 명시. ✅
- "어제 만든 패키지 활용" → Task 1 import, Task 3가 패키지 타입으로 cold-start 구성. ✅

**의도적 비포함(범위 밖, 문서에 명시):**
- controller_states DB 테이블/마이그레이션 → Phase 1B.
- telemetry 로깅·control_decisions 영속화·대시보드 하위페이지 → Phase 2.
- probing(cold-start 식별) → 별도 sub-project(seed gain으로 대체).
- 영업시간·weather 실연동 → Phase 2(occupied=True, ambient fallback).
- `greengorae-control` 독립 레포 추출 → Task 1 Follow-up(Docker/CI 전 선행).

**Placeholder scan:** 모든 코드 스텝에 실제 코드 포함. "적절히 처리" 류 없음. 단 Task 7 Step 3는 실통합 시 hub mac 경로를 코드로 확정해야 하는 알려진 갭으로 명시(placeholder 아님, 구체 해소 지시 포함).

**Type consistency:** `ControlMappingConfig`(seed_gain·setpoint·inner_band·outer_band) / `build_control_input` / `build_initial_state` / `controller_config` / `AutoControlUsecase.run_cycle(store_id, ambient_temperature)` / `AutoControlCycleResult(status, aircon_count, commands_sent)` / `ControllerStateRepository(load, save)` — Task 2~7 전반에서 동일 시그니처 사용 확인.

**알려진 리스크 (실행자 주의):**
1. `sensor_repo.get_latest_by_node()`의 키(`node_id`)가 sensor_node mac인지 UUID인지 — Task 7 실통합서 확인 후 `readings_by_mac` 변환 조정.
2. `command_service.send_command` 첫 인자 hub 식별자 — Task 7 Step 3에서 hub mac 경로 확정.
3. `DashboardStoreSummary.store_id` 필드명 — 실제 정의에 맞춰 조정.
