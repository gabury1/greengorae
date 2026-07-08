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
    )


# 테스트 호환 별칭 (test가 _mapping_to_controller_config로 호출)
_mapping_to_controller_config = controller_config


def _materialize_prediction_gain(
    aircons_with_nodes: list[AirconWithNodes],
    config: ControlMappingConfig,
    influences: list[AirconZoneInfluence] | None,
) -> np.ndarray:
    """구조 seed prior(관계형 influences) → prediction_gain[N×N] 행렬.

    ★계약(control_mapping 스펙 TG-158):
      - 차원·순서는 aircon_id 순서 그대로(N==M, zone_order==aircon_order). 스냅샷 차원 보존을
        위해 sensor_node 축으로 절대 바꾸지 않는다.
      - materialize 방향 = [zone, aircon]: gain[zone_idx, aircon_idx] = w_ij.
        (qp_solver의 gain@u_aircon→zone 정합. row=zone, col=제어 aircon)
      - zone_idx = 그 sensor_node를 소유한 aircon의 order idx (zone=aircon 1:1 가정).
      - influences가 없으면(백필 전·빈 store) seed_gain*eye 폴백 → 기존 cold-start와 동일(무회귀).
      - influences가 있어도 **base가 seed_gain*eye**라, 특정 aircon 대각 행이 누락돼도
        self-gain은 seed_gain 유지(부분커버리지 무회귀 방지). influence 있는 셀만 override.
      - 대각만 담긴 influences(각 aircon 자기 zone, w=seed_gain)면 결과 == seed_gain*eye.
    """
    order = [str(awn.aircon.id) for awn in aircons_with_nodes]
    m = len(order)

    # influences 없으면 기존과 동일한 대각 seed로 폴백.
    if not influences:
        return config.seed_gain * np.eye(m)

    aircon_to_idx = {aircon_id: idx for idx, aircon_id in enumerate(order)}
    # sensor_node → 소유 aircon의 order idx = zone idx (zone=aircon 1:1)
    node_to_zone_idx: dict[str, int] = {}
    for idx, awn in enumerate(aircons_with_nodes):
        if awn.sensor_node is not None:
            node_to_zone_idx[str(awn.sensor_node.id)] = idx

    # ★per-cell 폴백: base를 seed_gain*eye로 시작 → influences에 대각 행이 없는 aircon도
    # self-gain이 seed_gain으로 유지된다(백필 후 신규 aircon·백필시 오프라인 센서 등
    # 부분커버리지에서 self-gain이 0으로 조용히 떨어지는 무회귀 갭 차단). influence 행이
    # 있는 셀만 그 값으로 override(명시적 0 포함). 대각만 채워지면 결과 == seed_gain*eye.
    gain = config.seed_gain * np.eye(m)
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
    zone=aircon 1:1 → N==M.
    prediction_gain = influences materialize([zone, aircon]) — influences 없으면 seed_gain*I.
    """
    # 에어컨 id 목록 = 배열 행/열 순서의 기준 (run_cycle의 정렬과 동일해야 함)
    order = [str(awn.aircon.id) for awn in aircons_with_nodes]
    m = len(order)  # 에어컨 수 = 행렬 차원
    return ControllerState(
        phase=ControllerPhase.CONTROLLING,
        probe_progress=None,                         # CONTROLLING 시작 — probe_progress 불필요
        aircon_order=list(order),                     # W 행 순서 ↔ 물리 에어컨 id
        zone_order=list(order),                       # 1:1 가정 (zone=aircon, 진짜론 다대다)
        prediction_gain=_materialize_prediction_gain(  # ★구조 seed prior(없으면 seed_gain*eye)
            aircons_with_nodes, config, influences
        ),
        drift=np.zeros(m),                            # drift observer 초기 0
        previous_temperatures=None,                   # 첫 사이클 drift=0 (직전 온도 없음)
        last_command=np.zeros(m),                     # 직전 명령 없음 (warm-start 0)
        actuator_latch=[False] * m,                   # 전부 off 상태로 시작
        command_hysteresis=np.round(np.full(m, config.setpoint)),  # 라운딩 기준 = setpoint
        disturbance_coeffs=DisturbanceCoeffs(         # 외란 계수 초기값(거의 0, 학습으로 채워짐)
            ambient=np.full(m, 0.001),                # 외기 영향 아주 작게 시작
            solar=np.zeros(m),                        # 일사 0
            internal=np.zeros(m),                     # 내부발열 0
        ),
        excitation_buffer=[],                         # 온라인 학습용 명령 이력 비어있음
        online_previous=None,                         # 직전 학습 입력 없음
        update_counters=UpdateCounters(0, 0),         # W 갱신 적용/스킵 카운트 0/0
        # schema_version: 라이브러리 기본값(2) 사용 — 명시 제거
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
    # TG-159 존별 setpoint = base(store resolve) + node.setpoint_offset.
    #   - 오프셋 전부 0 → 스칼라 fast-path(배포경로 bit-identical 무회귀).
    #   - 하나라도 비0 → (N,) 벡터 주입. greengorae-control(핀 v0.2.0)이 벡터 setpoint/band를
    #     브로드캐스트로 소비하고, v0.2.0 center는 zone_order(=aircon_order, N==M) 정합으로 처리.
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
