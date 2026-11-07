# Final Forecast Handoff Implementation Plan

> Implement each task in order. Check a step only after its verification passes.

**Goal:** 은수가 scheduler에서 호출할 수 있는 최종 reference 모델 코드·checkpoint·예제·검증을 서버 레포에 제공한다.

**Architecture:** `packages/greengorae-forecast`는 DB/MQTT/server import가 없는 독립 Python package다. 본죽/센터별 원본 PyTorch checkpoint 세 벌을 CPU에 한 번 로드하고 origin 입력으로 6 step을 rollout한 후 seed 평균의 ΔT에 gain 5.25를 한 번 적용한다. 서버 조립·데이터 조회·외기 수집은 은수의 scheduler branch에서 연결하며 기존 rule judgement를 바꾸지 않는다.

**Tech Stack:** Python 3.12, PyTorch 2.11.0, NumPy 2.5.4, pytest. 원 실험의 실제 설치 버전으로 먼저 검증한다.

## Global Constraints

- Final: `M-322100-2212-5.25`, Tmulti/Event/M1/F1/direct/trend, seeds 11/23/37. 새 softplus R/C 대조군 제외.
- Site/sensor 축 고정: bonjuk.hall, bonjuk.kitchen / center.s1–s4.
- 13개 5분 history grid, 각 grid 이전 관측, history/weather age 최대 600초, board/period 경계 금지.
- 원본 16-channel command encoding, 17-channel trend와 KST calendar를 그대로 재현한다.
- 외기 누락·미래·stale 입력은 명시적 오류. 임의 값으로 보충하지 않는다.
- Package 설치만으로 scheduler·제어·DB·MQTT가 실행되지 않는다. 현재 범위는 모델 전달이며 live 배포는 아니다.
- 원본 checkpoint byte hash와 source provenance를 manifest에 남긴다. 비밀키/전체 raw DB는 포함하지 않는다.

## Task 1 — Package contract and frozen artifacts

Files: `pyproject.toml`, `src/greengorae_forecast/{__init__,predictor}.py`, `src/greengorae_forecast/artifacts/{manifest.json,bonjuk/*.pt,center/*.pt}`, `examples/{bonjuk,center}.json`, `tests/fixtures/replay.json`, `tests/test_forecast.py` (all under package).

Interface:
```python
class ForecastInputError(ValueError): pass
class ForecastPredictor:
    def __init__(self, site: str): ...
    def predict(self, request: dict) -> dict: ...
```
Request fields: `site`, `origin_unix_s`, ordered `sensor_ids`, `history` and `history_time` [13,N], `command_history` [13,N,16], `u_prev/u_new` [N,16], `outdoor`, `weather_time`. Float timestamps use Unix seconds. Result: model id, origin, ordered sensors, six horizons and target times, raw/calibrated temperatures [6,N], seed min/max, per-sensor +30-minute temperatures.

- [x] Copy only the six reference checkpoints named by the frozen catalog and generate hash manifest.
- [x] Build replay fixtures from original saved inputs and predictions, including both sites and train/validation/test support; keep expected values independent of the new code.
- [x] Introduce explicit predictor stub raising `NotImplementedError`; run replay tests and confirm functional RED, not missing dependencies/import errors.

## Task 2 — Standalone inference and causal input helpers

Files: package `model.py`, `features.py`, `inputs.py`, `predictor.py`, `__main__.py`, tests.

Interfaces:
```python
def build_input(*, site, origin_unix_s, observations, commands, weather) -> dict: ...
def encode_commands(values, updated_at, at_unix_s): ...
```
Observations map sensor ids to records with `at_unix_s`, `temperature_c`, `board_id`, `period_id`. Commands contain `sensor_id`, `at_unix_s`, and optional `power/temp/mode/fan`. Weather contains `at_unix_s`, `temperature_c`.

- [x] Implement only the adopted RC+MLP architecture with unchanged state-dict keys and normalization, matrix exponential, allocation mask and neural forcing.
- [x] Derive history age, trend and calendar from validated causal input, and verify all fixture values against source predictions.
- [x] Build raw-input helper with causal selection, strict sensor order, unknown commands, origin request inclusion, board/period and stale-data checks.
- [x] Test corrupt checkpoint, future/stale/NaN/missing weather, wrong sensor order, wrong shapes, unknown site, raw helper causality and command encoding.
- [x] CLI accepts input JSON and prints prediction JSON, returning nonzero on invalid input.

## Task 3 — Install, replay, handoff and publish

Files: package README, `examples/shadow_scheduler.py`, `verification.json` and server `docs/forecast-model-handoff.md`.

- [x] Test an installed wheel from outside the checkout with bundled weights, no vault paths or source experiment imports.
- [x] Replay every common-support origin at both sites outside the unit-test fixture, compare each seed/raw/gain output and record maximum differences.
- [x] Measure CPU inference warm latency and package/weight sizes. Record hardware scope without device identifiers.
- [x] Document exact installation/import/CLI, sensor mapping, time/command contracts, missing external-weather seam and shadow-only handling.
- [x] Run package tests and confirm app/pyproject/lockfile/control code are unchanged.
- [x] Commit only handoff files and push branch. Draft PR #96 created; remote head verified.
- [x] Post repository/PR, install command, example, limitations and integration seams to 작업공유; verify the posted message.

Handoff: https://github.com/T-Gates/greengorae-server/pull/96

작업공유: https://t-gates.slack.com/archives/C0B8GJTSKGE/p1794070440641159
