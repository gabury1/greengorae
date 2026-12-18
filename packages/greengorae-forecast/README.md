# GreenGorae final forecast reference

최종 확정 모델 **`M-322100-2212-5.25`**를 scheduler에서 직접 import할 수 있는 독립 package다. 매장 A/센터 각각 원본 checkpoint 3개(seed 11/23/37)를 포함한다. 기존 rule-based 제어 옆에서 예측값을 기록하는 shadow 실행용이며 DB 조회, 외기 수집, scheduler 조립, 에어컨 명령 전송은 이 package에 들어 있지 않다.

> **가중치는 비공개라 이 공개 사본에 빠져 있다.** 매장 데이터로 학습한 checkpoint(`src/greengorae_forecast/artifacts/<site>/seed-*.pt`)가 없으므로 `ForecastPredictor` 생성·CLI·예제·`tests` 의 모델 로드 구간은 가중치를 `artifacts/` 아래에 두기 전에는 동작하지 않는다(`manifest.json` 의 hash 와 맞아야 한다).

## 바로 실행하기

레포 루트에서 별도 Python 3.12 환경으로 실행한다. 서버의 기존 `uv sync` 대상이나 lockfile은 변경하지 않았다.

```sh
uv venv --python 3.12 .venv-forecast
uv pip install --python .venv-forecast/bin/python --torch-backend cpu './packages/greengorae-forecast[test]'
.venv-forecast/bin/python -m greengorae_forecast packages/greengorae-forecast/examples/store_a.json
.venv-forecast/bin/python -m greengorae_forecast packages/greengorae-forecast/examples/center.json
.venv-forecast/bin/python packages/greengorae-forecast/examples/shadow_scheduler.py
```

예제 JSON은 동결된 기존 실험의 실제 입력 window다. 현재 현장 상태나 새 날짜 성능 측정값이 아니다. CLI는 성공 시 stdout에 결과 JSON을 출력하고 잘못된 입력은 stderr의 `status=skipped`와 exit code 2로 반환한다. 네트워크나 DB 접속은 없다.

Python에서 사용하는 최소 코드는 다음과 같다. `ForecastPredictor`는 매 tick마다 만들지 말고 **프로세스 시작 시 site별 한 번** 생성한다.

```python
import json
from pathlib import Path
import torch
from greengorae_forecast import ForecastPredictor

torch.set_num_threads(1)  # scheduler의 CPU/thread 정책에 맞춰 초기화 시 한 번 설정
predictor = ForecastPredictor("store_a")
request = json.loads(Path("packages/greengorae-forecast/examples/store_a.json").read_text())
result = predictor.predict(request)
print(result["temperature_30min_c"])
```

학습/검증 환경의 실제 버전은 Python 3.12, PyTorch 2.11.0, NumPy 2.5.4다. 모델은 CPU에서 실행한다. 여섯 checkpoint의 합계는 459,882 bytes이며 PyTorch 설치 dependency 크기는 별도다. Linux/arm64 CPU dependency가 `torch==2.11.0+cpu`로 resolve되는 것을 확인했지만, 서버에서의 실제 실행은 별도 확인이 필요하다.

## 무엇을 계산하나

- Learned RC + Masked Source MLP / History Features / Multi-window Trend / Direct / DMT loss(6:3:1)의 **기존 bounded-sigmoid-rate reference**다. 11/06 softplus R/C 실험 모델이 아니다.
- sensor 온도를 state로 사용하고 매 5분마다 RC matrix exponential과 background/source MLP로 다음 온도를 계산한다. Background MLP `33→64→64→1`, Source MLP `97→64→64→1`이다.
- 6 step을 계산해 +5/10/15/20/25/30분을 반환한다. 미래 관측·미래 command·미래 외기는 넣지 않는다. origin의 history/trend/command/외기는 고정하고 calendar와 예측 온도를 갱신한다.
- 3 seed의 raw prediction을 평균한 뒤 한 번만 `T_origin + 5.25 * (T_raw - T_origin)`를 적용한다. Gain을 RC step 안에 반복해서 곱하지 않는다.
- `seed_min_c`/`seed_max_c`는 seed 범위이며 confidence interval이 아니다. 예측은 명령의 causal effect나 실제 전력 절감을 의미하지 않는다.
- 원본 6 checkpoint를 byte 그대로 복사했다. 로드 전에 SHA-256과 site/구조/seed/sensor 축을 검사하고 `torch.load(weights_only=True)`를 사용한다. 출처와 hash는 `src/greengorae_forecast/artifacts/manifest.json`에 있다.

## Site와 sensor 축

| Site | 입력·출력 순서 | Source slot의 원 실험 매핑 |
|---|---|---|
| `store_a` | `store_a.hall`, `store_a.kitchen` | 홀, 주방 |
| `center` | `center.s1`, `center.s2`, `center.s3`, `center.s4` | I1 입구측, I2 M2측, I3 외측, I4 A3측 |

`site`는 모델 이름이지 임의의 서버 store UUID가 아니다. 서버의 store/sensor/IR identity를 이 축에 매핑하는 설정이 필요하다. **새 매장이나 sensor 재배치에 이 checkpoint를 임의로 적용하지 않는다.** Center source 배분은 S1/S2와 S3/S4 그룹 안이지만 RC coupling은 모든 서로 다른 sensor 쌍을 허용한다.

## 입력 계약

모든 시간은 UTC Unix **seconds**(소수 허용), 온도는 °C다. Calendar feature만 모델 원본과 같은 KST(+09:00)로 계산한다. `origin_unix_s`는 예측 기준 시각이며 요청 처리 완료 시각으로 바꾸지 않는다.

| Field | Shape / 의미 |
|---|---|
| `site` | `store_a` 또는 `center` |
| `sensor_ids` | 위 순서 그대로인 N개 문자열 |
| `origin_unix_s` | forecast origin |
| `history` | `[13,N]`, origin−60분부터 5분 grid의 **직전 원실측** |
| `history_time` | `[13,N]`, 각 값이 실제 측정된 시각; grid timestamp가 아님 |
| `command_history` | `[13,N,16]`, 각 grid 시각보다 엄격히 이전에 발행한 request 이력 |
| `u_prev` | `[N,16]`, origin보다 엄격히 이전 request 상태 |
| `u_new` | `[N,16]`, origin 시각의 새 request까지 반영한 상태. scheduler tick에 새 request가 없으면 u_prev와 같음 |
| `outdoor` | origin 당시 이용 가능한 외기 원실측 |
| `weather_time` | 해당 외기 관측 시각 |

각 history 값은 해당 grid보다 미래이면 안 되고, age가 600초를 넘으면 안 된다. 마지막 history는 원 학습의 event 경계를 재현하도록 origin보다 **엄격히 이전**이어야 한다. Weather는 origin 이전 또는 같은 시각이며 age≤600초다. Missing/NaN/stale/future 값은 `ForecastInputError`다. Package가 현재 실온·0·임의 weather로 대신 채우지 않는다.

### 원실측·command 기록으로 입력 만들기

`build_input(site=..., origin_unix_s=..., observations=..., commands=..., weather=...)`가 grid 선택, age, command encoding을 생성한다. 미래 관측/명령은 제외하고, board/period 경계나 중복 시각은 오류로 반환한다.

- `observations`: `{sensor_id: [{"at_unix_s": ..., "temperature_c": ..., "board_id": ..., "period_id": ...}, ...]}`. **현재 period의 모든 sensor에 60분 history**가 필요하다. 최근 구간만 넣어도 되지만 origin−60분 grid 직전 관측까지 있어야 한다. `period_id`는 설치·이설·운영 경계가 승인된 실제 구간 식별자다.
- `commands`: `[{"sensor_id": ..., "period_id": ..., "at_unix_s": ..., "power": ..., "temp": ..., "mode": ..., "fan": ...}, ...]`. `sensor_id`는 위 source slot이다. 원 실험과 같이 `sent_at`을 우선하고 없으면 `created_at`을 사용한다. 이것은 **요청 정보**이며 ACK나 실제 compressor 상태가 아니다. Command state를 복원할 수 있도록 period 내 history 이전의 마지막 request도 가져와야 한다.
- `weather`: `{"at_unix_s": ..., "temperature_c": ...}`. 원 실험의 외기는 기상청 AWS 관측(매장 A: 매장 인근 관측소, 센터: 용산)이었다. 서버의 외기 수집/저장 adapter는 이 전달 범위에 포함하지 않는다.
- Command의 필드 누락/null은 기존 상태를 덮어쓰지 않는다. 해당 period에서 처음부터 관측되지 않은 필드는 unknown으로 남긴다. Unknown을 OFF로 단정하지 않는다. 같은 시각의 중복 request는 원 학습에서 제외한 ambiguous case이므로 skip한다.

원본 16-channel encoding은 `[power, (temp-24)/10, power_known, temp_known, mode==1, mode==4, mode_known, fan==0, fan==1, fan==2, fan==3, fan_known, age_power, age_temp, age_mode, age_fan]`이다. Age는 `log1p(minutes)/log(1441)`, unknown은 value/age 0과 known=0이다. enum을 서버의 문자열과 임의 대응하지 말고 기존 IR_SEND numeric payload와 맞춘다. `encode_commands`를 직접 쓸 수도 있다.

`predict`는 history_time으로 age와 17-channel trend를 내부 계산한다. 호출자가 trend나 미래 target을 보내지 않는다. 17개는 v5/v15/v30/dv5, validity 4개, source span 4개, observation age 5개다. 같은 원실측이 반복된 구간의 slope validity는 0이다.

## 출력과 shadow 연결

- `temperature_c`: gain 적용된 `[6,N]` 예상 °C.
- `raw_temperature_c`: 같은 seed 평균의 gain1 예상 °C.
- `target_unix_s`: `origin + horizon*60`.
- `temperature_30min_c`: 마지막 step을 sensor id로 매핑한 dict.
- `model_id`, `checkpoint_sha256`, `output_gain`, `origin_unix_s`, `sensor_ids`: 저장할 provenance.

최종 rule judgement와 발송 코드에는 이 결과를 연결하지 않는다. Scheduler의 site별 데이터 조회 후 `await asyncio.to_thread(predictor.predict, request)`로 호출하고, 결과 또는 skip 사유를 기록하는 seam으로 사용한다. `examples/shadow_scheduler.py`는 실행 가능한 예제다. 최신 scheduler PR #95의 `DispatchZoneScheduleUsecase.execute_bucket`는 store batch를 처리하고, `app/entrypoints/scheduler/build.py`가 조립한다. 이 PR에는 해당 경로의 변경을 넣지 않았다.

서버 담당 쪽에서 연결할 것은 (1) store/sensor/source mapping, (2) 과거 온도·request 조회와 period/board 경계, (3) 외기 adapter, (4) forecast/skip 결과 저장이다. 같은 site는 batch 내 한 번 실행하고 결과에 origin/target timestamp를 남기면 +30분 실제 관측과 나중에 비교할 수 있다. 다음 command 이후 관측은 기존 hold 평가와 조건이 달라지므로 후속 request 시각도 함께 기록한다.

입력 부족·runtime 실패는 예측을 skip하고 기존 규칙 실행은 계속하는 방향이다. 이 package 설치만으로 shadow 경로가 live 활성화되는 것은 아니다.

## 검증과 한계

```sh
cd packages/greengorae-forecast
../../.venv-forecast/bin/python -m pytest tests -q
```

`tests/fixtures/replay.json`은 원본 저장 prediction에서 추출한 18개 독립 expected case다. 실제 함수 stub으로 RED를 확인한 뒤 구현했다. 원본 source 접근 환경에서는 다음으로 전체 common-support origin을 대조한다.

서버 루트 `pytest.ini`는 서버의 `tests/`만 수집한다. CI의 별도 `forecast package` job은 이 package의 wheel을 독립 CPU 환경에 설치하고 34개 test와 CLI/shadow 예제를 실행한다. 서버 dependency에 PyTorch를 추가하지 않고 두 test suite를 각각 검증한다.

```sh
python tools/verify_source_replay.py /path/to/original/algorithm/assets
```

결과와 CPU timing은 `verification.json`에 저장한다. 6,251개 origin(매장 A 4,508·센터1,743), 6 step, 모든 sensor를 비교했다. 최대 raw 차이 약0.00000573°C, gain5.25 차이 약0.0000301°C이며 원본 float32 연산의 batch 크기 차이 범위다. Trend feature는 동일했다. Darwin arm64/1 thread에서 warm median은 약1.2–1.3ms였다. Linux 서버의 dependency import/cold start·DB/weather 조회 latency는 이 숫자에 포함되지 않는다.

Gain5.25는 +30분 validation의 사전 감지를 우선한 사용자 선택이다. 9/19 supported event, weighted hit lead13.86분, sensor 평균 quiet-window FA70.90%이며 새로운 날짜의 일반화·실서비스 알림 신뢰성을 보장하지 않는다. Seed 범위는 uncertainty calibration이 아니다. 새 매장 모델이나 heating 전용 성능을 확인한 결과도 아니다.
