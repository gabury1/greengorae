# Dashboard API 설계

Next.js 대시보드가 사용하는 REST API 정의.
인증: Supabase Auth (JWT) → 미들웨어에서 member_id 추출. (현재 미구현 — 인증 없이 전체 접근)
prefix: `/api/v1/dashboard`
응답 포맷: `{status, data, message}`

대시보드 사용자: 매장 사장(본인 매장만) + 플랫폼 관리자(전체 매장).
인증 붙이면 `is_platform_admin` 여부로 분기. 현재는 관리자 모드(전체 반환).

---

## 공통 규약

### 응답 포맷

모든 응답은 아래 envelope을 따른다.

성공:
```json
{
  "status": 200,
  "data": { ... },
  "message": "OK"
}
```

에러:
```json
{
  "status": 404,
  "data": null,
  "message": "매장을 찾을 수 없습니다"
}
```

주요 에러 코드:
| status | 의미 |
|--------|------|
| 400 | 잘못된 요청 (validation 실패) |
| 401 | 인증 실패 (JWT 없음/만료) |
| 403 | 권한 없음 (해당 매장 멤버가 아님) |
| 404 | 리소스 없음 |
| 409 | 충돌 (중복 MAC 등) |

### 페이지네이션

현재 미구현. 매장·디바이스 수가 적어 불필요. 이력성 데이터(commands 등)는 준형 기존 endpoint에서 커서 지원.

---

## 1. 매장 (Stores)

| Method | Path | 설명 |
|--------|------|------|
| GET | `/dashboard/stores` | 매장 목록 (관리자: 전체, 사장: 본인 매장) |
| POST | `/dashboard/stores` | 매장 생성. 요청 시 owner 연결 키를 함께 발급 |
| GET | `/dashboard/stores/{store_id}` | 매장 상세 |
| POST | `/dashboard/stores/{store_id}/invitations` | 사장님 앱 연결용 owner 연결 키 발급 |
| DELETE | `/dashboard/stores/{store_id}/invitations` | 현재 미사용 owner 연결 키 폐기 |

### GET /dashboard/stores
```json
{
  "status": 200,
  "data": [
    {
      "id": "uuid",
      "name": "카페 서늘",
      "region": "서울 강남구",
      "store_type": "CAFE",
      "status": "ACTIVE",
      "aircon_count": 3,
      "hub_count": 1,
      "node_count": 4
    }
  ],
  "message": "OK"
}
```

### GET /dashboard/stores/{store_id}
```json
{
  "status": 200,
  "data": {
    "id": "uuid",
    "name": "카페 서늘",
    "address": "서울시 강남구 역삼동 123-45",
    "region": "서울 강남구",
    "store_type": "CAFE",
    "status": "ACTIVE",
    "owner": {
      "member_id": "uuid",
      "name": "김사장",
      "email": "owner@example.com",
      "phone": "010-0000-0000"
    },
    "owners": [
      {
        "member_id": "uuid",
        "name": "김사장",
        "email": "owner@example.com",
        "phone": "010-0000-0000"
      }
    ],
    "floor_area_m2": 66.0,
    "aircon_count": 3,
    "business_hours": {
      "weekly": {
        "mon": { "open": "09:00", "close": "22:00" },
        "tue": { "open": "09:00", "close": "22:00" },
        "wed": { "open": "09:00", "close": "22:00" },
        "thu": { "open": "09:00", "close": "22:00" },
        "fri": { "open": "09:00", "close": "22:00" },
        "sat": { "open": "10:00", "close": "20:00" },
        "sun": null
      },
      "overrides": []
    }
  },
  "message": "OK"
}
```

### POST /dashboard/stores

Request:
```json
{
  "name": "카페 서늘",
  "store_type": "CAFE",
  "address": "서울시 강남구",
  "issue_owner_invitation": true
}
```

- `issue_owner_invitation` 기본값은 `false`다.
- `true`이면 매장 생성 후 같은 응답에 owner 연결 키를 한 번만 포함한다.
- 매장 생성 시 기본 store-level `control_policies`도 함께 생성한다: `aircon_id=null`, `status=ACTIVE`, 목표 온도 24~26°C, 기본 목표 25°C. 이 row는 모바일 목표 온도 설정과 알고리즘 정책 조회의 기본값이다.

Response (`201`, `issue_owner_invitation=false`):
```json
{
  "status": 200,
  "data": {
    "id": "uuid",
    "name": "카페 서늘"
  },
  "message": null
}
```

Response (`201`, `issue_owner_invitation=true`):
```json
{
  "status": 200,
  "data": {
    "id": "uuid",
    "name": "카페 서늘",
    "owner_invitation": {
      "store_id": "uuid",
      "connection_key": "ABCDEFGH",
      "invite_role": "owner",
      "expires_at": "2026-07-15T05:00:00Z"
    }
  },
  "message": null
}
```

### POST /dashboard/stores/{store_id}/invitations

사장님 앱에서 입력할 owner 연결 키를 발급한다.

- 키 길이: 8자
- 문자셋: 헷갈리는 문자를 뺀 대문자/숫자
- 만료: 발급 시점 기준 7일
- DB에는 평문을 저장하지 않고 HMAC `code_hash`만 저장한다.
- 같은 매장 owner 키는 30초 쿨다운이 있다.
- 새 키 발급 시 기존 미사용 owner 키는 폐기된다.
- 기존 active owner가 있어도 발급 가능하다. 새 사용자가 키를 사용하면 기존 owner는 유지되고, 새 사용자도 owner로 추가된다.

Response:
```json
{
  "status": 200,
  "data": {
    "store_id": "uuid",
    "connection_key": "ABCDEFGH",
    "invite_role": "owner",
    "expires_at": "2026-07-15T05:00:00Z"
  },
  "message": null
}
```

### DELETE /dashboard/stores/{store_id}/invitations

현재 미사용·미폐기·미만료 owner 연결 키를 폐기한다. 물리 삭제가 아니라
`revoked_at`을 기록한다. 이미 폐기됐거나 만료된 키만 있으면 성공하면서
`revoked_count`는 `0`이다.

Response:
```json
{
  "status": 200,
  "data": {
    "store_id": "uuid",
    "invite_role": "owner",
    "revoked_count": 1
  },
  "message": null
}
```

---

## 2. 디바이스 (Devices)

| Method | Path | 설명 |
|--------|------|------|
| GET | `/dashboard/stores/{store_id}/aircons` | 에어컨 목록 |
| POST | `/dashboard/stores/{store_id}/aircons` | 에어컨 등록 |
| GET | `/dashboard/stores/{store_id}/aircons/{aircon_id}` | 에어컨 상세 (연결된 노드 포함) |
| PATCH | `/dashboard/stores/{store_id}/aircons/{aircon_id}` | 에어컨 필드 수정 (name/brand/model/install_location 부분수정) |
| PATCH | `/dashboard/stores/{store_id}/aircons/{aircon_id}/nodes` | 에어컨에 노드 페어링 (센서+IR) |
| DELETE | `/dashboard/stores/{store_id}/aircons/{aircon_id}` | 에어컨 삭제 (노드 해제 후 hard delete) |
| DELETE | `/dashboard/stores/{store_id}/aircons/{aircon_id}/nodes/{node_id}` | 노드 페어링 해제 |
| GET | `/dashboard/stores/{store_id}/hubs` | 허브 목록 |
| POST | `/dashboard/stores/{store_id}/hubs` | 허브 등록 (미등록 허브를 매장에 배정) |
| GET | `/dashboard/stores/{store_id}/hubs/{hub_id}` | 허브 상세 (연결된 노드 포함) |
| DELETE | `/dashboard/stores/{store_id}/hubs/{hub_id}` | 허브 삭제 (매장에서 제거, 미등록 상태로) |
| GET | `/dashboard/stores/{store_id}/nodes/unassigned` | 미배정 노드 목록 (해당 매장 허브 소속) |
| GET | `/dashboard/hubs/unregistered` | 매장 미등록 허브 목록 |

### GET /dashboard/stores/{store_id}/aircons
```json
{
  "status": 200,
  "data": [
    {
      "id": "uuid",
      "name": "홀 에어컨",
      "brand": "WINIA",
      "protocol": "TCL112AC",
      "rated_kw": 2.5,
      "status": "ACTIVE",
      "sensor_node": { "id": "uuid", "mac_address": "AA:BB:CC:DD:EE:01", "status": "ONLINE", "last_seen_at": "..." },
      "ir_node": { "id": "uuid", "mac_address": "AA:BB:CC:DD:EE:02", "status": "ONLINE", "last_seen_at": "..." }
    }
  ],
  "message": "OK"
}
```

### POST /dashboard/stores/{store_id}/aircons
매장에 에어컨 등록. 등록 후 노드 페어링은 별도 API로 처리.

Request:
```json
{
  "name": "홀 에어컨",
  "brand": "WINIA",
  "protocol": "TCL112AC",
  "rated_kw": 2.5,
  "model": "PBV-18GHH",
  "install_location": "1층 홀"
}
```
- `rated_kw`: 필수
- `model`: nullable
- `install_location`: nullable

Response (`201`):
```json
{
  "status": 201,
  "data": {
    "id": "uuid",
    "name": "홀 에어컨",
    "brand": "WINIA",
    "protocol": "TCL112AC",
    "rated_kw": 2.5,
    "model": "PBV-18GHH",
    "install_location": "1층 홀",
    "status": "ACTIVE",
    "sensor_node": null,
    "ir_node": null
  },
  "message": "OK"
}
```

### GET /dashboard/stores/{store_id}/aircons/{aircon_id}
에어컨 상세 정보 + 연결된 센서노드/IR노드 정보.
```json
{
  "status": 200,
  "data": {
    "id": "uuid",
    "name": "홀 에어컨",
    "brand": "WINIA",
    "protocol": "TCL112AC",
    "rated_kw": 2.5,
    "model": "PBV-18GHH",
    "install_location": "1층 홀",
    "status": "ACTIVE",
    "sensor_node": {
      "id": "uuid",
      "mac_address": "AA:BB:CC:DD:EE:01",
      "status": "ONLINE",
      "last_seen_at": "2026-06-07T14:35:00+09:00"
    },
    "ir_node": {
      "id": "uuid",
      "mac_address": "AA:BB:CC:DD:EE:02",
      "status": "ONLINE",
      "last_seen_at": "2026-06-07T14:35:00+09:00"
    }
  },
  "message": "OK"
}
```

### PATCH /dashboard/stores/{store_id}/aircons/{aircon_id}
에어컨 필드 부분 수정 (TG-197). 제공한 필드만 갱신하고 나머지는 보존한다.

Request (모든 필드 optional, **최소 1개는 있어야 함**):
```json
{
  "name": "홀 에어컨",
  "brand": "WINIA",
  "model": "PBV-18GHH",
  "install_location": "1층 홀"
}
```
- `name` / `brand`: 값을 비울 수 없음(null·빈문자열·공백만 → `422`). 앞뒤 공백 strip, 최대 100자, 제어문자 금지(로그 인젝션 차단).
- `model` / `install_location`: clear 가능. `null` 또는 빈문자열·공백만 보내면 명시적으로 `NULL`로 저장. strip, 최대 200자.
- 스키마에 없는 필드(예: `rated_kw`, `protocol`)를 섞으면 `422` (`extra=forbid`).

Response (`200`) — 수정된 에어컨 전체(생성 응답과 동일한 `AirconResponse` 계약):
```json
{
  "status": 200,
  "data": {
    "id": "uuid",
    "store_id": "uuid",
    "name": "홀 에어컨",
    "brand": "WINIA",
    "protocol": "TCL112AC",
    "model": "PBV-18GHH",
    "rated_kw": "2.50",
    "install_location": "1층 홀",
    "status": "ACTIVE",
    "created_at": "2026-06-10T09:54:34.408093Z",
    "updated_at": "2026-07-06T13:24:47.000000Z"
  },
  "message": null
}
```

에러:
| status | 조건 |
|--------|------|
| 404 | 매장 없음 or 에어컨 없음 (타 매장 에어컨 접근 포함 — UPDATE가 `store_id`까지 스코프해 원자적으로 차단) |
| 409 | 같은 매장에 이미 존재하는 이름으로 변경 시도 (`DASHBOARD_AIRCON_NAME_TAKEN`) |
| 422 | 검증 실패(빈 필드 없음·name/brand 비우기·길이초과·제어문자·미허용 필드) |

### DELETE /dashboard/stores/{store_id}/aircons/{aircon_id}
에어컨 삭제. 연결된 노드가 있으면 전부 `aircon_id = NULL` 처리 후 에어컨 레코드 hard delete.

Response:
```json
{
  "status": 200,
  "data": { "aircon_id": "uuid", "unpaired_nodes": 2 },
  "message": "OK"
}
```

에러:
| status | 조건 |
|--------|------|
| 404 | 매장 없음 or 에어컨 없음 |

### PATCH /dashboard/stores/{store_id}/aircons/{aircon_id}/nodes
에어컨에 노드를 페어링. 에어컨 1대 = 센서노드 1개 + IR노드 1개.
- node_id(UUID)로 노드를 식별 (미배정 노드 목록에서 선택)
- 같은 타입 노드가 이미 페어링돼 있으면 기존 것을 해제하고 새 것으로 교체
- 이미 **다른 에어컨**에 배정된 노드면 → 409 (먼저 해제 필요)
- 배열로 여러 노드를 한 번에 페어링 가능

Request:
```json
{
  "nodes": [
    { "node_type": "SENSOR_NODE", "node_id": "uuid" },
    { "node_type": "IR_NODE", "node_id": "uuid" }
  ]
}
```

Response:
```json
{
  "status": 200,
  "data": {
    "aircon_id": "uuid",
    "aircon_name": "홀 에어컨",
    "sensor_node": { "id": "uuid", "mac_address": "AA:BB:CC:DD:EE:01", "status": "ONLINE" },
    "ir_node": { "id": "uuid", "mac_address": "AA:BB:CC:DD:EE:02", "status": "ONLINE" }
  },
  "message": "OK"
}
```

### DELETE /dashboard/stores/{store_id}/aircons/{aircon_id}/nodes/{node_id}
노드 페어링 해제. `nodes.aircon_id = NULL`로 전환. 해당 에어컨에 배정된 노드가 아니면 404.

Response:
```json
{
  "status": 200,
  "data": { "aircon_id": "uuid", "node_id": "uuid" },
  "message": "OK"
}
```

### GET /dashboard/stores/{store_id}/hubs
```json
{
  "status": 200,
  "data": [
    {
      "id": "uuid",
      "name": "매장 허브 1",
      "mac_address": "AA:BB:CC:DD:EE:00",
      "status": "ONLINE",
      "node_count": 4,
      "last_seen_at": "2026-06-07T14:35:00+09:00"
    }
  ],
  "message": "OK"
}
```

### POST /dashboard/stores/{store_id}/hubs
미등록 허브(store_id = NULL)를 매장에 배정. `GET /dashboard/hubs/unregistered`로 조회한 허브의 MAC 주소를 보낸다.
- 해당 MAC이 unregistered 목록에 없으면 → 404
- 이미 다른 매장에 등록된 MAC이면 → 409

Request:
```json
{
  "name": "매장 허브 1",
  "mac_address": "AA:BB:CC:DD:EE:00"
}
```

Response (`201`):
```json
{
  "status": 201,
  "data": {
    "id": "uuid",
    "name": "매장 허브 1",
    "mac_address": "AA:BB:CC:DD:EE:00",
    "status": "ONLINE",
    "nodes": []
  },
  "message": "OK"
}
```

### GET /dashboard/stores/{store_id}/hubs/{hub_id}
허브 상세 + 연결된 노드 목록.
```json
{
  "status": 200,
  "data": {
    "id": "uuid",
    "name": "매장 허브 1",
    "mac_address": "AA:BB:CC:DD:EE:00",
    "status": "ONLINE",
    "last_seen_at": "2026-06-07T14:35:00+09:00",
    "nodes": [
      {
        "id": "uuid",
        "mac_address": "AA:BB:CC:DD:EE:01",
        "node_type": "SENSOR_NODE",
        "status": "ONLINE",
        "aircon_name": "홀 에어컨",
        "last_seen_at": "2026-06-07T14:35:00+09:00"
      }
    ]
  },
  "message": "OK"
}
```

### DELETE /dashboard/stores/{store_id}/hubs/{hub_id}
허브를 매장에서 제거. `hubs.store_id = NULL`로 되돌려 미등록 상태로 전환. 허브 소속 노드들의 에어컨 페어링도 전부 해제 (`aircon_id = NULL`).

Response:
```json
{
  "status": 200,
  "data": { "hub_id": "uuid", "store_id": "uuid", "unpaired_nodes": 3 },
  "message": "OK"
}
```

에러:
| status | 조건 |
|--------|------|
| 404 | 매장 없음 or 허브 없음 |

### GET /dashboard/hubs/unregistered
서버에 접속했지만 아직 매장에 등록되지 않은 허브 목록. 매장 허브 등록 UI에서 선택지로 사용.
```json
{
  "status": 200,
  "data": [
    {
      "id": "uuid",
      "mac_address": "AA:BB:CC:DD:EE:00",
      "status": "ONLINE",
      "created_at": "2026-06-07T10:00:00+09:00",
      "last_seen_at": "2026-06-07T14:35:00+09:00"
    }
  ],
  "message": "OK"
}
```

### GET /dashboard/stores/{store_id}/nodes/unassigned
해당 매장 허브에 연결됐지만 아직 에어컨에 배정되지 않은 노드 목록. 페어링 UI에서 선택지로 사용.

조회 범위: `nodes JOIN hubs WHERE hubs.store_id = :store_id AND nodes.aircon_id IS NULL`
```json
{
  "status": 200,
  "data": [
    {
      "id": "uuid",
      "hub_id": "uuid",
      "mac_address": "AA:BB:CC:DD:EE:03",
      "node_type": "SENSOR_NODE",
      "status": "ONLINE",
      "last_seen_at": "..."
    }
  ],
  "message": "OK"
}
```

---

## 준형 구현 완료 (이번 스코프 아님)

| Method | Path | 상태 |
|--------|------|------|
| POST | `/dashboard/stores/{store_id}/commands` | 구현됨 (수동 제어 + MQTT 발행) |
| GET | `/dashboard/stores/{store_id}/commands` | 구현됨 (명령 이력) |
| GET | `/dashboard/stores/{store_id}/readings` | 구현됨 (센서 로그) |
| GET | `/dashboard/stores/{store_id}/savings-estimate` | 구현됨 |

---

## 미구현 / 후순위

| 기능 | 이유 |
|------|------|
| 매장 CRUD (POST/PATCH/DELETE) | MVP에서 매장 등록은 admin 직접 처리 |
| 허브 수정 (PATCH) | 등록+삭제만 구현, 수정은 후순위 (에어컨 수정은 TG-197에서 구현됨) |
| 멤버 관리, 초대 | 앱 쪽 API로 분리 예정 |
| 날씨 데이터 조회 | 내부 수집용, 대시보드 노출 불필요 |
| 센서 current/history (시계열 집계) | 준형 readings로 당분간 충분 |
| 피드백 | 모바일 API로 대체 |
| 제어 정책 (policies/decisions) | 후순위 |
