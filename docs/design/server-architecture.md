# tempio-server 설계 문서 — 왜 이렇게 만들었나

> 대상 독자: 이 코드를 처음 읽는 백엔드 팀원.
> 목적: 구조 나열이 아니라 **결정의 이유**를 설명한다. "어디에 뭐가 있다"는 CLAUDE.md와 `docs/api/backend-api-routing.md`가 맡고, 이 문서는 "왜 거기에 있냐"를 맡는다.
> 기준 코드: `feature/tg-222` 워크트리 (2026-07 기준). 코드 인용은 `파일경로:라인`.

---

## 1. 시스템 한 장 그림

tempio-server는 매장 에어컨 온도 최적화(서늘/그린고래)의 **백엔드 단일 서버**다. 매장에 설치된 허브(ESP32)가 센서값을 MQTT로 올리고, 서버는 그걸 쌓고 판단해서 IR 명령을 다시 MQTT로 내린다.

```
                         [매장]
   센서노드(BLE) ──> 허브(ESP32) <──── IR ────> 에어컨
                        │  ▲
        tempio/<hub>/report │  │ tempio/<hub>/commands
                        ▼  │
                 Mosquitto 브로커 (MQTT over WSS, Cloudflare tunnel)
                        │  ▲
              subscribe │  │ publish
                        ▼  │
 ┌──────────────────── tempio-server (FastAPI, 단일 프로세스) ─────────────────┐
 │                                                                            │
 │  inbound adapters          application/domain            outbound adapters │
 │  ┌─────────────────┐      ┌──────────────────┐      ┌───────────────────┐  │
 │  │ mqtt_subscriber  │────>│ ReportService     │────>│ postgres_repo      │  │
 │  │ auth_router      │     │ CommandService    │     │ (raw SQL)          │  │
 │  │ mobile_router    │────>│ usecase ~54개     │────>│ mqtt_publisher     │  │
 │  │ dashboard_router │     │                   │     │ jwt/supabase/oauth │  │
 │  │ device_router    │     │                   │     │ verifier들          │  │
 │  │ control_scheduler│     │                   │     └───────────────────┘  │
 │  └─────────────────┘      └──────────────────┘               │             │
 │        ▲    ▲    ▲                                           ▼             │
 └────────┼────┼────┼──────────────────────────────────── PostgreSQL ─────────┘
          │    │    │                                     (24 테이블)
     모바일앱  대시보드  디바이스 스크립트
     (JWT)  (Supabase) (X-API-Key)
```

붙는 클라이언트는 셋이고, 전부 `/api/v1` 아래로 들어온다 (`app/core/adapters/inbound/api_v1_router.py:8-13`):

| 클라이언트 | 라우터 | 라우트 수 | 인증 |
|---|---|---|---|
| 모바일 앱 (점주) | `auth_router` + `mobile_router` | 6 + 6 | 자체 JWT |
| 관리 대시보드 (우리 팀/운영) | `dashboard_router` | 43 | Supabase Bearer |
| 디바이스 세팅 스크립트 | `device_router` | 9 | X-API-Key |

HTTP 외의 입력이 둘 더 있다. **MQTT subscriber**(`app/core/adapters/inbound/mqtt_subscriber.py`)는 `tempio/+/report` 와일드카드 하나로 모든 허브의 리포트를 받고, **ControlScheduler**(`app/core/adapters/inbound/control_scheduler.py:21`)는 주기 tick으로 자동제어를 구동한다 — 단, 자동제어 런타임 배선은 현재 의도적으로 꺼져 있다(§4.4).

프로세스 구조는 단순하게 유지했다: FastAPI 프로세스 하나가 HTTP + MQTT 구독 + (스케줄러)를 전부 품는다. `app/main.py:24-93`의 lifespan에서 컨테이너 조립 → MQTT 연결(10회 재시도, 실패 시 기동 자체 중단, `app/main.py:34-50`) → subscriber를 asyncio task로 띄운다. 파일럿 규모(매장 수 개, 허브 수 대)에서 프로세스를 쪼갤 이유가 없고, 단일 프로세스면 배포·관측·로컬 재현(compose.yaml 하나)이 전부 쉬워진다.

---

## 2. 왜 헥사고날인가

`app/core/`는 `domain / application / ports / adapters` 4레이어다. 흔히 말하는 "DB 교체 대비"가 이유가 **아니다** — DB는 Postgres 고정이고 raw SQL을 쓴다(§3.1). 이 프로젝트에서 포트-어댑터 분리가 실제로 돈값을 하는 지점은 세 곳이다.

**① 제어 알고리즘 교체.** 제어 두뇌는 갈아끼우는 게 전제다. 실제로 QP 기반 엔진과 규칙 기반 엔진 두 벌이 존재하고(§4.2), 같은 `run_cycle(store_id, *, now)` 계약 위에서 교체된다. 판단 로직이 라우터·DB에 눌어붙어 있었다면 이 교체는 불가능했다.

**② 하드웨어 없이 테스트.** 허브는 매장에 있다. `MqttSubscriber`는 "받아서 파싱해 콜백에 넘기기"까지만 하고, 저장·비즈니스 로직은 콜백 너머에 있다(`mqtt_subscriber.py:23-25` 모듈 docstring, 콜백 배선은 `app/common/container.py:235-240`). 덕분에 메시지 라우팅은 MQTT 연결 없이 단위 테스트가 되고(`mqtt_subscriber.py:104-106`), 유즈케이스는 fake repo로 테스트한다. 테스트가 unit ~600개 / integration 131개(DB 필요, `tests/integration/` 16파일)로 유지되는 기반이다.

**③ 조립 지점이 한 곳.** 객체 그래프는 전부 `app/common/container.py`의 `build_app_container()`(185행~)에서 조립되고, `app/main.py:30-31`이 `app.state.container`에 싣는다. 라우터는 `app/common/dependencies.py:77-78`의 `get_container()`로 꺼내 쓴다. "이 유즈케이스에 뭐가 주입되는지"를 알고 싶으면 container.py 한 파일만 보면 된다. dev/prod 스위치(대시보드 인증 verifier 택1, controller state 백엔드 택1 — `container.py:226-230, 242-247`)도 전부 여기서 갈린다.

비용도 있다: 레이어를 통과만 하는 위임-only 래퍼가 양산됐다(§6.1). 이건 헥사고날 자체의 문제가 아니라 "모든 라우트마다 유즈케이스 1개" 규약을 기계적으로 적용한 결과고, TG-222에서 정리 대상이다.

---

## 3. 요청이 흐르는 길 — 대표 시나리오 2개

처음 코드를 읽을 때 이 두 경로만 따라가면 레이어 감이 잡힌다.

### 3.1 센서 report: MQTT → DB

```
허브 publish "tempio/<hub_mac>/report"
  → MqttSubscriber._handle_message        (adapters/inbound/mqtt_subscriber.py:101)
      토픽 가운데 세그먼트 = hub_id (payload 아님, :113-120)
      JSON "type" 필드로 3분기: hub_status / cmd_ack / 센서 report (:134, :164, :191)
  → report_callback = ReportService.process_report   (배선: common/container.py:235)
  → ReportService.process_report          (domain/services/report_service.py:22)
      1. 허브/노드 자동등록 upsert (없으면 생성, 있으면 last_seen 갱신)
      2. runtime.sensor_reports 저장 (수신 원본)
      3. public.sensor_readings 저장 (대시보드·알고리즘이 읽는 도메인 테이블)
  → PostgresRepository                    (adapters/outbound/postgres_repo.py)
```

여기 박힌 결정들:

- **발신자 식별은 payload가 아니라 토픽으로.** JSON을 열기 전에 누가 보냈는지 안다. 펌웨어가 payload를 어떻게 바꾸든 발신자 식별은 안 흔들린다 (`mqtt_subscriber.py:12-13`).
- **한 토픽에 type 3종.** 허브가 report/ack/hub_status를 전부 `.../report` 한 토픽으로 보내고 서버가 `type` 필드로 라우팅한다. 구독이 `tempio/+/report` 하나라 허브가 늘어도 구독 변경이 없다.
- **동기 콜백은 `asyncio.to_thread`로.** DB 저장은 동기(blocking)라 이벤트 루프를 막지 않게 스레드로 넘긴다 (`mqtt_subscriber.py:151-156, 172-178, 195-198`).
- **메시지 1건 실패가 루프를 못 죽인다.** `_handle_message`가 예외를 전부 흡수하고 Loki `event=mqtt_message_error`로 남긴다 (`mqtt_subscriber.py:199-212`). 브로커 연결이 끊기면 5초 백오프 후 재접속 (`:91-99`). clean session이라 끊긴 동안의 QoS0 report는 유실되는데, report는 "최신값만 의미 있는" 데이터라 의도적으로 감수한 트레이드오프다 (`:86-90`).
- **자동등록(upsert).** 매장 설치 시 허브를 미리 등록 안 해도 첫 report에 DB 레코드가 생긴다. 설치 절차를 단순하게 만들기 위한 선택.
- **raw SQL, ORM 없음.** `postgres_repo.py:10`의 `create_engine` + `text()`. 스키마는 Alembic 리비전 15개(`migrations/versions/`)로 관리하고 테이블은 24개. 조회가 대시보드용 집계·조인 위주라 ORM 추상화보다 SQL을 그대로 보는 쪽이 디버깅이 빨랐다. 수신 원본(`runtime` 스키마)과 도메인 테이블(`public`)을 분리해서, 파싱·매핑이 실패해도 원본은 남는다.

### 3.2 수동 제어: 대시보드 클릭 → IR 발행

```
POST /api/v1/dashboard/... (manual control)
  → dashboard_router.manual_control       (adapters/inbound/dashboard_router.py:577)
      인증: VerifyDashboardAdminUsecase (Bearer 검증, §5)
  → ManualControlUsecase.execute          (application/dashboard/manual_control_usecase.py:24)
      1. 대상 조회: aircon → IR 노드 MAC + 허브 MAC (없으면 404 계열 AppException)
      2. 요청 검증: power/mode/fan/swing/온도 화이트리스트 (:86-97)
      3. DB에 제어요청 레코드 먼저 생성 (감사 추적, :35-40)
      4. Command(type="IR_SEND", target=ir_node_mac) 빌드 (:59-63)
  → CommandService.send_command           (domain/services/command_service.py:43)
      cmd_id 채번 → CommandLog DB 저장 → MQTT 발행
  → MqttPublisher → "tempio/<hub_mac>/commands"   (common/constants.py:2)
  → (나중에) 허브가 cmd_ack 발행 → subscriber 분기 2 → CommandService.process_ack (:66)
      → pending 레코드가 success/fail로 갱신
```

여기 박힌 결정들:

- **DB 먼저, 발행은 나중.** 제어요청 레코드를 만들고 나서 발행한다. 발행이 실패하면 레코드를 FAILED로 마킹하고 사용자에게 FAILED를 돌려준다 (`manual_control_usecase.py:65-78`). 성공해도 상태는 PENDING이다 — **publish 성공 ≠ 에어컨이 실제로 반응**이기 때문에, ACK가 와야 비로소 success가 된다. "보냈으니 됐겠지"를 스키마 차원에서 금지한 것.
- **에러 메시지는 고정 문자열.** DB의 error_message는 프론트 노출 경로라서 raw 예외(SQL 조각 등) 대신 고정 사유만 저장한다 (`manual_control_usecase.py:10-11`).
- **MQTT 계층은 MAC 기반.** 대시보드는 UUID로 말하지만 허브는 자기 MAC 토픽만 구독한다. UUID→MAC 해석을 유즈케이스에서 끝내고 발행한다 (`manual_control_usecase.py:58`, device 쪽은 `application/device/_hub_resolver.py`).
- **cmd_id는 1~65535 순환 채번 + DB seed.** 메모리 카운터만 쓰면 서버 재시작 때 1부터 다시 시작해 `runtime.command_logs`의 pending UNIQUE(hub_id, cmd_id)와 충돌한다. 그래서 첫 채번 때 DB max에서 이어간다 (`command_service.py:24-35`).

---

## 4. 제어 루프 설계

자동제어는 이 서버의 존재 이유이면서 가장 조심스럽게 다루는 부분이다. 구조는 3단으로 쪼개져 있다.

### 4.1 타이머 / 오케스트레이션 / 사이클의 3분리

```
ControlScheduler (adapters/inbound/control_scheduler.py:21)
  └ 소유: 타이머뿐. tick을 벽시계 5분 경계(:00/:05/…)에 정렬 (:11-18)
ScheduledAutoControlUsecase (application/control/scheduled_auto_control_usecase.py:9)
  └ 소유: 전매장 1패스 — 매장 목록 조회, allowlist 게이트, 매장별 예외 격리
XxxAutoControlUsecase.run_cycle(store_id, *, now)
  └ 소유: 매장 1개의 판단 + 발행 + 상태 저장
```

이유:

- **스케줄러는 MqttSubscriber와 같은 결의 driving adapter다.** "시간"도 MQTT처럼 외부에서 들어오는 트리거일 뿐이므로 inbound adapter에 두고, 매장 순회 로직은 application으로 뺐다 (`control_scheduler.py:22-27` docstring). 덕분에 `run_all_stores`는 타이머 없이 테스트된다.
- **경계 정렬 tick.** 마감 정각 OFF·오픈 예열 시각의 지터를 줄이려고 tick을 `:00/:05` 경계에 맞춘다 (`control_scheduler.py:11-18`).
- **격리 2중.** 매장 하나가 터져도 다음 매장은 계속 돌고, 목록 조회가 터져도 데몬은 안 죽는다 — `run_all_stores`는 CancelledError 외에는 예외를 안 던지는 게 계약이다 (`scheduled_auto_control_usecase.py:14, 36-83`).
- **allowlist 게이트 (TG-156).** `TEMPIO_CONTROL_STORE_ALLOWLIST`(콤마구분)가 설정되면 그 매장만 제어한다 (`scheduled_auto_control_usecase.py:39-46`, `app/common/config.py:35-37, 82-87`). 서버가 뜨자마자 전 매장을 제어해버리는 사고를 막는 config 레벨 killswitch.

### 4.2 제어 엔진이 왜 두 벌인가

`app/core/application/control/`에 같은 `run_cycle` 계약을 가진 엔진이 병존한다:

| 엔진 | 파일 | 방식 |
|---|---|---|
| `AutoControlUsecase` | `auto_control_usecase.py` (598 LOC) | QP 최적화 — 외부 패키지 `greengorae_control.decide()`에 위임 (:26-27) |
| `RuleAutoControlUsecase` | `rule_auto_control_usecase.py` (633 LOC) | 규칙 기반 v1 — phase 머신 + 온도 밴드 + 주방 FSM (순수 함수에 위임) |
| `junhy_rule_auto_control_usecase.py` | (234 LOC) | 규칙 기반의 병렬 실험 구현 (§6.4) |

두 벌인 이유는 과도기이기 때문이다. QP 엔진은 probe(체계적 탐침)로 매장별 열응답 행렬 W를 식별한 뒤 최적화를 푸는 접근인데, 파일럿에서 예측 불가한 거동이 부담이라 **설명 가능한 규칙 기반 v1**(`docs/superpowers/specs/2026-07-11-rule-based-auto-control-design.md`)을 만들어 대체하는 중이다. 선택은 `TEMPIO_CONTROL_ALGORITHM_ID`(기본 `"qp"`, `config.py:53`)로 갈린다. 두 엔진이 같은 인터페이스라 스케줄러·override·발행 경로·로그·대시보드를 전부 그대로 재사용한다 (`junhy_rule_auto_control_usecase.py:4-6`).

**greengorae-control을 외부 패키지로 뺀 이유** (`pyproject.toml:34`, git tag `v0.5.0` 고정): 제어 알고리즘은 수학 코드라 서버와 릴리스 주기가 다르다. 알고리즘 개선이 서버 배포를 강제하지 않고, 서버는 태그 고정으로 "어떤 버전의 두뇌가 돌았는지"가 재현 가능하다. 서버 쪽 `AutoControlUsecase`는 decide()의 입출력을 DB·MQTT와 연결하는 오케스트레이션만 담당한다.

### 4.3 controller state — 무엇을 왜 저장하나

QP 엔진의 매장 상태는 `ControllerPhase`(PROBING/CONTROLLING)와 probe 진행도를 갖고, `TEMPIO_CONTROLLER_STATE_BACKEND=postgres`면 `controller_state_snapshots` 테이블에, 아니면 in-memory에 저장된다 (`container.py:242-247`). 사이클은 크게 세 트랙으로 갈린다 (`auto_control_usecase.py:53` 상태코드 참고):

- **off 게이트 트랙** — off override가 활성이면 진입엣지에 IR OFF 발행 + probe 취소, 이후 steady면 아무것도 안 한다 (:141-177).
- **probe 트랙** — probe override 진입엣지에 phase→PROBING + ProbeProgress 초기화 (:220-232), W 식별이 끝나면 PROBING→CONTROLLING 졸업 (:247-248). override 없이 state만 PROBING인 "leaked PROBING"은 가드로 CONTROLLING에 리셋한다 (:375-383).
- **controlling 트랙** — decide() 결과대로 발행 후 state 저장 (:413-435).

**발행 성공 가드**가 규칙 엔진 쪽엔 더 명시적으로 계약화돼 있다 (`rule_auto_control_usecase.py:9-17` docstring):

- 같은 desired는 재발행하지 않는다. 단 non-OFF desired는 마지막 publish 성공 후 1,800초가 지나면 1회 재단언한다 — IR은 단방향이라 유실 보상이 필요하다.
- **publish 성공은 "MQTT 발행까지"만 의미한다.** 허브 ACK·에어컨 수신은 미보장이라고 docstring에 못 박아뒀다 (정직한 계약). 실제 ACK 루프는 v2.
- **발행 실패한 존은 상태를 갱신하지 않는다** → 다음 tick에 자동 재시도. "보냈다고 착각한 채 상태만 전진"하는 최악의 케이스를 막는다.
- shadow 모드는 발행·DB 저장 없이 판정만 시뮬레이션한다 — 실매장에 붙이기 전 드라이런용.

### 4.4 지금은 꺼져 있다 (중요)

현재 브랜치에서 자동제어 **런타임 배선은 코드 레벨에서 제거**됐다. `app/main.py:56-57` — "환경변수 오설정만으로 다시 켜지지 않도록 scheduler task 생성 경로를 제거했다." `container.py`도 제어 엔진 유즈케이스를 조립하지 않는다 (조회·override용 `GetControlStatusUsecase`/`ManageOverrideUsecase`만 배선, `container.py:349-358`). 파일럿 매장에서 실물 에어컨을 건드리는 기능이라, "끄는 것"을 env 플래그가 아니라 코드 삭제로 처리한 운영 안전 조치다 (커밋 `28a0651`, `bcc424f`). 엔진·스케줄러 코드와 테스트는 살아 있으므로, 재가동은 배선 커밋을 되살리는 명시적 PR로만 가능하다.

---

## 5. 인증이 왜 3원인가

클라이언트 셋의 신뢰 모델이 서로 달라서, 하나로 통일하는 게 오히려 이상하다.

**① 모바일 = 자체 JWT.** 점주 앱은 소셜 로그인(OAuth) 후 우리가 발급한 access/refresh 토큰을 쓴다. 흐름: `auth_router`(social-login/join-store/refresh/logout/me, `auth_router.py:41-86`) → `SocialLoginUsecase` 등 → `JwtAuthTokenService`(`adapters/outbound/jwt_auth_token_service.py`, 배선 `container.py:218-221`). 점주는 우리 DB의 member/store와 묶여야 하고(초대코드로 매장 연결), 토큰 수명·세션 무효화를 우리가 통제해야 하므로 자체 발급이다.

**② 대시보드 = Supabase Bearer.** 운영 대시보드는 Supabase(구글 OAuth)가 발급한 토큰을 서버가 검증만 한다 — 대시보드용 회원 체계를 또 만들 이유가 없어서다. `VerifyDashboardAdminUsecase`(`application/dashboard/verify_dashboard_admin_usecase.py`)가 이메일 검증 여부 확인 후 우리 DB의 admin 레코드와 바인딩한다. dev 우회 플래그(`TEMPIO_ENABLE_DEV_DASHBOARD_AUTH`)가 있는데, **prod 환경에서 켜면 기동 자체가 실패한다** — 생성자에서 `RuntimeError`를 던진다 (`verify_dashboard_admin_usecase.py:20-24`, 환경 판정은 `config.py:93-95`). "개발 편의 플래그가 실수로 prod에 새는" 흔한 사고를 부팅 시점에 차단한 것. Supabase 미설정 환경에선 `NotConfiguredDashboardTokenVerifier`가 꽂혀 명시적으로 거부한다 (`container.py:226-230`).

**③ 디바이스 = X-API-Key.** 디바이스 세팅 스크립트는 사람 로그인이 없으므로 공유 키를 헤더로 보내고, 서버는 `hmac.compare_digest`로 상수시간 비교한다 (`app/common/dependencies.py:265-277`). 타이밍 공격 방지용으로 `==` 대신 compare_digest를 쓰는 게 규약이다. 키가 빈 문자열이면 인증을 걸지 않는다 (`config.py:9`) — 로컬 개발 편의이며, prod에선 반드시 설정한다.

---

## 6. 현재 설계 부채 (정직하게)

TG-222 리팩토링이 존재하는 이유다. 새로 합류했다면 "왜 이렇게 지저분하지?"라고 느낄 지점들이고, 전부 알려진 문제다.

### 6.1 위임-only 래퍼 과다

`*_usecase.py` 파일이 54개인데 상당수가 레이어를 통과만 한다. 극단 예가 `ListStoresUsecase`(`application/dashboard/list_stores_usecase.py`) — repo 메서드 하나를 그대로 호출하는 9줄짜리다. `list_*`/`get_*` 조회 계열 다수가 이 패턴이다. 또 `send_command` 한 줄을 감싸는 래퍼가 6종이다: device 4개(`set_protocol/set_interval/reset_node/reset_hub`) + `HubStatusUsecase` + `TestUsecase` (예: `application/hub_status_usecase.py:14-16`). "라우트마다 유즈케이스 1개" 규약의 기계적 적용 결과인데, 읽는 사람 입장에선 파일 홉만 늘어난다. → 방향: 검증·조합·트랜잭션이 없는 순수 위임은 통합하거나 제거.

### 6.2 God 파일 두 개

- **`adapters/outbound/postgres_repo.py` — 1,640 LOC.** `SensorRepository` 단일 포트(`app/core/ports/repository.py:25`, 추상 메서드 33개)가 센서 저장·mobile 홈·dashboard 집계·수동제어·스케줄까지 전부 물고 있다. 포트가 크니 fake도 크고, 어떤 유즈케이스가 실제로 뭘 쓰는지 시그니처만으로 알 수 없다. 후발 기능들은 이미 분리된 repo를 쓰기 시작했고(`postgres_device_repository.py`, `postgres_work_order_repository.py` 등 outbound에 12개+), 기존 덩어리를 같은 방식으로 쪼개는 게 남은 일이다.
- **`adapters/inbound/dashboard_router.py` — 1,008 LOC, 43라우트.** 매장·에어컨·허브·유저·멤버십·작업지시·스케줄·제어가 한 파일이다. 도메인별 서브라우터로 분리 대상.

### 6.3 레이어 경계 위반

- `application/dashboard/create_store_usecase.py:3-4`와 `application/dashboard/manage_override_usecase.py:22`가 `adapters/inbound/dto`를 import한다 — **application→inbound 역의존**. 유즈케이스가 HTTP 요청 DTO 타입을 알아버려서, 그 유즈케이스를 스케줄러나 CLI에서 재사용하려면 HTTP DTO를 만들어 넘겨야 하는 모순이 생긴다. 입력 모델을 application 쪽에 정의하고 라우터가 변환해 넘기는 게 원칙.
- `domain/services/command_service.py:18-20` — 도메인 서비스가 repo와 MQTT publisher를 **직접** 보유한다. 포트 타입이긴 하지만 "도메인 서비스가 I/O를 오케스트레이션"하는 것 자체가 application 책임과 섞인 상태다. 동작은 문제없으나 레이어 정의가 흐려지는 지점.

### 6.4 병렬 구현 혼재

규칙 제어에 개발자 이름이 붙은 병렬 파일들이 커밋돼 있다: `junhy_rule_auto_control_usecase.py`, `domain/services/junhy_rule_control.py`, `ports/junhy_rule_control_state_repository.py`, outbound의 `junhy_*` repo 2종. 실험을 본선과 분리하려는 의도였지만, 지금은 "어느 게 canonical인지"를 코드가 말해주지 않는다. 로컬 브랜치도 19개가 살아 있다. → 방향: 규칙 엔진 canonical 확정 후 병렬 구현 삭제, 죽은 브랜치 정리.

### 6.5 요약 — TG-222가 고칠 것

| 부채 | 조치 |
|---|---|
| 위임-only 래퍼 | 순수 위임 통폐합 |
| `postgres_repo.py` 1,640 LOC | 도메인별 repo 분리 (기존 분리 repo 패턴 따라) |
| `dashboard_router.py` 43라우트 | 도메인별 서브라우터 분리 |
| application→inbound DTO 역의존 | 입력 모델을 application으로 이동 |
| junhy_* 병렬 구현 | canonical 확정 후 제거 |

---

## 7. 규약 — 새 기능은 어디에 어떻게

레포 루트 `CLAUDE.md`의 "기능 구현 사이클"이 source of truth다. 요약하면:

**어디에 만드나 (레이어별):**

| 만들 것 | 위치 | 기준 |
|---|---|---|
| HTTP 엔드포인트 | `adapters/inbound/<영역>_router.py` + `adapters/inbound/dto/` | 라우터는 인증 의존성 + 유즈케이스 호출 + 응답 변환만. 로직 금지 |
| 유즈케이스 | `application/<영역>/xxx_usecase.py` | 검증·조합·트랜잭션 경계가 있을 때만 새 파일. 순수 위임이면 만들지 말 것 (§6.1 반복 금지) |
| 도메인 규칙 | `domain/models/`, `domain/services/` | 프레임워크·I/O import 없는 순수 로직 지향 (규칙 제어의 순수 함수들이 모범) |
| 외부 의존 인터페이스 | `ports/` | core가 **요구**하는 것만 정의. 거대 포트에 메서드 추가하지 말고 좁은 포트 신설 (§6.2) |
| 구현체 | `adapters/outbound/` | raw SQL은 `text()` + bindparam. 새 테이블은 Alembic 리비전 필수 |
| 조립 | `common/container.py` + `common/dependencies.py` | 생성자 주입은 container, 라우터 제공은 dependencies |

**어떻게 만드나 (TDD 사이클, CLAUDE.md 원문 요지):** ① 기능 분석(경계·입출력·인증 조건 확인) → ② 정상 1개 + 엣지(거부/권한/빈 데이터/경계값) 테스트 먼저 작성 → ③ RED 확인 — 실패 이유가 "기능이 없어서"인지 확인 → ④ 테스트를 통과시키는 최소 구현 (unrelated refactor 금지) → ⑤ GREEN + 관련 전체 테스트. 이 사이클 없이 "구현 완료"라고 말하지 않는 게 팀 규약이다.

**기타 상수 같은 규칙:**

- env는 전부 `TEMPIO_` prefix (`app/common/config.py`). 시크릿은 `.env`, 커밋 금지.
- MAC은 항상 `canonical_mac()`으로 정규화 후 사용 (`app/common/mac.py`) — 펌웨어가 콜론 유무·대소문자를 섞어 보낸다.
- 구조화 로그는 `logger.info(..., extra={"_obs": {...}})` 패턴 — Loki 조회의 기반이므로 event 이름을 아무렇게나 짓지 말고 기존 event 목록을 먼저 확인.
- 실물 에어컨을 건드리는 코드(제어 배선)는 env 플래그가 아니라 **명시적 PR**로만 켠다 (§4.4의 선례).

---

*문서 이력: 2026-07-14 초판 (TG-217, feature/tg-222 워크트리 기준). 코드가 리팩토링되면 인용 라인은 어긋날 수 있다 — 구조 변경 PR에서 이 문서도 함께 갱신할 것.*
