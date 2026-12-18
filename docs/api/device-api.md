# Device API 설계

허브/노드 디바이스 제어·진단용 REST API.
인증: `X-API-Key` 헤더 (HMAC 검증).
prefix: `/api/v1/devices`
응답 포맷: `{status, data, message}`

---

## 기존 구현 (디바이스 API 담당)

| Method | Path | 설명 |
|--------|------|------|
| GET | `/devices/reports` | 센서 리포트 이력 |
| POST | `/devices/hubs/{hub_id}/command` | 허브에 임의 명령 발행 (raw payload) |
| POST | `/devices/hubs/{hub_id}/status` | 허브 상태 요청 |
| GET | `/devices/hubs/{hub_id}/commands` | 명령 이력 조회 |
| POST | `/devices/hubs/{hub_id}/test` | 테스트 명령 (LED 등) |

---

## 신규: 노드 설정 (Node Configuration)

| Method | Path | 설명 |
|--------|------|------|
| POST | `/devices/hubs/{hub_id}/nodes/{mac_address}/set-protocol` | IR 노드 프로토콜 설정 |
| POST | `/devices/hubs/{hub_id}/nodes/{mac_address}/set-interval` | 센서 노드 리포트 주기 설정 |
| POST | `/devices/hubs/{hub_id}/nodes/{mac_address}/reset` | 노드 하드 리셋 |
| POST | `/devices/hubs/{hub_id}/reset` | 허브 하드 리셋 |

### POST /devices/hubs/{hub_id}/nodes/{mac_address}/set-protocol

IR 노드에 에어컨 프로토콜을 설정. 허브가 BLE로 해당 노드에 SET_PROTOCOL 명령을 전달.

Request:
```json
{
  "protocol": "TCL112AC"
}
```

Response:
```json
{
  "status": 200,
  "data": {
    "hub_id": "hub-001",
    "mac_address": "AA:BB:CC:DD:EE:02",
    "command": "SET_PROTOCOL",
    "protocol": "TCL112AC",
    "cmd_id": 42
  },
  "message": "OK"
}
```

에러:
| status | 조건 |
|--------|------|
| 404 | 허브 없음 or 해당 MAC 노드가 허브에 없음 |
| 400 | 지원하지 않는 프로토콜 |
| 504 | 허브 응답 타임아웃 (MQTT ACK 미수신) |

### POST /devices/hubs/{hub_id}/nodes/{mac_address}/set-interval

센서 노드의 리포트 전송 주기를 설정. 허브가 BLE로 SET_INTERVAL 명령 전달.

Request:
```json
{
  "interval_sec": 30
}
```

Response:
```json
{
  "status": 200,
  "data": {
    "hub_id": "hub-001",
    "mac_address": "AA:BB:CC:DD:EE:01",
    "command": "SET_INTERVAL",
    "interval_sec": 30,
    "cmd_id": 43
  },
  "message": "OK"
}
```

에러:
| status | 조건 |
|--------|------|
| 404 | 허브 없음 or 해당 MAC 노드가 허브에 없음 |
| 400 | interval 범위 초과 (최소 5초, 최대 3600초) |
| 504 | 허브 응답 타임아웃 |

### POST /devices/hubs/{hub_id}/nodes/{mac_address}/reset

노드 하드 리셋. 허브가 BLE로 RESET 명령 전달. 노드가 재부팅됨.

Request: (body 없음)

Response:
```json
{
  "status": 200,
  "data": {
    "hub_id": "hub-001",
    "mac_address": "AA:BB:CC:DD:EE:01",
    "command": "RESET",
    "cmd_id": 44
  },
  "message": "OK"
}
```

에러:
| status | 조건 |
|--------|------|
| 404 | 허브 없음 or 해당 MAC 노드가 허브에 없음 |
| 504 | 허브 응답 타임아웃 |

### POST /devices/hubs/{hub_id}/reset

허브 자체를 하드 리셋. MQTT로 리셋 명령 발행, 허브가 ESP.restart() 수행.

Request: (body 없음)

Response:
```json
{
  "status": 200,
  "data": {
    "hub_id": "hub-001",
    "command": "HUB_RESET",
    "cmd_id": 45
  },
  "message": "OK"
}
```

에러:
| status | 조건 |
|--------|------|
| 404 | 허브 없음 |
| 504 | 허브 응답 타임아웃 (리셋 후 재접속 확인 불가) |

---

## 미구현 / 후순위

| 기능 | 이유 |
|------|------|
| OTA 펌웨어 업데이트 | 펌웨어 안정화 후 |
| 노드 NVS 초기화 (FACTORY_RESET) | reset으로 충분, 별도 필요 시 추가 |
| 배치 명령 (여러 노드 동시) | 당장 불필요 |
