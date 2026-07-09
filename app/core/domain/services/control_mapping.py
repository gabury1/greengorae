"""순수 매핑: tempio 도메인 모델 ↔ greengorae_control 입력/상태.

domain 계층(순수) — I/O·시계·랜덤 없음. greengorae_control 타입을 구성만 한다.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np  # W·온도 등 배열/행렬 표현용

# 알고리즘 패키지의 입력/설정/상태 타입 (이 모듈은 이것들을 "조립"만 함)
from greengorae_control import ControlInput, ControllerConfig, ControllerPhase, ControllerState
from greengorae_control.domain.types import DisturbanceCoeffs, UpdateCounters

# AirconWithNodes = 에어컨 + 딸린 노드(센서노드·IR노드) 묶음 (composite 도메인 모델)
from app.core.domain.models.composite import AirconWithNodes
from app.core.domain.models.control import AirconZoneInfluence


class MissingReadingError(Exception):
    """매장 사이클을 진행하기엔 센서 입력이 부족함 (상위 usecase가 skip)."""


@dataclass(frozen=True)
class ControlMappingConfig:
    """Phase 1A 제어 파라미터(매장 단위). Phase 2에서 control_policies로 대체."""

    setpoint: float          # 기준 온도(목표 중심)
    inner_band: float        # 내측 밴드 상한 (이 위로 넘으면 약하게 식힘 시작)
    outer_band: float        # 외측 안전벽 (이 위는 강하게 — 절대 안 넘기게)
    seed_gain: float         # cold-start 대각 prediction_gain 초기값(℃/u) — 진짜 W 전 임시 씨앗
    online_enabled: bool = True   # 온라인 W 미세보정(NLMS) 켤지
    setback: bool = True          # 빈 zone 밴드 완화(setback)로 절전할지
    max_depression: float = 3.0   # 한 번에 목표보다 최대 몇 ℃까지 끌어내릴지(과냉 방지 캡)
    round_command: bool = True    # 명령온도 1℃ 정수 반올림 여부(IR 격자)
    command_gain: float = 1.5     # droop k (u→cmd ℃ 하강 매핑). PROBING 단위환산에도 사용
    #   (probe cmd_vec=depression[℃] → Δu=depression/command_gain). ★pilot 실측 droop로 재조정 대상.


def controller_config(config: ControlMappingConfig) -> ControllerConfig:
    """ControlMappingConfig → greengorae_control.ControllerConfig."""
    # tempio 설정 중 "알고리즘 동작" 관련만 추려 알고리즘 설정 타입으로 옮김.
    # map_center="target" = 명령 중심을 setpoint 아님 추종목표(밴드)로 둠 (warm-edge 추종 위해, 로드맵 §5.1).
    return ControllerConfig(
        setback=config.setback,
        online_enabled=config.online_enabled,
        map_center="target",
        max_depression=config.max_depression,
        round_command=config.round_command,
        command_gain=config.command_gain,          # QP droop k
        # ★단위 정합: probe cmd_vec는 ℃ depression이라 probe_command_gain=droop이어야
        #   Δu=depression/droop(참 u). 라이브러리 기본 1.0이면 W가 droop배(~33%) 과소식별.
        probe_command_gain=config.command_gain,
    )


# 테스트 호환 별칭 (test가 _mapping_to_controller_config로 호출)
_mapping_to_controller_config = controller_config


def _materialize_prediction_gain(
    aircons_with_nodes: list[AirconWithNodes],
    config: ControlMappingConfig,
    influences: list[AirconZoneInfluence] | None,
) -> np.ndarray:
    """구조 seed prior(관계형 influences) → prediction_gain[N×M] 행렬 (행=zone/sensor, 열=aircon).

    ★계약(control_mapping 스펙 TG-158/TG-170):
      - materialize 방향 = [zone, aircon]: gain[zone_idx, aircon_idx] = w_ij.
        (qp_solver의 gain@u_aircon→zone 정합. row=zone(N), col=제어 aircon(M))
      - ★TG-170 Option A: zone(행)축을 **aircon-행 순서에 고정**한다
        (zone_order[i] = aircons_with_nodes[i].sensor_node). sensor-id로 독립 정렬하지 않는다.
        덕분에 zone_idx == 소유 aircon의 order idx → N==M에서 seed는 정확히 seed_gain*eye(무회귀).
      - influences 없으면 per-cell seed(각 zone의 소유 aircon 셀 = seed_gain) → N==M이면 seed_gain*eye 동일.
      - influences 있으면 그 셀만 override(명시적 0 포함). 대각 누락 aircon도 per-cell seed로 self-gain 유지.
      - 대각만 담긴 influences(각 aircon 자기 zone, w=seed_gain)면 결과 == seed_gain*eye.
      - 현재 데이터모델은 aircon당 sensor 1개라 N==M. 코드는 N,M-generic이라 향후 N>M도 동일 경로.
    """
    aircon_order = [str(awn.aircon.id) for awn in aircons_with_nodes]
    m = len(aircon_order)
    aircon_to_idx = {aircon_id: idx for idx, aircon_id in enumerate(aircon_order)}

    # zone(행)축 = aircon-행 순서의 sensor_node (Option A). owner aircon idx가 곧 그 zone의 열 짝.
    zone_owner_idx: list[int] = []           # zone_idx → 소유 aircon의 order idx (열)
    node_to_zone_idx: dict[str, int] = {}    # sensor_node id → zone_idx (행)
    for aircon_idx, awn in enumerate(aircons_with_nodes):
        if awn.sensor_node is None:
            continue
        node_to_zone_idx[str(awn.sensor_node.id)] = len(zone_owner_idx)
        zone_owner_idx.append(aircon_idx)
    n = len(zone_owner_idx)

    # per-cell seed: 각 zone의 소유 aircon 셀에 seed_gain → N==M이면 seed_gain*np.eye와 bit-identical.
    gain = np.zeros((n, m))
    for zone_idx, aircon_idx in enumerate(zone_owner_idx):
        gain[zone_idx, aircon_idx] = config.seed_gain

    if influences:
        for inf in influences:
            aircon_idx = aircon_to_idx.get(str(inf.aircon_id))
            zone_idx = node_to_zone_idx.get(str(inf.sensor_node_id))
            if aircon_idx is None or zone_idx is None:
                # 현재 구성에 없는 aircon/sensor_node 참조(구성 변경 잔여 행) → 무시
                continue
            gain[zone_idx, aircon_idx] = float(inf.w_ij)
    return gain


def build_initial_state(
    aircons_with_nodes: list[AirconWithNodes],
    config: ControlMappingConfig,
    influences: list[AirconZoneInfluence] | None = None,
) -> ControllerState:
    """cold-start ControllerState. 운영 설계: CONTROLLING 시작, 구조 seed prior gain.

    PROBING 진입은 외부 오버라이드(probe override) 경유. 자동 진입 없음(TG-136).
    ★TG-170: zone(N)축=sensor_node id(aircon-행 순서, Option A), aircon(M)축=aircon id.
      현재 데이터모델은 aircon당 sensor 1개라 N==M이지만 축은 분리(N,M-generic). N==M 특수해로 무회귀.
    prediction_gain = influences materialize([zone(N), aircon(M)]) — influences 없으면 per-cell seed(=eye).
    drift·disturbance_coeffs=(N,)  /  last_command·actuator_latch·command_hysteresis=(M,).
    schema_version=3 = TG-170 shape 계약(N×M·sensor zone_order) 신호(C4).
    """
    aircon_order = [str(awn.aircon.id) for awn in aircons_with_nodes]     # M축(명령 발행 순서)
    m = len(aircon_order)
    # zone(N)축 = sensor_node id (aircon-행 순서, Option A와 정합). 현재 1:1이라 N==M.
    zone_order = [str(awn.sensor_node.id) for awn in aircons_with_nodes if awn.sensor_node is not None]
    gain = _materialize_prediction_gain(aircons_with_nodes, config, influences)  # (N,M)
    n = gain.shape[0]  # zone 수 (== len(zone_order))
    return ControllerState(
        phase=ControllerPhase.CONTROLLING,
        probe_progress=None,                         # CONTROLLING 시작 — probe_progress 불필요
        aircon_order=list(aircon_order),              # M — 명령 발행 순서 ↔ 물리 에어컨 id
        zone_order=list(zone_order),                  # N — sensor_node id (더 이상 aircon alias 아님)
        prediction_gain=gain,                         # (N,M) 구조 seed prior
        drift=np.zeros(n),                            # N — drift observer 초기 0
        previous_temperatures=None,                   # 첫 사이클 drift=0 (직전 온도 없음)
        last_command=np.zeros(m),                     # M — 직전 명령 없음 (warm-start 0)
        actuator_latch=[False] * m,                   # M — 전부 off 상태로 시작
        command_hysteresis=np.round(np.full(m, config.setpoint)),  # M — 라운딩 기준 = setpoint
        disturbance_coeffs=DisturbanceCoeffs(         # N — 외란 계수 초기값(거의 0, 학습으로 채워짐)
            ambient=np.full(n, 0.001),                # 외기 영향 아주 작게 시작
            solar=np.zeros(n),                        # 일사 0
            internal=np.zeros(n),                     # 내부발열 0
        ),
        excitation_buffer=[],                         # 온라인 학습용 명령 이력 비어있음
        online_previous=None,                         # 직전 학습 입력 없음
        update_counters=UpdateCounters(0, 0),         # W 갱신 적용/스킵 카운트 0/0
        schema_version=3,                             # ★TG-170 shape 계약 신호(C4)
    )


def build_control_input(
    aircons_with_nodes: list[AirconWithNodes],
    readings_by_mac: dict[str, float],
    ambient_temperature: float,
    config: ControlMappingConfig,
    *,
    occupied: bool,
    setpoint: float | None = None,
) -> ControlInput:
    """에어컨 리스트 순서 = zone/aircon 순서. 각 에어컨 sensor_node mac으로 온도 매핑.

    occupied·setpoint는 호출처(run_cycle)에서 주입:
      - 정상 트랙: occupied=resolve_schedule_state 결과, setpoint=resolve값
      - probe 트랙: occupied=False 강제(M3 우회), setpoint=config.setpoint(None 전달)
    zone=aircon 1:1 가정.
    """
    temps: list[float] = []
    offsets: list[float] = []
    # 에어컨 순서대로 그 에어컨의 센서노드 온도·존 오프셋을 모음 → (N,) 배열 (zone_order 정합)
    for awn in aircons_with_nodes:
        node = awn.sensor_node
        if node is None:
            # 센서노드가 안 붙은 에어컨 → 온도 못 읽음 → 사이클 진행 불가
            raise MissingReadingError(f"aircon {awn.aircon.id} 에 sensor_node 없음")
        temp = readings_by_mac.get(node.mac_address)
        if temp is None:
            # 노드는 있는데 최신 측정값이 없음(미보고) → 진행 불가
            raise MissingReadingError(f"sensor_node {node.mac_address} 최신 온도 없음")
        temps.append(float(temp))
        offsets.append(float(node.setpoint_offset))  # TG-159: 존별 목표 오프셋(기본 0)

    # ★inner_band/outer_band는 라이브러리 계약상 "절대 경계온도"(T_in/T_out, types.py:22-23)다.
    #   qp_solver가 predicted(절대온도) - inner_band로 위반량을 재고, decide ⑤가 center=inner
    #   기준으로 송신 setpoint를 만든다. 상대 밴드폭(1.0)을 그대로 넣으면 전 온도가 항상 위반
    #   → 제어 폭주 → 송신온도 음수 → clamp 16℃(최저 냉방) 사고. (2026-07-03 라이브서 실증)
    #
    # TG-159 존별 setpoint = base(store resolve) + node.setpoint_offset. (offset은 sensor/zone(N)축)
    #   - 오프셋 전부 0 → 스칼라 fast-path(배포경로 bit-identical 무회귀).
    #   - 하나라도 비0 → (N,) 벡터 주입. greengorae-control(핀 v0.2.0)이 (N,) setpoint/band를 소비:
    #     decide _zone_to_aircon가 W-열정규화 가중평균으로 aircon center를 낸다(broadcast는 스칼라 경로뿐).
    #   ★TG-170 이후 zone_order=sensor-id(aircon_order와 값 다름). 여기 인덱스 i는 aircon-행 순서라
    #     offsets[i]~zone_temperatures[i]~gain 행 i가 모두 정합(순열 없음).
    base = setpoint if setpoint is not None else config.setpoint
    if any(offsets):  # 비0 오프셋 존재 → 존별 벡터
        sp: float | np.ndarray = np.asarray(offsets, float) + base
        inner = sp + config.inner_band
        outer = sp + config.outer_band
    else:             # 전부 0 → 스칼라 (기존 배포경로와 값·dtype 동일)
        sp = base
        inner = base + config.inner_band
        outer = base + config.outer_band
    return ControlInput(
        zone_temperatures=np.asarray(temps, float),   # 에어컨 순서와 같은 zone 온도 배열
        ambient_temperature=float(ambient_temperature),  # 외기(현재 fallback 하드코딩, Phase 2서 실날씨)
        setpoint=sp,
        inner_band=inner,   # 절대 경계 = setpoint(_j) + 밴드폭
        outer_band=outer,
        occupied=occupied,
    )
