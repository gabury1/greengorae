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

현재 미구현. 매장·디바이스 수가 적어 불필요. 이력성 데이터(commands 등)는 백엔드 담당 기존 endpoint에서 커서 지원.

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
| POST | `/dashboard/stores/{store_id}/hubs/{hub_id}/nodes` | 허브 화이트리스트 — 노드를 허브 밑에 배치(BLE 선연결) |
| DELETE | `/dashboard/stores/{store_id}/hubs/{hub_id}/nodes/{node_id}` | 허브 화이트리스트 — 노드를 허브에서 뗀다(행 보존, 재배치 가능) |
| POST | `/dashboard/stores/{store_id}/hubs/{hub_id}/whitelist/sync` | 허브 화이트리스트 — 지금 목록을 허브에 무조건 다시 발행 |
| GET | `/dashboard/stores/{store_id}/hubs/{hub_id}/whitelist` | 허브 화이트리스트 — 계산된 목록과 허브 보고 원문 조회 |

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

### 허브 BLE 화이트리스트 (노드 선배치)

관리자가 대장(`devices`)에 등록된 노드를 허브 밑에 미리 배치해 두면, 서버가 그 허브 밑의
활성(폐기 안 된) 노드 MAC 목록을 계산해 MQTT `Replace` 메시지로 허브에 발행한다. 허브는
그 목록에 실린 MAC만 BLE 로 연결한다(모르는 MAC 이 근처에 있어도 안 붙는다). 목록은
저장하지 않고 매번 `nodes.hub_id` 로 계산한다 — 정본은 팀 메모리
`desk/euns/greengorae/허브 화이트리스트 설계.md`(2판).

같은 허브에 다시 배치해도 200 이고, **매번 다시 발행한다**(멱등이라 노드 행은 안 바뀌어도
재발행 손잡이가 "같은 것 다시 배치"뿐이라서다). `revision`(=`request_id`)은 허브별로 단조
증가하는 채번값이다 — 발행 순간의 Unix 초를 하한(floor)으로 삼되, 같은 허브에 같은 초
안에 두 번 발행해도 두 번째는 자동으로 하나 더 큰 번호를 받는다. 그래서 같은 초 두 번
발행이 같은 revision 으로 충돌하는 일은 없다. 허브가 여전히 거절할 수 있는 것은 Busy 뿐
이다 — 직전 교체 요청을 처리하는 중(최대 약 10초)이면 새 요청을 거절하는데, 그 거절은
서버 응답에 안 실린다. 그래서 배치·해제·동기화 뒤에는 `GET .../whitelist` 로 `in_sync`
를 확인하고, 안 맞으면 `POST .../whitelist/sync` 로 다시 보낸다.

#### POST /dashboard/stores/{store_id}/hubs/{hub_id}/nodes
대장의 노드 한 대를 그 허브 밑에 배치한다.

`mac_address` 는 표기에 관대하다 — 소문자·대소문자 혼용(`e8:3d:c1:95:58:86`)은 물론
하이픈 구분(`E8-3D-C1-95-58-86`)도 받는다. 서버가 항상 canonical **대문자 콜론** 표기
(`E8:3D:C1:95:58:86`)로 정규화한 뒤 아래로 넘기므로, 응답의 `node.mac_address` 는
입력 표기와 무관하게 항상 이 형식이다. 형식 자체가 MAC 이 아니면(콜론·하이픈을 떼도
12자리 16진수가 안 되면) 유즈케이스에 닿지 않고 **422 `VALIDATION_ERROR`** 다.

Request:
```json
{ "mac_address": "E8:3D:C1:95:58:86" }
```

Response(신규 배치 — 같은 허브에 있었거나 없던 노드):
```json
{
  "status": 200,
  "data": {
    "node": {
      "id": "uuid",
      "hub_id": "uuid",
      "mac_address": "E8:3D:C1:95:58:86",
      "node_type": "SENSOR_NODE",
      "status": "PROVISIONING",
      "last_seen_at": null,
      "...": "…나머지는 노드 상세와 같은 필드"
    },
    "moved_from_hub_id": null,
    "moved_from_whitelist": null,
    "whitelist": { "revision": 1758434561, "request_id": 1758434561, "published": true }
  },
  "message": null
}
```

Response(이동 — 대상 MAC 이 같은 매장의 다른 허브에, 또는 어느 매장에도 안 속한
허브에 이미 있던 경우):
```json
{
  "status": 200,
  "data": {
    "node": {
      "id": "uuid",
      "hub_id": "uuid(새 허브)",
      "mac_address": "E8:3D:C1:95:58:86",
      "...": "…이력·에어컨 페어링은 그대로다"
    },
    "moved_from_hub_id": "uuid(옛 허브)",
    "moved_from_whitelist": { "revision": 1758434561, "request_id": 1758434561, "published": true },
    "whitelist": { "revision": 1758434565, "request_id": 1758434565, "published": true }
  },
  "message": null
}
```

`whitelist` 는 항상 **새(대상) 허브**의 발행 접수증이다. `whitelist.published` 가 `false`
면 배치 자체는 커밋됐지만(허브 밑에 붙었지만) MQTT 발행이 브로커 장애 등으로 실패했다는
뜻이다 — 노드 행은 그대로 남고, `POST .../whitelist/sync` 로 다시 보낼 수 있다. 커밋 뒤
재검증한 한도 초과(`HUB_NODE_LIMIT_EXCEEDED`)로 발행이 막힌 경우도 이 값이 `false` 로만
나타난다 — 노드 행은 이미 커밋됐으므로 이 시점부터는 409 로 실패시키지 않는다(최종 검수
결정 A).

**NOTE 최종 검수 결정(C, 2026-09-21) — 이동.** 대상 MAC 이 **같은 매장의 다른 허브**에,
또는 **어느 매장에도 안 속한 허브**(`HubService.unassign` 으로 매장에서 뗀 상태 —
최종 검수 지적 2번)에 이미 있으면, 이 호출은 409 로 거절하지 않고 그 노드를 이 허브로
**옮긴다** — 행(과 이력·에어컨 페어링)은 그대로 두고 `hub_id` 만 바꾼다. 이때 응답의
`moved_from_hub_id` 에 옛 허브 id 가 실린다(옮기지 않았으면 `null`). 대상 MAC 이
**다른 매장**의 허브에 있으면 지금처럼 409 `NODE_PLACED_ON_OTHER_HUB` 다 — `message`
에 그 허브 이름·매장 이름과 "그 매장에서 먼저 정리해야 합니다" 안내가 함께 실린다
(최종 검수 지적 3번).

**NOTE 최종 검수 지적(높음, 1번, 2026-09-21) — `moved_from_whitelist`.** 이동일 때만
값이 있다 — **옛 허브** 발행의 접수증이다(`whitelist` 는 새 허브 것). 두 발행은
서로 독립적으로 성공·실패한다 — 새 허브가 성공(`whitelist.published=true`)해도 옛
허브 발행은 브로커 장애나(after_commit 재검증) 한도 초과로 따로 실패할 수 있고, 그때
`moved_from_whitelist.published` 가 `false` 로 그것을 드러낸다(옛 허브를 다시 못 찾아
발행 자체를 건너뛴 경우도 `false` 다). **`whitelist.published` 나
`moved_from_whitelist.published`(값이 있을 때) 가 `false` 면 그 허브를 대상으로
`POST …/whitelist/sync` 를 눌러야 한다** — 서버는 자동으로 재발행하지 않는다(D5).

에러:
| status | 코드 | 조건 |
|--------|------|------|
| 422 | `VALIDATION_ERROR` | `mac_address` 가 형식(콜론·하이픈 무관 12자리 16진수) 자체가 아님 |
| 404 | `HUB_NOT_FOUND` | 허브가 없거나 그 매장 것이 아님 |
| 404 | `DEVICE_NOT_REGISTERED` | 그 MAC 이 기기 대장에 없음 |
| 409 | `DEVICE_RETIRED` | 폐기된 물건 |
| 409 | `DEVICE_TYPE_MISMATCH` | 대장에 노드 종류로 안 적혀 있음 |
| 409 | `NODE_PLACED_ON_OTHER_HUB` | **다른 매장**의 허브에 이미 있음(같은 매장·무소속 허브면 409 대신 이동 — 위 NOTE). `message` 에 기존 hub_id·node_id 와 허브·매장 이름이 실린다 |
| 409 | `HUB_NODE_LIMIT_EXCEEDED` | 그 허브의 한도(기본 12, 허브가 보고한 capacity 로 좁혀짐)를 넘음 — 13번째 노드 등 |
| 409 | `NODE_PLACEMENT_CONFLICT` | 같은 MAC 을 두 요청이 동시에 배치해 경합에 짐 |

#### DELETE /dashboard/stores/{store_id}/hubs/{hub_id}/nodes/{node_id}
노드를 허브에서 뗀다. 행은 남는다 — `hub_id`·`aircon_id` 가 `null` 로 비워질 뿐,
측정·명령 이력은 그대로 보존된다. 보고 이력이 있어도 뗄 수 있다. 뗀 노드는 다시
`POST .../nodes` 로 어느 허브에든 배치할 수 있다 — 소속은 사람의 배치로만 다시
생기며, 뗀 뒤 그 노드가 보고를 보내도 소속이 저절로 채워지지 않는다.

Response:
```json
{
  "status": 200,
  "data": {
    "node_id": "uuid",
    "unpaired_aircon_id": "uuid",
    "whitelist": { "revision": 1758434599, "request_id": 1758434599, "published": true }
  },
  "message": null
}
```
`unpaired_aircon_id` 는 그 노드가 에어컨에 페어링돼 있었을 때만 값이 있고, 아니면 `null`.

에러:
| status | 코드 | 조건 |
|--------|------|------|
| 404 | `HUB_NOT_FOUND` | 허브가 없거나 그 매장 것이 아님 |
| 404 | `NODE_NOT_CONNECTED` | 그 허브의 노드가 아님 |

뗀 노드의 대장 삭제(`DELETE /dashboard/devices/{mac}`)는 보고 이력이 없으면 함께 지워지고,
있으면 409 `DEVICE_HAS_HISTORY` — 폐기를 쓴다.

#### POST /dashboard/stores/{store_id}/hubs/{hub_id}/whitelist/sync
지금 계산한 목록을 무조건 다시 발행한다. 목록이 이전과 같아도 발행한다 — 화이트리스트
`whitelist` 객체는 정기 하트비트에는 안 실리고 설정 응답·관측이 바뀔 때만 붙으므로(예:
허브가 오래 그 상태를 보고하지 않거나, `GET .../whitelist` 로 봤을 때 `desired` 와
`reported` 가 안 맞을 때), 관리자가 강제로 다시 보내려는 수동 재전송 손잡이다.

Response:
```json
{
  "status": 200,
  "data": {
    "hub_id": "uuid",
    "whitelist": { "revision": 1758434700, "request_id": 1758434700, "published": true }
  },
  "message": null
}
```

`whitelist.published` 가 `false` 면 브로커로 내보내는 것 자체가 실패했다는 뜻이다(예:
MQTT 연결 끊김) — 목록 계산·한도 검증은 이미 통과했고 실려 나가지 못한 것뿐이다. 이
창구는 커밋이 없어 한도 초과는 발행 자체가 안 되고 409 로 올라가므로(`published=false`
가 아니라), `published=false` 는 항상 브로커 실패만 가리킨다.

**서버 응답의 `published:true` 는 브로커에게 전달했다는 뜻일 뿐, 허브가 그것을 받아
적용했다는 뜻이 아니다.** 허브가 교체 요청 하나를 처리하는 동안(최대 약 10초) 도착한
다른 교체 요청은 허브가 Busy 로 거절한다 — 그 거절은 서버 응답에 안 실린다(서버는
브로커 전달까지만 본다). 배치·해제·동기화 뒤에는 `GET .../whitelist` 로 `in_sync` 를
확인하고, 안 맞으면 이 창구로 다시 보낸다.

에러:
| status | 코드 | 조건 |
|--------|------|------|
| 404 | `HUB_NOT_FOUND` | 허브가 없거나 그 매장 것이 아님 |
| 409 | `HUB_NODE_LIMIT_EXCEEDED` | 계산한 목록이 한도를 넘음(허브 보고 capacity 가 활성 노드 수보다 작아진 경우 등) |

#### GET /dashboard/stores/{store_id}/hubs/{hub_id}/whitelist
계산된 목록(`desired`)과 허브가 마지막으로 보낸 원문(`reported`)을 나란히 보여준다.
**서버가 "맞다/안 맞다"를 판정해 이름표를 붙이지 않는다** — `desired.addresses` 와
`reported.applied_addresses`(그리고 `reported.phase`)를 사람이 눈으로 맞춰 보는 것이
기본이지만, 응답에 `in_sync`(참고용 요약 판정)를 함께 얹는다.

Response:
```json
{
  "status": 200,
  "data": {
    "hub_id": "uuid",
    "desired": { "addresses": ["44:b1:76:17:0d:2a"], "count": 1, "limit": 12 },
    "reported": {
      "phase": "applied_saved",
      "applied_addresses": ["44:b1:76:17:0d:2a"],
      "capacity": 12,
      "observed_at": "2026-09-21T12:00:00Z"
    },
    "in_sync": true
  },
  "message": null
}
```
허브가 한 번도 보고하지 않았으면 `reported`가 `null`이고 `in_sync`는 `false`다.
`reported`는 `hubs.whitelist_report` 원문에 `observed_at`(← `whitelist_reported_at`)을
얹어 그대로 옮긴 것이다 — 계약에 있는 phase(`rejected`·`recovery_required` 등, `phase` 8종
중 아래 두 phase 가 아닌 값)나 error_stage(`busy_commands` 등 — `busy_commands` 는
`phase` 가 아니라 `error_stage` 값이다)가 와도 서버는 반응하지 않고 강한 스키마로
재포장하지도 않은 채 그대로 보인다. 이 창구는 **발행하지 않는다**(조회 전용).

`in_sync`는 `phase`가 `applied_saved` 또는 `restored`이고 `applied_addresses`가
`desired.addresses`와 같으면(대소문자·정렬 무시) `true`다. `restored`는 재부팅 뒤
이전에 저장해 둔 목록을 그대로 복원했다는 보고이지 새로 적용한 것이 아니지만, 그
저장값 자체가 예전에 `applied_saved`로 확정됐던 것이라 같은 확정 상태로 본다.

에러:
| status | 코드 | 조건 |
|--------|------|------|
| 404 | `HUB_NOT_FOUND` | 허브가 없거나 그 매장 것이 아님 |

---

## 백엔드 담당 구현 완료 (이번 스코프 아님)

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
| 센서 current/history (시계열 집계) | 백엔드 담당 readings로 당분간 충분 |
| 피드백 | 모바일 API로 대체 |
| 제어 정책 (policies/decisions) | 후순위 |
