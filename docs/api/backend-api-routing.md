# Backend API Routing

작성일: 2026-06-07
상태: Source of truth for backend router layout

## 결론

백엔드의 모든 JSON API는 `/api/v1` 아래로 묶는다.

FastAPI router 파일은 `app/core/adapters/inbound/` 바로 아래에 두고, 파일명과 APIRouter 인스턴스명 모두 `*_router` 형식을 사용한다.

HTML 페이지 라우터는 두지 않는다. 웹 대시보드 화면은 Next.js `web-dashboard`가 담당하고, 백엔드는 JSON API만 제공한다.

Auth는 JSON API만 제공한다. Apple 로그인은 iOS native flow에서 받은 credential을 모바일 앱이 `/api/v1/auth/social-login`으로 전달하는 방식이며, 별도 backend callback route를 active API surface로 두지 않는다.

각 API surface가 해야 할 일과 endpoint별 책임은 `docs/api/backend-api-responsibilities.md`를 기준으로 한다.

## Router Files

```text
app/core/adapters/inbound/
├── api_v1_router.py
├── auth_router.py
├── mobile_router.py
├── dashboard_router.py
├── device_router.py
├── health_router.py
├── dto/
│   ├── auth_request.py
│   ├── auth_response.py
│   ├── dashboard_request.py
│   ├── dashboard_response.py
│   ├── mobile_request.py
│   └── mobile_response.py
└── mqtt_subscriber.py
```

## FastAPI Composition And Dependencies

FastAPI 앱 조립 기준은 다음과 같다.

- `app/main.py`는 FastAPI app entrypoint와 lifespan만 담당한다.
- `app/common/container.py`의 `build_app_container(settings)`가 repository, MQTT publisher/subscriber, domain service, usecase를 조립한다.
- `app/main.py`는 조립된 `AppContainer`를 `app.state.container`에 저장한다.
- `app/common/dependencies.py`는 FastAPI `Request`에서 `request.app.state.container`를 꺼내 router에 필요한 service/usecase/session dependency를 반환한다.
- Router는 `app.state`에 직접 접근하지 않는다. Router는 `Depends(...)` provider만 사용한다.

`app.state`에는 요청별 데이터를 저장하지 않는다. 앱 실행 중 공유할 객체 그래프만 `AppContainer` 하나로 보관한다.

## Prefixes

| Router file | APIRouter variable | URL prefix | 역할 |
| --- | --- | --- | --- |
| `api_v1_router.py` | `api_v1_router` | `/api/v1` | v1 JSON API aggregate router |
| `auth_router.py` | `auth_router` | `/auth` | 소셜 login-or-create, 초대코드, 토큰 갱신/폐기, dev-only 토큰 발급 |
| `mobile_router.py` | `mobile_router` | `/mobile` | 매장 사용자용 모바일 앱 API |
| `dashboard_router.py` | `dashboard_router` | `/dashboard` | Next.js 웹 대시보드가 호출하는 내부 운영 API |
| `device_router.py` | `device_router` | `/devices` | 허브/디바이스 확인, 명령, MQTT/Postgres E2E 확인 API. 실제 구현/확장은 디바이스 API 담당 |
| `health_router.py` | `health_router` | `/health` | 로드 밸런서 헬스 체크. `GET /ready` 는 인증 없이 DB 에 `SELECT 1` 을 시간 제한 안에 쳐 보고 200 · 503 을 낸다 |

`api_v1_router.py`가 나머지 router를 include하므로 최종 URL은 다음과 같다.

```text
/api/v1/auth/*
/api/v1/mobile/*
/api/v1/dashboard/*
/api/v1/devices/*
/api/v1/health/*
```

## OAuth Callback Rule

현재 active Auth routing에는 OAuth provider callback route를 두지 않는다.

원칙:

- Apple은 iOS only provider로 다룬다.
- iOS Apple 로그인은 native Sign in with Apple flow에서 받은 authorization code와 raw nonce를 모바일 앱이 `/api/v1/auth/social-login`으로 보낸다.
- Android active provider는 Google/Kakao만 둔다.
- HTML page, meta refresh, script redirect, deep link bridge 같은 browser-facing callback surface는 active API routing에 포함하지 않는다.

## Naming Rules

- Router module filename은 `*_router.py`로 끝낸다.
- APIRouter 인스턴스는 generic `router`가 아니라 명시적인 이름을 쓴다.
- Request/Response DTO는 팀 컨벤션에 따라 inbound 계층의 `dto/` 하위에 두고, `*_request.py`, `*_response.py`로 분리한다.
- URL resource 이름은 복수형을 기본으로 쓴다.
- URL에는 동사를 넣지 않고 리소스/클라이언트 surface를 기준으로 나눈다.

예:

```python
from fastapi import APIRouter

device_router = APIRouter(prefix="/devices", tags=["devices"])
```

## Client Boundaries

API surface는 클라이언트 단위로 분리한다.

| Client | Prefix | 원칙 |
| --- | --- | --- |
| Mobile app | `/api/v1/mobile/*` | 매장 사용자에게 보여도 되는 데이터만 반환한다. Home처럼 화면 단위 aggregate 응답을 허용한다. |
| Web dashboard | `/api/v1/dashboard/*` | Next.js 대시보드가 호출하는 내부 운영/디버깅 API다. 센서 로그, 명령 로그, ACK 상태처럼 더 자세한 데이터를 반환할 수 있다. |
| Device/runtime | `/api/v1/devices/*` | 허브/디바이스 통신 확인, 명령 발행, E2E smoke 용도다. 모바일/대시보드 화면 계약과 섞지 않는다. |
| Auth | `/api/v1/auth/*` | 소셜 login-or-create와 토큰 생명주기를 담당한다. |

비즈니스 로직, domain service, repository는 클라이언트별 router가 공유할 수 있다. 하지만 response DTO와 API endpoint는 클라이언트별로 분리한다.

## Response Envelope

백엔드 API 응답은 `app/common/response.py`의 숫자 status envelope을 source of truth로 한다.

```json
{
  "status": 200,
  "data": {},
  "message": null
}
```

모바일 앱이나 웹 대시보드의 오래된 문서가 `status: "success"` / `error` shape을 쓰더라도, 백엔드 구현은 이 envelope을 기준으로 하고 프론트 문서를 맞춘다.

## Current Implemented Routes

`device_router.py`는 아래 endpoint가 구현되어 있다.

```text
GET  /api/v1/devices/reports
POST /api/v1/devices/hubs/{hub_id}/command
POST /api/v1/devices/hubs/{hub_id}/status
GET  /api/v1/devices/hubs/{hub_id}/commands
POST /api/v1/devices/hubs/{hub_id}/test
```

`auth_router.py`는 아래 endpoint가 구현되어 있다. JSON endpoint의 성공 응답은 공통 envelope `{"status": 200, "data": ..., "message": null}`로 반환한다. 프론트 통합 테스트용 `/dev-token`은 `TEMPIO_ENABLE_DEV_AUTH_TOKEN=true`와 `X-API-Key`가 모두 있어야 동작한다.

```text
POST /api/v1/auth/social-login
POST /api/v1/auth/dev-token
POST /api/v1/auth/join-store
POST /api/v1/auth/refresh
POST /api/v1/auth/logout
GET  /api/v1/auth/me
```

`mobile_router.py`는 아래 endpoint가 구현되어 있으며, 인증은 Auth의 bearer session dependency를 사용한다.

```text
GET  /api/v1/mobile/home
POST /api/v1/mobile/feedback
POST /api/v1/mobile/feedback/{feedback_id}/expand
GET  /api/v1/mobile/recent-events
GET  /api/v1/mobile/settings
PUT  /api/v1/mobile/settings/business-hours
PUT  /api/v1/mobile/settings/temperature-range
GET  /api/v1/mobile/zones
POST /api/v1/mobile/zones/{zone_id}/operation-mode
GET  /api/v1/mobile/zones/{zone_id}/schedule
PATCH /api/v1/mobile/zones/{zone_id}/schedule
GET  /api/v1/mobile/zones/{zone_id}/readings
GET  /api/v1/mobile/zones/{zone_id}/setpoint-history
```

`GET /api/v1/mobile/zones`는 앱이 `zone_id`를 얻는 유일한 경로다 — `POST /mobile/feedback`의
`zone_id`와 `POST /mobile/zones/{zone_id}/operation-mode`의 경로 인자가 여기서 온다. 매장을
경로에 두지 않고 세션이 정한다(대시보드는 `/dashboard/stores/{store_id}/zones`로 갈린다).
같은 유스케이스(`ListZonesUsecase`)를 두 채널이 쓰지만 **응답 모양은 갈린다**: 점주 앱은
`protocol`(IR 프로토콜 이름) 같은 설치·운영자 값을 받지 않고, 존 한 줄도 `zone` 봉투 없이
펴서 내려간다(`MobileZoneListResult`).

그 응답이 싣는 값이 TG-265 로 넷 늘었다. 존 한 줄(`MobileZoneListItemResult`)에 셋이 붙는다.
`temperature_c` 는 구역 대표 온도(℃)로, 그 존에 배정된 에어컨들의 **stale 아닌** 최신 리딩을
산술평균해 소수 첫째 자리에서 반올림한 값이다 — 셀 것이 하나도 없으면 `null` 이고 앱이 그
자리에 `--` 를 그린다. `setpoint_c` 는 지금 도는 시간표 구간이 설정 온도로 돌고 있을 때 그
값(℃), `next_switch_at` 은 그 요일에 올 다음 전환점의 시각(매장 벽시계 KST · 날짜가 안
붙는다)이다. `next_switch_at` 이 `null` 이면 *"그 요일 끝까지 안 바뀜"* 이다. 네 번째는
봉투(`MobileZoneListResult`)에 붙는 `unassigned_aircon_count` — 어느 존에도 안 걸린 매장
에어컨 대수이고, 앱은 0이면 그 줄을 감춘다.

이 넷은 **점주 앱 갈래에만 실린다.** 대시보드 `GET /dashboard/stores/{store_id}/zones` 의 응답
모양은 그대로다 — 채널을 모르는 한 벌(`ZoneListItemResult`·`ZoneListResult`)이 같은 이름의 칸을
들되 네 칸 모두 `exclude=True` 라 직렬화에서 빠지고, 모바일 갈래가 속성으로 읽어 자기 칸에 옮겨
담는다. 존마다 묻는 질의는 없다: 대표 온도와 미배정 대수는 이미 내던 매장 에어컨 스냅샷 한
문장에서 나오고(`list_store_aircon_snapshots` 에 `aircons.zone_id` 한 칼럼이 붙었다), 시간표만
매장 단위 조회 한 번(`ZoneScheduleQueries`)을 새로 낸다.

**시간표 규칙 판(`zone-schedule-rule`, S1~S4)이 이 자리를 셋 더 넓혔다** — 존 한 줄에
`schedule_kind`·`rule`·`rule_status` 가 붙는다(대시보드도 같은 이름의 칸을 들되
`exclude=True` 라 여전히 안 나간다). `schedule_kind` 는 지금 구간의 종류(`SETPOINT`·`OFF`·
`RULE`·`MANUAL`)로 늘 실리고, **`setpoint_c` 가 `null` 인 것은 더 이상 "지금은 냉방을 안 하는
구간" 만 뜻하지 않는다** — `OFF`·`RULE`·`MANUAL` 구간이 모두 `setpoint_c` 를 비운다. 셋을
가르는 것이 `schedule_kind` 다. `RULE` 구간에서 지금 실제로 몇 도로 도는지는 `rule_status` 가 답한다
(`FIRED` 면 걸린 조건과 그 설정값, `IDLE` 이면 직전 결정 유지라 값을 모름, `NO_READING` 이면
센서 부재) — 운영 모드가 `MANUAL` 인 존은 발사기가 건너뛰므로 `rule_status` 가 `null` 이다.
같은 판이 `GET`·`PATCH /mobile/zones/{zone_id}/schedule` 의 전환점(`ZoneScheduleEntryResult`)
에도 `kind`·`rule` 을 더하고, `POST /mobile/feedback` 의 `outcome` 에 `RULE_RUN` 을 더한다
(`RULE` 구간에서 누르면 접수만 하고 조정하지 않는다 — `create_feedback_usecase` 참조).
스키마·판정 규칙의 정본은 팀 메모리 `desk/euns/greengorae/시간표 규칙 스키마·API.md` 다.

**`MANUAL` 은 자동제어를 멈춘 구간이다.** 그 구간에는 서버가 끄기도 온도도 쏘지 않는다 —
구간이 시작될 때도 쏘지 않아 에어컨은 직전 상태 그대로 남고, 구간이 끝나면 다음 전환점의
값이 다음 틱에 나간다. 존 한 줄에서 그 구간은 `schedule_kind` 가 `"MANUAL"` 이고
`setpoint_c`·`rule`·`rule_status` 가 `null` 이다. **`operation_mode` 는 그대로다** — 철자가
같은 값(`MANUAL`)을 쓰지만 서로 다른 칸이라, 사장님이 수동을 걸어 두지 않았으면 그 구간에도
`operation_mode.mode` 는 `"AUTO"` 로 나간다. 그 구간의 `POST /mobile/feedback` 은 접수증이
아니라 **409 `ZONE_SCHEDULE_MANUAL_RUN`** 이다(`comfort_feedback` 도 시간표도 안 남는다 —
`outcome` 어휘는 `APPLIED`·`OFF_RUN`·`RULE_RUN` 셋 그대로다). 온도 구간에서 누른 조정은
뒤따르는 `MANUAL` 전환점에서 멈춘다: `outcome` 은 `APPLIED`, `effective_until` 은 그 전환점의
시각이고 `interrupted_by_off_run`·`stopped_by_rule` 은 `false` 다.

**시간표 편집(`PATCH .../schedule` 의 `ops[]`)은 `kind` 로 종류를 말한다**(모바일·대시보드 같은
모양). 값은 응답 `entries[].kind` 와 같은 넷이고 `CREATE`·`UPDATE` 에 싣는다.

| `kind` | `setpoint_c` | `rule` |
|---|---|---|
| `"SETPOINT"` | 필수 | 없음 또는 `null` |
| `"OFF"` | 없음 또는 `null` | 없음 또는 `null` |
| `"RULE"` | 없음 또는 `null` | 필수 |
| `"MANUAL"` | 없음 또는 `null` | 없음 또는 `null` |

`kind` 를 생략하거나 `null` 로 보내면 값 모양에서 정한다(온도가 있으면 `SETPOINT`, 규칙이
있으면 `RULE`, 둘 다 없으면 `OFF`) — `kind` 를 모르는 앱 빌드가 보내는 요청이 그 모양이다.
이 추론은 세 종류로 고정이고 **`MANUAL` 은 추론되지 않는다.** 거절은 다음과 같다.

| 조건 | 응답 |
|---|---|
| `kind` 와 값이 어긋남 · `DELETE` 에 `kind` 를 실음 | 400 `ZONE_SCHEDULE_OP_SHAPE_INVALID` |
| 모르는 `kind` 문자열 | 422 |
| `kind` 없는 `UPDATE` 가, 저장된 종류가 값 모양에서 추론할 수 없는 종류(`MANUAL`)인 전환점을 가리킴 | 409 `ZONE_SCHEDULE_KIND_REQUIRED` — 그 전환점은 그대로 남고 같은 요청의 다른 편집도 되감긴다. 받으면 `OFF` 로 바뀌어 그 시간대에 끄기 명령이 나간다 |

`kind` 없는 `DELETE` 는 `MANUAL` 전환점도 지운다. 요일마다 있는 `00:00` 전환점은 지울 수 없으므로,
자정을 넘기는 중지는 다음 요일의 `00:00` 을 `UPDATE` 로 `MANUAL` 로 바꿔 만든다.

존 한 줄에는 **다음 구간이 무엇인지**도 둘 더 실린다 — `next_schedule_kind` 와
`next_setpoint_c`. 홈 「다음 예정」("15:00 에 23도로 바뀔 예정")의 재료이고, `next_switch_at`
에 서는 전환점의 종류와 설정 온도다(지금 구간의 `schedule_kind`·`setpoint_c` 와 짝).

| `next_switch_at` 의 전환점 | `next_schedule_kind` | `next_setpoint_c` |
|---|---|---|
| 설정 온도 | `"SETPOINT"` | 그 온도(℃) |
| 꺼짐 | `"OFF"` | `null` |
| 규칙 | `"RULE"` | `null` — 조건에 따라 도는 구간이라 온도를 미리 말할 수 없다. 앱은 "조건 운전" 으로 그린다 |
| 자동제어 중지 | `"MANUAL"` | `null` — 그 시각부터 서버가 아무것도 쏘지 않는다. 지금 구간도 `MANUAL` 이면 `next_switch_at` 이 지나도 중지가 이어진다 |
| 없음(`next_switch_at` 이 `null`) | `null` | `null` |

`next_switch_at` 과 같은 기준이라 자정을 넘지 않는다 — 그 요일에 남은 전환점이 없으면 셋 다
`null` 이다. 따로 묻지 않고 `next_switch_at` 을 찾던 매장 단위 조회가 두 칼럼을 더 읽는다(질의 수
그대로). 대시보드 `ZoneListItemResult` 도 같은 이름의 칸을 들지만 `exclude=True` 라 안 나간다.

통계 탭 그래프의 재료로 존 창구 둘이 TG-265 로 더 열렸다(`GET .../readings` ·
`GET .../setpoint-history`). 둘은 창을 같은 철자로 받는다 — `from`·`to` 가 오프셋 붙은 ISO
시각이고, 끝이 시작보다 뒤여야 한다(뒤집혔거나 길이가 0이면 둘 다 같은 400
`MOBILE_READING_WINDOW_INVALID` 다 — 사람이 할 다음 행동이 같아서 이름을 하나 더 만들지
않았다). `zone_id` 는 경로에서, 매장은 세션에서 온다 — 다른 매장의 존을 물으면 404 다.

`GET /api/v1/mobile/zones/{zone_id}/readings` 는 **곡선의 재료**다. 그 존에 배정된
에어컨들이 잰 값을 `interval` 눈금(`30m`·`1h`·`3h`·`1d` 넷으로 닫힌 집합 · 그 밖의 값은 422)
으로 접어 표본 배열로 낸다. 온도와 습도가 한 응답에 함께 실리는 것은 통계 탭에서 둘이 칩
하나로 즉시 전환되고 같은 창·같은 눈금을 쓰기 때문이다(앱·서버 합의 2026-09-14). 잰 값이
없는 눈금도 두 칸이 빈 표본으로 자리를 지킨다 — 빼면 화면이 시간축을 표본 차례로 세우다
눈금을 밀어 버린다. **창 상한은 표본 수로 건다**: 한 응답에 1000 표본까지이고 넘으면 400
(`MOBILE_READING_WINDOW_TOO_WIDE`)이다. 눈금별 창 넓이로 환산하면 30분이 약 20일, 1시간이
약 41일, 3시간이 넉 달 남짓, 하루가 두 해를 넘는다. `1d` 는 화면이 한 달을 그리는 자리다 —
눈금의 경계는 창 시작(`from`)이 정하므로 그 값을 매장 벽시계의 자정으로 주면 하루가 자정에서 갈린다.

`GET /api/v1/mobile/zones/{zone_id}/setpoint-history` 는 그 곡선 위에 겹치는 **계단
오버레이의 재료**다. 시간표(`zone_schedules`)를 창 안의 실제 시각으로 펼쳐
`(at, setpoint_c)` 전환점 목록을 내고, `setpoint_c` 가 `null` 인 칸은 끄기다. 첫 칸의 시각은
언제나 창의 시작이다 — 그 순간을 지배하던 값을 안 실으면 화면이 창 왼쪽 끝을 못 그린다.
시각은 매장 벽시계(KST)라 오프셋 `+09:00` 을 달고 나간다. 눈금는 안 받는다: 계단은
전환점이 있는 자리에만 서므로 접을 눈금이 없다. **창 상한은 이틀이고 넘으면 400**
(`MOBILE_SETPOINT_HISTORY_WINDOW_TOO_WIDE`) — 그 상한이 *"넓은 창에서는 계단을 안 그린다"*
를 강제하는 자리다(30일치 계단은 폰 화면에서 서로 붙어 선 하나가 된다). 재료는 시간표
하나이고 이력 표(`zone_schedule_changes`)를 안 섞는다: 「1도 내리기」 같은 피드백 조정도
시간표에 전환점으로 서므로 시간표가 그 조정을 이미 안다. 출처가 둘이면 갈릴 때 무엇이
맞는지 답할 자리가 없다.

`dashboard_router.py`는 아래 endpoint가 구현되어 있으며, FastAPI에서 Supabase bearer token과 `members.is_platform_admin`을 검증한다. `POST /api/v1/dashboard/stores/{store_id}/commands`는 `dashboard_ac_control_requests`와 `device_commands`에 기록하고 MQTT `IR_SEND`를 발행한다. `GET /api/v1/dashboard/stores/{store_id}/savings-estimate`는 ACK 된 `device_commands`와 `control_decisions.reasoning.avoided_runtime_min` 기준으로 추정한다.

Dashboard routes:

```text
GET  /api/v1/dashboard/stores
POST /api/v1/dashboard/stores
GET  /api/v1/dashboard/stores/{store_id}
POST /api/v1/dashboard/stores/{store_id}/invitations
DELETE /api/v1/dashboard/stores/{store_id}/invitations
GET  /api/v1/dashboard/stores/{store_id}/readings
GET  /api/v1/dashboard/stores/{store_id}/commands
POST /api/v1/dashboard/stores/{store_id}/commands
GET  /api/v1/dashboard/stores/{store_id}/savings-estimate
POST /api/v1/dashboard/stores/{store_id}/work-orders
GET  /api/v1/dashboard/work-orders
GET  /api/v1/dashboard/work-orders/{work_order_id}
POST /api/v1/dashboard/work-orders/{work_order_id}/complete
POST /api/v1/dashboard/work-orders/{work_order_id}/cancel
POST /api/v1/dashboard/stores/{store_id}/hubs/{hub_id}/nodes
DELETE /api/v1/dashboard/stores/{store_id}/hubs/{hub_id}/nodes/{node_id}
POST /api/v1/dashboard/stores/{store_id}/hubs/{hub_id}/whitelist/sync
GET  /api/v1/dashboard/stores/{store_id}/hubs/{hub_id}/whitelist
```

허브 BLE 화이트리스트(노드 선배치, TG-265 이후 슬라이스): 관리자가 대장의 노드를 허브 밑에
배치하면 서버가 그 허브의 활성 노드 MAC 목록을 계산해 MQTT 로 발행한다. 상세 요청/응답·
에러 코드는 `docs/api/dashboard-api.md`의 "허브 BLE 화이트리스트" 절, 설계 정본은 팀 메모리
`desk/euns/greengorae/허브 화이트리스트 설계.md` 를 본다.

설치 작업(work order, TG-192): 설치 SOP 2단계에서 운영이 생성(설치기사 자유텍스트 +
장치 묶음 스냅샷), 3단계에서 수동 "완료" 처리. complete는 매장 `ONBOARDING→ACTIVE`
전환까지 단일 트랜잭션(이미 ACTIVE면 멱등, INACTIVE/ARCHIVED는 승격 생략). 설계는
`docs/superpowers/specs/2026-07-06-tg192-work-order-design.md` 참조.
