# Mobile API Task Plan

작성일: 2026-06-07
상태: Mobile backend 구현 태스크 기준 문서

## 목적

이 문서는 `/api/v1/mobile/*` 구현 태스크가 해야 할 일과 완료 기준을 정한다.

상세 API 계약은 `docs/api/mobile-api-implementation-plan.md`를 따른다. 이 문서는 구현 순서, 태스크 경계, 다른 auth/dashboard 태스크와의 충돌 방지 기준을 담당한다.

## 태스크 경계

Mobile 태스크는 매장 사용자용 모바일 앱 API만 구현한다.

Mobile 태스크에서 할 수 있는 일:

- `app/core/adapters/inbound/mobile_router.py`
- `app/core/adapters/inbound/dto/mobile_request.py`
- `app/core/adapters/inbound/dto/mobile_response.py`
- `app/core/application/mobile/`
- mobile usecase가 필요로 하는 repository port method
- mobile endpoint 테스트
- mobile API 문서

Mobile 태스크에서 침범하지 않는 일:

- auth token 발급/검증 구현
- OAuth provider 검증 구현
- dashboard router/usecase 구현
- dashboard용 DB projection 구현
- device/MQTT protocol 구현
- 다른 태스크가 맡은 migration 임의 추가
- mobile 구현만을 위해 auth/dashboard 파일에 임시 mock 비즈니스 로직 추가

다른 태스크 산출물이 아직 없으면 mobile 태스크는 그 영역을 만들지 않는다. 필요한 dependency가 없으면 다음 중 하나로 처리한다.

1. 이미 합의된 port/interface가 있으면 그 interface까지만 사용한다.
2. interface도 없으면 문서와 테스트에 dependency를 명시하고 해당 구현은 대기한다.
3. 임시로 auth/dashboard/device 구현을 만들지 않는다.

예:

- Auth가 아직 완성되지 않았으면 mobile은 `CurrentSession(member_id, store_id, store_role)` 계약만 사용한다.
- Dashboard 설정 변경 이력 저장소가 없으면 mobile recent-events가 dashboard event table을 만들지 않는다.
- Device ACK 저장 구조가 없으면 mobile은 `device_commands` 계약까지만 사용하고 MQTT 구현을 만들지 않는다.

## 공통 완료 기준

모든 태스크는 아래 순서를 지킨다.

1. 기능 분석
2. edge/basic test 작성
3. RED 확인
4. 구현
5. GREEN 검증

공통 테스트 기준:

- usecase 단위 테스트는 fake repository로 검증한다.
- router 테스트는 FastAPI dependency override로 검증한다.
- 성공 응답은 `{"status": 200, "data": ..., "message": null}` envelope을 검증한다.
- mobile API는 raw command id, raw ACK, 내부 reasoning, source_type/source_id를 노출하지 않는지 검증한다.

검증 명령:

```bash
PYTHONPATH=. uv run --with pytest --with httpx2 python -m pytest -q
uv run python -m compileall -q app migrations scripts
```

## Task 1. Business Hours Update

Endpoint:

```text
PUT /api/v1/mobile/settings/business-hours
```

목표:

- 모바일 설정에서 요일별 영업시간, 휴무일, 특정일 예외를 저장한다.
- 저장 위치는 `stores.business_hours` JSONB다.
- 저장 성공 message는 `다음 자동제어 판단부터 반영됩니다`다.

Scope:

- `weekly`는 `mon..sun` 7개 요일을 모두 요구한다.
- 휴무일은 `null`로 normalize한다.
- 24시간 운영은 `00:00~24:00`만 지원한다.
- 자정 넘김 영업시간은 MVP에서 막는다.
- `overrides`는 특정일 휴무/특별 영업시간으로 MVP에 포함한다.

완료 기준:

- 정상 weekly + overrides 저장 테스트가 통과한다.
- 누락 요일, 추가 요일, 잘못된 시간, `open: "24:00"`, 자정 넘김, 중복 override date가 실패한다.
- 응답은 normalized `business_hours`를 반환한다.
- 다른 설정 section인 temperature range 값을 바꾸지 않는다.

Dependency:

- Auth 태스크가 제공하는 `CurrentSession`만 사용한다.
- business-hours 변경 이력 event table은 만들지 않는다.

## Task 2. Recent Events

Endpoint:

```text
GET /api/v1/mobile/recent-events
```

목표:

- 매장 사용자가 이해할 수 있는 최근 반영/적용/설정 변경 목록을 반환한다.

Scope:

- source는 `comfort_feedback`, `device_commands`, 목표 온도 설정 변경 event다.
- `control_decisions`는 직접 노출하지 않는다.
- 더워요/추워요/중지 요청은 "요청 반영"으로 보여준다.
- 자동제어 적용은 어떤 설정을 몇 도로 넣었는지 보여준다.
- 목표 온도 변경은 몇 도로 설정했는지 보여준다.
- 내부 MQTT 상태 `PENDING`, `SENT`, `EXPIRED`는 앱에 노출하지 않는다.
- pagination은 `limit` 기본 20, 최대 50, `next_cursor` 방식이다.

완료 기준:

- feedback event가 `reflected` 상태로 projection된다.
- ACK 된 IR command가 `applied` 상태로 projection되고 설정 온도를 포함한다.
- 목표 온도 변경 event가 `configured` 상태로 projection되고 실제 설정값을 포함한다.
- `control_decisions`, raw ACK, raw command id, source_type/source_id는 response에 없다.
- cursor pagination과 stable sort가 테스트된다.

Dependency:

- 목표 온도 변경 이력 저장소가 없으면 해당 source 구현은 대기한다.
- mobile 태스크가 새 event table/migration을 임의로 만들지 않는다.
- device/MQTT 태스크가 없으면 `device_commands` 저장 계약까지만 사용한다.

## Task 3. Home

Endpoint:

```text
GET /api/v1/mobile/home
```

목표:

- 모바일 Home 첫 화면에 필요한 현재 매장 상태를 한 번에 반환한다.

Response groups:

- `store`: 매장 id/name
- `automation`: 자동제어 상태
- `sensor_status`: 최신 온도/습도/마지막 센서 시각
- `freshness`: 센서 데이터 신선도
- `comfort`: 목표 온도 범위 기준 쾌적 상태
- `control`: 마지막 자동제어 적용 시각
- `savings_estimate`: 절감 추정
- `quick_alert`: 가장 중요한 Home 알림 하나
- `server_time`: 서버 기준 시각

Scope:

- Home 센서는 온도와 습도만 반환한다.
- `summary` object는 쓰지 않는다.
- `automation.status`는 `running`, `paused`, `inactive`, `unknown`만 사용한다.
- `paused`는 자동제어 중지 요청이 반영됐다는 뜻이다.
- `comfort.status`는 최신 실내 온도와 active policy 목표 온도 범위로 계산한다.
- `freshness.status`는 `fresh`, `delayed`, `stale`, `no_data`만 사용한다.
- `offline`은 앱 네트워크 상태라 API 응답값으로 쓰지 않는다.
- `quick_alert`는 하나만 반환한다.

완료 기준:

- fresh sensor + active policy이면 `running`, `fresh`, `comfortable`을 반환한다.
- 센서가 없으면 `no_data`와 quick alert를 반환한다.
- 15분 초과 센서는 `stale`과 quick alert를 반환한다.
- 온도가 max보다 높으면 `comfort.status = warm`이다.
- 온도가 min보다 낮으면 `comfort.status = cold`다.
- pause가 반영됐으면 `automation.status = paused`다.
- `control.last_applied_at`은 최신 ACK command 시각이다.
- 절감 근거가 부족하면 `estimated_kwh = null`, `confidence = "insufficient_data"`, `is_metered = false`다.
- 여러 alert 후보가 있으면 우선순위가 가장 높은 하나만 반환한다.

Dependency:

- Auth 태스크가 제공하는 `CurrentSession`만 사용한다.
- 제어 엔진의 영구 pause 상태 저장소가 없으면 `comfort_feedback`의 pause 반영 상태까지만 사용한다.
- 절감 추정 근거 데이터가 없으면 숫자를 만들지 않고 `insufficient_data`로 반환한다.
