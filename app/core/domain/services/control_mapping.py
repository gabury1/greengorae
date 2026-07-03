"""순수 매핑: tempio 도메인 모델 ↔ greengorae_control 입력/상태.

domain 계층(순수) — I/O·시계·랜덤 없음. greengorae_control 타입을 구성만 한다.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np  # W·온도 등 배열/행렬 표현용

# 알고리즘 패키지의 입력/설정/상태 타입 (이 모듈은 이것들을 "조립"만 함)
from greengorae_control import ControlInput, ControllerConfig, ControllerPhase, ControllerState
from greengorae_control.domain.types import DisturbanceCoeffs, ProbeProgress, UpdateCounters

# AirconWithNodes = 에어컨 + 딸린 노드(센서노드·IR노드) 묶음 (composite 도메인 모델)
from app.core.domain.models.composite import AirconWithNodes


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


def build_initial_state(
    aircons_with_nodes: list[AirconWithNodes],
    config: ControlMappingConfig,
) -> ControllerState:
    """cold-start ControllerState. Phase 1A: probing 생략, 대각 seed gain.

    zone=aircon 1:1 → N==M. prediction_gain = seed_gain * I.
    """
    # 에어컨 id 목록 = 배열 행/열 순서의 기준 (run_cycle의 정렬과 동일해야 함)
    order = [str(awn.aircon.id) for awn in aircons_with_nodes]
    m = len(order)  # 에어컨 수 = 행렬 차원
    return ControllerState(
        # ⚠️ 스모크 임시(커밋 금지): probe E2E 확인용 콜드스타트 PROBING.
        #    운영 설계 = CONTROLLING 시작 + 모드 레버로 PROBING 진입(TG-136).
        phase=ControllerPhase.PROBING,
        probe_progress=ProbeProgress(                 # PROBING이면 필수(decide가 pp.step_index 직접 접근)
            step_index=0, cycles_in_step=0,
            trace=[], collected_steps=[], collected_decay=[],
        ),
        aircon_order=list(order),                     # W 행 순서 ↔ 물리 에어컨 id
        zone_order=list(order),                       # 1:1 가정 (zone=aircon, 진짜론 다대다)
        prediction_gain=config.seed_gain * np.eye(m), # ★W = 대각 단위행렬×seed = "각 에어컨 자기 zone만" 가짜 지도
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
        schema_version=1,                             # 상태 JSON 구조 버전
    )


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
    # 에어컨 순서대로 그 에어컨의 센서노드 온도를 모음 → zone_temperatures 배열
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

    # 알고리즘 입력으로 묶기
    return ControlInput(
        zone_temperatures=np.asarray(temps, float),   # 에어컨 순서와 같은 zone 온도 배열
        ambient_temperature=float(ambient_temperature),  # 외기(현재 fallback 하드코딩, Phase 2서 실날씨)
        setpoint=config.setpoint,
        inner_band=config.inner_band,
        outer_band=config.outer_band,
        occupied=False,                               # ⚠️ 스모크 임시(커밋 금지): probe 게이트 통과용. 운영=business_hours 연동
    )
