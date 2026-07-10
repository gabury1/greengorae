# 규칙 기반 자동제어 설계 (decide() 교체)

- 날짜: 2026-07-11
- 상태: 설계 확정 대기 (구현 전)
- 배경: 기존 `greengorae_control.decide()`(W행렬 학습 + probe 컨트롤러)를 버리고,
  검증 가능한 단순 규칙 기반 자동제어로 교체한다. 목표는 "가장 간단하면서 효과 좋고,
  오류 없이 동작"이다.

## 1. 범위

**바꾸는 것**
- `AutoControlUsecase.run_cycle`의 [7] probe 게이트, [8]~[9] occupied 엣지 판정,
  [10]~[12] `build_control_input`/`decide()` 호출부 → phase 머신 + 규칙 엔진으로 교체.
  (PRE_OPEN은 occupied=False 구간이므로 기존 [9] false-steady 관망보다 phase 판정이
  먼저 와야 한다 — occupied 엣지 개념은 phase 머신이 흡수한다.)
- W행렬·probe·학습 상태(`ControllerState`, `ProbeProgress`, `AirconZoneInfluence` 경로) 미사용 처리.
- probe 오버라이드 kind는 수신하더라도 무시(로그만).

**유지하는 것**
- 스케줄러 틱(`ControlScheduler`) → 전매장 순회(`ScheduledAutoControlUsecase`) → 매장 사이클 골격.
- off/on/setpoint 오버라이드 게이트와 우선순위 (off > 전부).
- `resolve_schedule_state`(occupied + setpoint 판정, peaks 반영).
- IR 발행 경로(`Command.build_ir_command`, `_emit`/`_emit_off`), 부분실패 시 last_occupied 미갱신 재시도.
- 파일럿 게이트(`store_allowlist`).

## 2. Phase 머신

매 틱마다 매장별로 phase를 순수 함수로 판정한다 (KST, 반개구간).
오늘의 영업 구간(open, close)은 `resolve_schedule_state`와 동일한 우선순위
(special_days > closed_on_holidays > operating.hours)로 구한다.

| Phase | 구간 | 동작 |
|---|---|---|
| PRE_OPEN | [open−10분, open) | 전 에어컨 `COOL, temp=policy.min_target_temp` |
| OPEN | [open, close−30분) | 에어컨별 밴드 제어 (§3) |
| PRE_CLOSE | [close−30분, close) | 전 에어컨 `FAN` (냉방 정지, 잔열 냉기로 버팀) |
| CLOSED | 그 외 전부 | 마감 엣지에 OFF 발행 → 이후 주방 과열 감시 (§4) |

- 마감 시각 OFF는 CLOSED 진입 엣지에서 발행한다(기존 하강엣지의 "엣지에서 1회 + 부분실패
  시 재시도" 패턴을 phase 전환에 그대로 적용). PRE_CLOSE 동안 FAN으로 켜져 있으므로
  CLOSED 진입 시 반드시 OFF가 나간다.
- 영업 구간이 여러 개인 매장(브레이크타임)은 각 구간에 동일 규칙을 적용한다
  (각 open 10분 전 PRE_OPEN, 각 close 30분 전 PRE_CLOSE). 구간 사이는 CLOSED.
- 휴무일/특수휴무는 종일 CLOSED — 주방 감시는 CLOSED에서 항상 동작하므로 휴무일에도 주방 보호가 유지된다.
- phase 전환 명령(PRE_OPEN 진입, PRE_CLOSE 진입)은 **진입 엣지에서 1회 발행**하고,
  발행 부분실패 시 다음 틱에 재발행한다(last_occupied 재시도 패턴과 동일).

## 3. OPEN — 밴드 제어 (전기료 절감의 본체)

절감 논리: 식당 냉방 전기료는 거의 전부 압축기 kWh다. (1) 과냉 차단, (2) setpoint 규율,
(3) 피크 시간대 setpoint 상향이 레버다. 송풍 소비전력은 냉방의 1/10 이하이므로
과냉 구간을 송풍으로 바꾸는 것 자체가 절감이다.

핵심 가설(23°C 상시 가동 대비 절감 근거): 에어컨 자체 센서는 천장 흡입구에 있어
사람 위치보다 1~3°C 높게 읽는다 → 같은 23°C 설정에서도 실제 존은 20~21°C까지
과냉되는 경우가 흔하다. 사람 높이 zone 센서 기준 송풍 컷이 이 과냉 압축기 가동을
제거한다(정속기일수록 효과 큼). 추정 절감 5~20% — 매장의 과냉 정도에 따라 다르며,
파일럿에서 자동제어 켜기 전 존 온도 vs 설정온도 차이를 로깅해 사전 검증한다.

**존별 독립 제어**: 판정 단위는 매장이 아니라 에어컨 1대다. 각 에어컨은 자기 zone 센서
온도만 보고 독립적으로 결정한다 — 같은 틱에 홀은 COOL, 창가는 FAN일 수 있다.
모드 전환 최소 간격·마지막 모드 상태도 에어컨별로 따로 관리한다.

에어컨별로, 해당 에어컨의 zone 센서 온도 `T`와 스케줄 setpoint `S`
(`resolve_schedule_state` 결과 — peaks 시간대 상향이 자동 반영됨)에 대해:

```
T ≥ S + deadband  →  COOL(S) 발행          (냉방 복귀)
T ≤ S − deadband  →  FAN 발행               (송풍 전환, 압축기 정지)
그 사이            →  발행 없음 (관망)
```

- `deadband` = `policy.temperature_deadband_c` (현재 기본 0.5°C).
- **모드 전환 최소 간격**: 직전 모드 전환 후 `policy.min_command_interval_seconds`가
  지나기 전에는 반대 방향 전환을 하지 않는다 (인버터 재기동 손실·IR 스팸·채터링 방지).
- OPEN 진입 엣지 또는 상태 없음(서버 재기동, 콜드스타트) → `COOL(S)` 1회 발행이 기본
  (쾌적 우선의 안전 기본값).
- 운영 권고: 파일럿 매장 정책값을 deadband 0.75~1.0°C, min_command_interval 900초로
  상향 조정 (DB 정책 행 수정, 코드 변경 없음).

## 4. CLOSED — 주방 과열 감시

주방 zone 센서(§6 설정)가 연결된 에어컨 1대를 대상으로 하는 3-상태 FSM:

```
IDLE     : T_주방 ≥ 28°C  →  COOL 22°C, fan=HIGH 발행  →  COOLING
COOLING  : T_주방 ≤ 25°C  →  FAN 발행, venting 시작시각 기록  →  VENTING
VENTING  : 30분 경과      →  OFF 발행  →  IDLE
```

- 28/25의 3°C 히스테리시스로 채터링 없음. 재과열 시(≥28) 어느 상태에서든 COOLING 재진입.
- 대상 에어컨 식별: `awns` 중 `sensor_node.mac_address == 주방 센서 MAC`인 에어컨.
  없으면 규칙 비활성(경고 로그 1회/틱).
- 상태 복구: 서버 재기동으로 FSM 상태를 잃었을 때 —
  `T ≥ 28` → COOLING으로 재진입, `T < 28` + 상태 미상 → OFF 1회 발행 후 IDLE
  (송풍 켜둔 채 방치되는 것 방지, OFF는 멱등).

## 5. 상태 저장

- 필요한 상태: 매장별 `{aircon_id: {mode: COOL|FAN|OFF, since: ts}}` + 주방 FSM
  `{phase: IDLE|COOLING|VENTING, venting_started_at: ts|null}` + 기존 `last_occupied`.
- 새 경량 테이블 `rule_control_state (store_id PK, state jsonb, updated_at)` 1개 추가.
  기존 `controller_state`(W행렬 구조)는 건드리지 않고 미사용으로 둔다 (삭제는 후속 정리).

## 6. 설정 (Settings, prefix TEMPIO_)

| 키 | 기본값 | 의미 |
|---|---|---|
| `KITCHEN_SENSOR_MAC` | `44:B1:76:18:3B:7A` | 주방 zone 센서 MAC (본죽&비빔밥 안양성원점) |
| `PRE_OPEN_MINUTES` | 10 | 오픈 전 예열 시작 |
| `PRE_CLOSE_FAN_MINUTES` | 30 | 마감 전 송풍 전환 |
| `KITCHEN_HOT_C` | 28.0 | 주방 감시 발동 온도 |
| `KITCHEN_COOL_DONE_C` | 25.0 | 주방 냉각 완료 → 송풍 전환 온도 |
| `KITCHEN_VENT_MINUTES` | 30 | 주방 송풍 유지 시간 |
| `KITCHEN_TARGET_C` | 22.0 | 주방 냉각 목표 온도 |

주방 센서는 매장 1곳뿐이라 전역 설정으로 시작한다. 매장이 늘면 policy.parameters로 이관.

## 7. 안전선 (오류 없이 동작)

- 센서 리딩 없음/stale → 해당 에어컨 **관망(발행 0)**, 다음 틱 재시도. 잘못된 명령보다 무행동.
- phase 판정·밴드 판정·주방 FSM은 전부 `now`를 인자로 받는 순수 함수 → 시각 고정 테스트.
- 파싱·판정 예외는 매장 단위 격리(기존 계약 유지 — 한 매장 실패해도 데몬 안 죽음).
- off 오버라이드는 주방 감시 포함 전부에 우선한다 (사장님 수동 OFF가 항상 이김).
- IR 발행 부분실패 → 상태 미갱신 → 다음 틱 재발행 (기존 패턴).

## 8. 테스트 계획

- phase resolver: 경계값(open−10분 정각, close−30분 정각, close 정각, 24:00 마감,
  브레이크타임 2구간, special_days, 휴일) 시각 고정 테스트.
- 밴드 제어: 밴드 상/하/내부, min_command_interval 미경과 시 전환 억제, 콜드스타트 COOL.
- 주방 FSM: 28↑ 발동, 25↓ 송풍, 30분 후 OFF, 재과열 재진입, 재기동 복구(OFF 멱등), 센서 부재.
- 오버라이드: off 활성 시 주방 감시 억제.
- usecase 레벨: phase별 발행 명령(payload의 mode/temp/fan 값) 검증.

## 9. 비범위 (v2 후보)

- 에어컨 N대 교차 운전(동시 가동 억제, 피크 수요 절감).
- 외기온도 보상 setpoint.
- 절감량 리포트 연동 강화.
