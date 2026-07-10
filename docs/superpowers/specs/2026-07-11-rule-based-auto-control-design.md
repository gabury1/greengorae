# 규칙 기반 자동제어 설계 v1 (decide() 교체 — 최종 합의)

- 날짜: 2026-07-11
- 상태: Fable(Claude) ↔ GPT 5.6 적대적 토론 2라운드 수렴안. 구현 전.
- 배경: 기존 `greengorae_control.decide()`(W행렬 학습 + probe 컨트롤러)를 버리고,
  검증 가능한 규칙 기반 자동제어로 교체한다. 목표: "단순, 효과, 무오류".
- 토론 이력: 초안(`47c4fce`) → 존별 독립·절감 근거 보강(`ed6e4b3`) → 본 문서(2라운드 최종).
  세션로그 `memory/team/sessions/leejhy/2026-07-11.md`(GPT 작성)의 미반영 결정을 본 문서가 흡수·대체한다.

## 0. 고객 요구사항 (본죽&비빔밥 안양성원점, 사장 직접 발화)

1. **습도 관리가 최우선** — 최대 24°C, 22~23°C 유지가 습도에 좋다.
2. 퇴근 후 주방 온도가 높으면 식재료가 상하니 자동으로 냉방.
3. 아침에 미리 켜지고 저녁에 알아서 꺼질 것.
4. 사장이 신경 안 쓰고 알아서 온도 유지.
5. (명시 규칙) 오픈 10분 전 최저기온 기동 / 마감 30분 전 송풍, 마감 정각 OFF /
   마감 후 주방 28°C↑ → 22°C 강풍, 25°C 도달 → 송풍 30분 → OFF.

## 1. 토론에서 확정된 핵심 결정

| 쟁점 | 결정 | 근거 |
|---|---|---|
| 영업 중 FAN 스윙(밴드 제어) | **폐기** | COOL↔FAN 왕복은 젖은 증발기 코일 재증발로 습도 악화 — 고객 1순위 요구 위반 |
| 영업 중 제어 방식 | **COOL-only L/M/H setpoint 조절 (HOLD/BOOST/ECO FSM)** | 제습(COOL 지속) 유지하면서 과냉 구간에 setpoint 상향으로 압축기 부하 절감 |
| PEAK/선냉 로직 (MORNING_ECO·PRE_PEAK·PEAK_COAST) | **v1 완전 제거** (비활성 분기도 넣지 않음) | TOU 요금제·에어컨 타입 미확인 상태에서 절감 근거 없음. 점심 러시 coasting은 습도 요구 충돌 |
| PRE_CLOSE 30분 FAN | **유지** (`pre_close_fan_enabled=true`, policy로 끌 수 있음) | 고객 명시 요구. 압축기 30분×N대 확실 절감. 습도 상승은 30분 한정 후 OFF. 습도 caveat 기록 |
| 주방 VENTING 30분 FAN | **유지** | 목적 재정의: 식재료 보호가 아니라 **증발기 코일 건조**(곰팡이·냄새 방지 위생 단계) + 고객 명시 요구 |
| PRE_OPEN 명령 | **COOL(L)/HIGH** (단 fresh 2회 T≤M이면 M/AUTO 완화, 완화 후 L 복귀 없음) | 고객 원문 "최저기온으로 켜기". 10분 유계 + OPEN FSM 인계로 과냉 위험 억제 |
| DRY 모드 | v1 제외 | 기종별 동작 상이 + 단방향 IR로 확인 불가 — 새로운 실패 형태 위험 |
| 습도 규칙 | **RH soft gate** (ECO 진입만 차단, 과냉 방지가 습도보다 우선) | RH는 온도 종속 상대값 — 단독 제어 근거로 부족. RH만으로 L/DRY 명령 금지 |
| 틱 주기 | **300초, 5분 경계 정렬** | 사용자 명시 "5분에 한 번". 마감 OFF 최대 지연 5분의 비용(≈0.25kWh)이 이중 스케줄링 복잡도보다 싸다 |
| 단방향 IR 신뢰성 | **30분 재단언(re-assert)** — non-OFF 명령만 | "한 번 보냈으니 적용됐다" 가정 금지. acked_at은 허브 IR 송출까지만 보장 |
| 주방 센서 식별 | `policy.parameters.rule_control.kitchen_sensor_node_id` (UUID) | 전역 env MAC보다 매장 스코프가 정확. 매장 1곳이라 SQL로 시드 |
| business_hours 정본 통일 | **별도 PR로 분리** | v1은 `stores.schedule.operating` 없으면 자동제어 미시작 + "설정 필요" 기록만 지킨다 |
| advisory lock | v1 제거 | 단일 RPi·단일 scheduler |
| 배포 | feature flag → shadow 3~7일 → 존 1개 canary → 전체 | shadow는 "무슨 명령을 냈을지"만 검증 — 정속기 오버슈트는 canary로만 검증됨 |

## 2. 전제조건 (설정 없으면 시작 안 함)

자동제어 시작 전 매장별 검증. 실패 시 **가짜 기본값으로 운전하지 않고** 자동제어를
시작하지 않으며 "설정 필요"를 관측 로그로 기록한다.

- `L = policy.min_target_temp`, `M = policy.default_target_temp`, `H = policy.max_target_temp`,
  `16 ≤ L < M < H ≤ 30`. 파일럿: L=22, M=23, H=24.
- `stores.schedule.operating`에 오늘 영업 구간 존재 (모바일 `business_hours`는 정본 아님).
- 제어 대상 에어컨에 SENSOR_NODE 연결.
- 주방 규칙은 `parameters.rule_control.kitchen_sensor_node_id` 있을 때만 활성.

**제어 우선순위** (위가 이김):
1. feature flag / shadow 모드
2. off 오버라이드 (전부에 우선, 재단언 없음)
3. on 오버라이드 (CLOSED를 effective OPEN으로)
4. setpoint 오버라이드 (FSM·RH gate·PRE_CLOSE FAN 무시, `COOL(지정온도)/AUTO` 고정)
5. sensor stale fail-safe
6. phase 명령 (PRE_OPEN/PRE_CLOSE/CLOSED 엣지)
7. OPEN 존 FSM / CLOSED 주방 FSM
8. 30분 재단언

## 3. Phase (매장 단위, KST, 반개구간)

| Phase | 구간 | 동작 |
|---|---|---|
| PRE_OPEN | [open−10분, open) | 전 존 `COOL(L)/HIGH`. fresh 2회 T≤M이면 `COOL(M)/AUTO` 완화(완화 후 L 복귀 없음). stale이어도 예약 기동은 발행 |
| OPEN | [open, close−30분) | 존별 HOLD/BOOST/ECO FSM (§4). fan=AUTO 고정 |
| PRE_CLOSE | [close−30분, close) | `pre_close_fan_enabled=true`(기본): 전 존 `FAN/AUTO`. false: OPEN FSM 유지. setpoint 오버라이드가 있으면 그게 우선 |
| CLOSED | 그 외 | 진입 엣지에 일반 존 OFF(재단언 없음). 주방 지정 존은 주방 FSM(§5). 휴무일 종일 CLOSED → 주방 보호 상시 동작 |

- 브레이크타임(다중 구간): 각 구간에 동일 규칙 (구간별 PRE_OPEN/PRE_CLOSE, 사이는 CLOSED).
- phase 엣지 명령은 1회 발행 + 부분실패 시 다음 틱 재발행 (기존 하강엣지 패턴).
- CLOSED 중 콜드스타트(state 없음): on 오버라이드 없는 일반 존에 OFF 1회 → 기준 상태 확립.

## 4. OPEN 존 FSM — HOLD / BOOST / ECO (존별 독립, COOL-only)

각 에어컨은 자기 zone 센서만 보고 독립 판단. 같은 틱에 홀 BOOST, 창가 ECO 가능.
모든 전이는 "fresh 2회"(§6) 확인 필요. 한 틱에 한 단계만 이동(H↔L 직접 점프 금지,
BOOST에서 fresh 2회 T<L인 과냉만 예외적으로 ECO 직행).

```
HOLD  : COOL(M)/AUTO   ← 기본, 콜드스타트 진입점
BOOST : COOL(L)/AUTO   ← 당기기 (더울 때)
ECO   : COOL(H)/AUTO   ← 절감 (시원할 때)
```

| 전이 | 조건 (fresh 2회 모두) |
|---|---|
| HOLD → BOOST | T ≥ M + deadband (23.5) |
| HOLD → ECO | T ≤ M − deadband (22.5) **그리고** RH gate 통과. 단 T < L이면 RH 무관 진입(과냉 방지 우선) |
| BOOST → HOLD | T ≤ M |
| BOOST → ECO | T < L (과냉 — 직행 허용) |
| ECO → HOLD | T ≥ M, 또는 (L ≤ T 이고 RH ≥ 65% fresh 2회) |
| ECO 유지 | T < L이면 RH 높아도 유지 (과냉 방지 > 습도) |

**RH soft gate**: soft ECO(절감 목적 진입)는 fresh 2회 모두 RH < 65%일 때만.
RH ≥ 65% 또는 RH 판정 불가 → `L ≤ T ≤ M−deadband` 구간에서 HOLD 유지(냉방 지속 = 제습 지속).
RH만으로 BOOST/L/DRY 명령 금지. RH 장기 초과는 "제습 성능 부족"으로 기록만.

- deadband = `policy.temperature_deadband_c` (0.5). 판정 임계(23.5)와 IR setpoint(H=24)는
  별개 개념이므로 근접해도 문제없음 — 왕복은 비대칭 복귀 임계(M)가 막는다.
- 콜드스타트(OPEN 중 state 없음): `COOL(M)/AUTO` 1회 → HOLD. 다음 틱부터 전이 허용.
- 같은 desired command는 재발행하지 않음 (재단언 §7 제외).
- `min_command_interval_seconds`(300)는 일반 setpoint 전환에만 적용.
  phase 엣지·오버라이드 시작/종료·stale fail-safe는 우회.

절감 논리(23°C 상시 대비): 냉방 전기료는 거의 전부 압축기 kWh. 에어컨 자체 센서는 천장
흡입구라 사람 위치보다 1~3°C 높게 읽어 과냉을 만든다 — 사람 높이 zone 센서 기준 ECO(H)
상향이 이 과냉 압축기 가동을 제거한다(정속기일수록 큼). COOL 유지라 제습 연속성도 지킨다.
추정 절감 5~20%는 가설 — 계측 전 외부 문구로 사용 금지, 파일럿에서 존 온도 vs 설정온도
차이 사전 로깅 + 23°C 고정 기준일과 kWh 비교로 검증.

## 5. CLOSED 주방 FSM

대상: `kitchen_sensor_node_id`가 연결된 에어컨 1대. CLOSED phase에서만 활성.

```
IDLE    : OFF 상태.        fresh 2회 T ≥ 28°C → COOL(22)/HIGH 발행 → COOLING
COOLING : fresh 2회 T ≤ 25°C → FAN/AUTO 발행, venting_until=now+30분 저장 → VENTING
VENTING : now ≥ venting_until → OFF → IDLE
          종료 전 fresh 2회 T ≥ 28°C → COOLING 복귀 (식재료 보호 > 코일 건조)
```

- 28/25 히스테리시스(3°C)로 채터링 없음. 임계값은 식재료 안전의 과학적 근거가 아니라
  매장 요구 기반 운영 임계값임을 명시.
- VENTING 목적 = **증발기 코일 건조**(냄새·곰팡이 저감). 실내 제습 아님.
- COOLING 중 센서 fresh인 동안 30분 재단언.
- 콜드스타트: state 없음 + fresh 2회 T≥28 → COOLING / 그 외 → OFF 1회 후 IDLE /
  DB에 `venting_until` 남아 있으면 남은 시간만 VENTING 복원.
- VENTING은 센서 stale이어도 저장된 타이머까지 수행 후 OFF.

## 6. 센서 신뢰 규칙

**stale**: 최신 유효 관측이 600초 이상 과거.

**fresh 2회**: 서로 다른 최근 관측 2개가 모두 — (a) 600초 이내, (b) 관측 간격 60~600초,
(c) 시간순 정상·중복 아님, (d) 해당 전이 조건 만족. **틱 2회가 아니라 관측 2개**
(틱 기준이면 반응이 10분+ 지연됨). RH 조건은 같은 두 관측의 유효 humidity 사용.
관측 1개뿐이면 stale 단정은 안 하되 상태 전이 보류.

**stale fail-safe** (일반 존):
- HOLD/ECO 중 stale → 재단언 중지, FSM 정지 (현 상태 방치 — M/H는 안전한 온도)
- BOOST(L) 또는 PRE_OPEN L/HIGH에서 OPEN 진입 후 stale → `COOL(H)/AUTO` 1회 발행 후 정지
  ("아는 마지막 공격 명령만 보수적으로 해제" — 침묵은 공격 냉방 무기한 유지라 더 위험)
- 오버라이드 명령은 사용자 명시 명령이므로 stale 무관 유지
- 복구: fresh 2회 확보 → HOLD(M/AUTO) 재진입 후 다음 틱부터 전이

**주방**: IDLE 중 stale → 새 냉방 시작 금지. COOLING 중 fresh→stale → `COOL(H)/AUTO` 1회
+ 재단언 중지 + 장애 기록. 복구 시 COOLING 기준으로 25°C 종료 재판정.

## 7. 30분 재단언 (단방향 IR 보상)

운영 계약: **자동제어 활성 중에는 백엔드가 에어컨 상태의 소유자다.** 임시 수동 조작은
앱 오버라이드로 한다. 물리 리모컨 조작은 감지 불가하며 다음 자동 명령 또는 재단언에서
덮어써질 수 있다 (파일럿 사장님께 고지).

- 대상: OPEN FSM COOL / on·setpoint 오버라이드 COOL / 주방 COOLING — non-OFF만.
- 조건: desired command 불변 + 마지막 성공 `acked_at`부터 1,800초 경과 + stale 정지 존 아님
  + phase·오버라이드 변경 없음.
- 제외: CLOSED 일반 존 OFF(사장 수동 ON을 30분마다 꺼버리는 참사 방지), stale 정지 존,
  종료 시각 도달한 PRE_CLOSE FAN·VENTING.
- desired 변경 시 타이머 초기화. ACK 실패는 재단언과 별개로 즉시 전송 실패 처리.
- IR 명령은 절대 상태(power/mode/temp) 멱등 명령만 사용 — toggle식 코드 금지 확인.
- 재단언은 허브 IR 송출 재시도이지 에어컨 수신 증명이 아님.

## 8. 오버라이드 상호작용

- off: 항상 최우선. OFF 발행, 재단언 없음.
- on: CLOSED → effective OPEN (OPEN FSM 적용). 만료 시 실제 phase가 CLOSED면 OFF.
- setpoint: `COOL(지정온도)/AUTO` 고정, FSM·RH gate·PRE_CLOSE FAN 무시, 30분 재단언 대상.
  CLOSED에서 setpoint 단독으로는 전원 안 켬(on과 함께여야). 만료 시 영업 중이면 HOLD, 영업 외면 OFF.
- probe: 실행하지 않음, deprecated 로그만.

## 9. 상태 저장

새 migration: `rule_control_state (store_id PK, schema_version, state jsonb, updated_at)`.
state 내용: 매장 phase, 에어컨별 {FSM 상태, 마지막 desired command(mode/temp/fan),
마지막 발행·ack 시각, 완화 플래그(PRE_OPEN)}, 주방 {IDLE|COOLING|VENTING, venting_until}.
- publish 성공(ack)한 존만 상태 갱신, 실패 존은 다음 틱 재시도.
- 기존 `controller_state`(W행렬)는 첫 배포에서 삭제하지 않음 (후속 정리).

## 10. 설정값 (v1)

| 설정 | 값 | 위치 |
|---|---:|---|
| L / M / H | 22 / 23 / 24°C | policy min/default/max_target_temp |
| deadband | 0.5°C | policy.temperature_deadband_c |
| min_command_interval | 300초 | policy.min_command_interval_seconds |
| scheduler tick | 300초(5분 정렬) | Settings `TEMPIO_CONTROL_INTERVAL_SECONDS` |
| sensor stale | 600초 | 코드 상수(설정화 가능) |
| fresh 관측 간격 | 60~600초 | 코드 상수 |
| RH soft gate | 65% | 코드 상수 |
| PRE_OPEN / PRE_CLOSE | 10분 / 30분 | 코드 상수 |
| pre_close_fan_enabled | true | policy.parameters.rule_control |
| kitchen trigger/stop | 28 / 25°C | policy.parameters.rule_control (기본값 코드) |
| kitchen target / venting | 22°C / 1,800초 | policy.parameters.rule_control (기본값 코드) |
| command reassert | 1,800초 | 코드 상수 |
| kitchen_sensor_node_id | UUID | policy.parameters.rule_control (없으면 주방 규칙 비활성) |
| rule_control_enabled / shadow | flag | Settings `TEMPIO_RULE_CONTROL_ENABLED` / `_SHADOW` |

## 11. 구현 모듈 (헥사고날 배치)

- `app/core/domain/models/rule_control.py` — phase/FSM 상태/desired command 모델
- `app/core/domain/services/control_phase.py` — 영업시간 → phase 순수 함수
- `app/core/domain/services/zone_rule_control.py` — HOLD/BOOST/ECO + RH gate + stale 판정 순수 함수
- `app/core/domain/services/kitchen_rule_control.py` — 주방 FSM 순수 함수
- `app/core/ports/rule_control_state_repository.py` + postgres adapter — 상태 저장
- `AutoControlUsecase` 교체 — probe/decide/W-state 경로 제거, 규칙 orchestration
- `app/common/container.py` — 새 조립, QP controller 의존 제거

모든 판정 함수는 DB/MQTT 접근 없이 `now`·관측·상태를 인자로 받는 순수 함수 —
시각·온도 경계 고정값 단위테스트.

## 12. 테스트 계획

- phase resolver: open−10분/close−30분/close 정각 경계, 24:00 마감, 브레이크타임 2구간,
  special_days, 휴일, 설정 누락(시작 안 함) 시각 고정 테스트.
- 존 FSM: 전이표 전체 + fresh 2회 미충족 보류 + RH gate(통과/차단/판정불가) +
  T<L 과냉 우선 + 한 단계 이동 제한 + 콜드스타트 HOLD.
- 주방 FSM: 28/25 전이, VENTING 타이머·복원, 재과열 복귀, 콜드스타트 3분기, stale 처리.
- stale fail-safe: BOOST 중 stale→H 1회, HOLD 중 stale→무발행, 복구 재진입.
- 재단언: 1,800초 경과 발행, OFF 제외, desired 변경 리셋.
- 오버라이드: off 최우선, on의 effective OPEN, setpoint 고정·만료 분기, CLOSED setpoint 단독 무시.
- usecase: phase별 IR payload(mode/temp/fan 정수 계약), 부분실패 재시도, 매장 격리.

## 13. 배포 순서

1. 정책값·schedule·주방 UUID 검증 (설정 필요 로그 확인)
2. feature flag OFF로 배포
3. shadow 3~7일 — phase 판정·밴드·RH·stale·예상 명령 수 로그 검증
4. 존 1개 canary — PRE_OPEN·OPEN 전이·온도 하강률·BOOST 오버슈트 실측 (정속/인버터 판별)
5. 주방 FSM canary — 28/25 전이·VENTING 타이머
6. 전체 존 확대. 이상 시 flag 즉시 OFF (manual-only 복귀)
7. 검증 지표: 실제 kWh **그리고** 22~24°C 유지시간이 함께 좋아져야 성공.
   PRE_CLOSE 구간 RH 상승 폭도 파일럿 지표로 수집.

## 14. 비범위 (별도 작업)

- business_hours ↔ stores.schedule.operating 정본 통일 마이그레이션 (별도 PR)
- PEAK/TOU 대응·선냉 (요금제·전력계 확인 후 별도 실험)
- DRY 모드, 에어컨 N대 교차 운전, 외기 보상
- controller_state(W행렬) 테이블 정리
