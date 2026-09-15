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
| `device_router.py` | `device_router` | `/devices` | 허브/디바이스 확인, 명령, MQTT/Postgres E2E 확인 API. 실제 구현/확장은 은수 담당 |

`api_v1_router.py`가 나머지 router를 include하므로 최종 URL은 다음과 같다.

```text
/api/v1/auth/*
/api/v1/mobile/*
/api/v1/dashboard/*
/api/v1/devices/*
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
```

`GET /api/v1/mobile/zones`는 앱이 `zone_id`를 얻는 유일한 경로다 — `POST /mobile/feedback`의
`zone_id`와 `POST /mobile/zones/{zone_id}/operation-mode`의 경로 인자가 여기서 온다. 매장을
경로에 두지 않고 세션이 정한다(대시보드는 `/dashboard/stores/{store_id}/zones`로 갈린다).
같은 유스케이스(`ListZonesUsecase`)를 두 채널이 쓰지만 **응답 모양은 갈린다**: 점주 앱은
`protocol`(IR 프로토콜 이름) 같은 설치·운영자 값을 받지 않고, 존 한 줄도 `zone` 봉투 없이
펴서 내려간다(`MobileZoneListResult`).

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
```

설치 작업(work order, TG-192): 설치 SOP 2단계에서 운영이 생성(설치기사 자유텍스트 +
장치 묶음 스냅샷), 3단계에서 수동 "완료" 처리. complete는 매장 `ONBOARDING→ACTIVE`
전환까지 단일 트랜잭션(이미 ACTIVE면 멱등, INACTIVE/ARCHIVED는 승격 생략). 설계는
`docs/superpowers/specs/2026-07-06-tg192-work-order-design.md` 참조.
