# 디바이스 관리 구현 계획

브랜치: `feat/dashboard-device-management` (main 기반)
담당: 디바이스 API 담당
API 설계: `docs/api/dashboard-api.md` §2 + `docs/api/device-api.md`

---

## 현재 상태

### 이미 있는 것 (백엔드 담당 feat/backend-api-implementation)
- `dashboard_router.py` — 6 endpoints (stores, readings, commands, savings-estimate). usecase 위임.
- `dashboard_response.py` — `DashboardAirconResponse`, `DashboardHubResponse` 등 DTO (store detail 전용).
- `dashboard_request.py` — `ManualControlRequest`만 존재.
- `domain/models/device.py` — `Aircon`, `Hub`, `Node` Pydantic 모델. `store_id`/`aircon_id` 필수(비nullable).
- `PostgresRepository` — `runtime.*` 테이블만 (sensor_reports, command_logs).

### 이미 있는 것 (디바이스 API 담당 main)
- `device_router.py` — 5 endpoints (reports, command, status, commands history, test).
- `CommandService` — cmd_id 채번 + CommandLog 저장 + MQTT 발행. 노드 설정 명령에 재사용 가능.
- `MqttSubscriber` — 센서 리포트 + cmd_ack 처리만. 허브/노드 자동 등록 로직 없음.
- `migrations/20260608_0001_nullable_device_fks.py` — hubs.store_id, nodes.aircon_id nullable 전환. 미적용.

---

## 구현 범위

### A. Dashboard 디바이스 관리 (12 endpoints)

prefix: `/api/v1/dashboard`

| # | Method | Path | 설명 |
|---|--------|------|------|
| 1 | GET | `/stores/{store_id}/aircons` | 에어컨 목록 |
| 2 | POST | `/stores/{store_id}/aircons` | 에어컨 등록 |
| 3 | GET | `/stores/{store_id}/aircons/{aircon_id}` | 에어컨 상세 |
| 4 | DELETE | `/stores/{store_id}/aircons/{aircon_id}` | 에어컨 삭제 (노드 해제 + hard delete) |
| 5 | PATCH | `/stores/{store_id}/aircons/{aircon_id}/nodes` | 노드 페어링 |
| 6 | DELETE | `/stores/{store_id}/aircons/{aircon_id}/nodes/{node_id}` | 페어링 해제 |
| 7 | GET | `/stores/{store_id}/hubs` | 허브 목록 |
| 8 | POST | `/stores/{store_id}/hubs` | 허브 등록 (미등록→매장 배정) |
| 9 | GET | `/stores/{store_id}/hubs/{hub_id}` | 허브 상세 |
| 10 | DELETE | `/stores/{store_id}/hubs/{hub_id}` | 허브 삭제 (매장에서 제거→미등록) |
| 11 | GET | `/stores/{store_id}/nodes/unassigned` | 미배정 노드 |
| 12 | GET | `/hubs/unregistered` | 매장 미등록 허브 |

### B. Device 노드 설정 + 리셋 (4 endpoints)

prefix: `/api/v1/devices`

| # | Method | Path | 설명 |
|---|--------|------|------|
| 13 | POST | `/hubs/{hub_id}/nodes/{mac_address}/set-protocol` | IR 노드 프로토콜 설정 |
| 14 | POST | `/hubs/{hub_id}/nodes/{mac_address}/set-interval` | 센서 노드 리포트 주기 설정 |
| 15 | POST | `/hubs/{hub_id}/nodes/{mac_address}/reset` | 노드 하드 리셋 |
| 16 | POST | `/hubs/{hub_id}/reset` | 허브 하드 리셋 |

---

## 아키텍처

### 레이어 구조

```
Router (입력 변환)
  → Usecase (오케스트레이션만)
      → Domain Service (비즈니스 규칙, 원자적 함수)
          → Repository (데이터 접근)
```

Usecase는 서비스를 조합만 한다. 비즈니스 로직(검증, 분기, 규칙)은 전부 Domain Service에.

### Layer 1: Domain Model 수정

**`app/core/domain/models/device.py`**
- `Hub.store_id` → `Optional[UUID]` (MQTT 접속 시 매장 미배정)
- `Node.aircon_id` → `Optional[UUID]` (허브 소속이지만 에어컨 미페어링)
- `Hub.firmware_version` → `Optional[str]` (자동 등록 시 hub_info 미수신 상태)

### Layer 2: Domain Service (비즈니스 규칙)

각 함수는 하나의 원자적 역할만 수행.

**`app/core/domain/services/aircon_service.py`** — 에어컨 생명주기

| 메서드 | 역할 | 규칙 |
|--------|------|------|
| `create(store_id, name, brand, protocol, rated_kw, model?, location?)` → Aircon | 에어컨 생성 | store 존재 검증 |
| `delete(store_id, aircon_id)` → void | 에어컨 hard delete | 에어컨 존재 검증. 노드 해제는 안 함 |
| `get_detail(store_id, aircon_id)` → AirconWithNodes \| None | 에어컨 상세 | — |
| `list_by_store(store_id)` → list[AirconWithNodes] | 매장 에어컨 목록 | — |

**`app/core/domain/services/node_service.py`** — 노드 페어링 + 조회

| 메서드 | 역할 | 규칙 |
|--------|------|------|
| `validate_for_pairing(node_id, aircon_id, expected_type)` → Node | 페어링 가능 검증 | 노드 존재, 같은 매장 소속, type 일치, 다른 에어컨 배정 시 409 |
| `pair(node_id, aircon_id)` → void | 노드→에어컨 배정 | `aircon_id` SET |
| `unpair(node_id, aircon_id)` → void | 노드 해제 | 해당 에어컨 소속 검증, `aircon_id = NULL` |
| `unpair_slot(aircon_id, node_type)` → void | 같은 타입 슬롯 비우기 | 해당 에어컨의 SENSOR/IR 슬롯 해제 |
| `unpair_all(aircon_id)` → int | 에어컨의 모든 노드 해제 | 해제된 개수 반환 |
| `list_unassigned(store_id)` → list[Node] | 미배정 노드 | `aircon_id IS NULL` + 매장 허브 소속 |

**`app/core/domain/services/hub_service.py`** — 허브 등록/해제

| 메서드 | 역할 | 규칙 |
|--------|------|------|
| `register(mac_address, store_id, name)` → Hub | 미등록→매장 배정 | 미등록 검증, 이미 등록 시 409 |
| `unregister(hub_id, store_id)` → int | 매장에서 제거 + 소속 노드 페어링 해제 | 매장 소속 검증, `store_id = NULL`, 소속 노드 `aircon_id = NULL`. 해제된 노드 수 반환 |
| `get_detail(store_id, hub_id)` → HubWithNodes \| None | 허브 상세 | — |
| `list_by_store(store_id)` → list[Hub] | 매장 허브 목록 | — |
| `list_unregistered()` → list[Hub] | 미등록 허브 | `store_id IS NULL` |

**`app/core/domain/services/device_registration_service.py`** — MQTT 자동등록

| 메서드 | 역할 | 규칙 |
|--------|------|------|
| `upsert_hub(mac_address)` → Hub | 허브 upsert | 없으면 INSERT(name=MAC, fw='unknown'), 있으면 last_seen_at 갱신 |
| `upsert_node(hub_mac, node_mac, node_type)` → Node | 노드 upsert | hub_mac → hub_id 조회 후 INSERT(aircon_id=NULL, fw='unknown'), 있으면 last_seen_at 갱신 |

**`app/core/domain/services/node_config_service.py`** — 노드 설정 명령 빌드 (Phase 5)

| 메서드 | 역할 | 규칙 |
|--------|------|------|
| `build_set_protocol(mac_address, protocol)` → Command | SET_PROTOCOL 빌드 | 프로토콜명 지원 목록 검증 |
| `build_set_interval(mac_address, interval_sec)` → Command | SET_INTERVAL 빌드 | 범위 검증 (5~3600) |
| `build_reset(mac_address)` → Command | RESET 빌드 | — |
| `build_hub_reset(hub_id)` → Command | HUB_RESET 빌드 | — |

빌드만, 발행은 usecase가 `CommandService.send_command()`로.

### Layer 3: Port (Repository Interface)

**`app/core/ports/device_repository.py`** (신규)

Repository는 순수 데이터 접근. 비즈니스 검증 없음.
Port는 Protocol로 두고, Postgres 구현체는 구현체 역할을 드러내기 위해 port를 명시 상속한다.

이 이름/상속 구조를 쓰는 이유:
- `DeviceRepository`는 application/domain이 기대하는 기술 독립 port다. DB 종류나 구현 방식을 이름에 넣지 않는다.
- 구현체는 `PostgresDeviceRepository(DeviceRepository)`처럼 기술과 책임을 이름에 드러낸다. `Impl`은 구현체라는 사실만 말할 뿐, Postgres SQL adapter라는 중요한 정보를 숨긴다.
- Protocol은 구조적 타입 계약을 제공하고, 구현체의 명시 상속은 의무는 아니지만 "이 클래스가 해당 port의 adapter"라는 의도를 코드에 남긴다.
- 이 규칙은 Auth 쪽 `AuthRepository(Protocol)` / `PostgresAuthRepository(AuthRepository)`와 같은 naming style을 Device 쪽에도 맞추기 위한 것이다.
- 이 변경은 naming/port style 정리이며 SQL, DB schema, runtime 동작은 바꾸지 않는다.

```python
class DeviceRepository(Protocol):
    # Upsert (MQTT 자동등록)
    def upsert_hub(mac_address: str, name: str, firmware_version: str) -> Hub
    def upsert_node(hub_id: UUID, mac_address: str, node_type: str, firmware_version: str) -> Node

    # Aircon CRUD
    def insert_aircon(store_id, name, brand, protocol, rated_kw, model?, location?) -> Aircon
    def delete_aircon(aircon_id: UUID) -> bool
    def find_aircon(store_id: UUID, aircon_id: UUID) -> Aircon | None
    def find_aircons_with_nodes(store_id: UUID) -> list[AirconWithNodes]
    def find_aircon_with_nodes(store_id: UUID, aircon_id: UUID) -> AirconWithNodes | None

    # Node
    def find_node(node_id: UUID) -> Node | None
    def find_node_by_aircon_and_type(aircon_id: UUID, node_type: str) -> Node | None
    def update_node_aircon(node_id: UUID, aircon_id: UUID | None) -> None
    def clear_nodes_by_aircon(aircon_id: UUID) -> int
    def find_unassigned_nodes(store_id: UUID) -> list[Node]

    # Hub
    def find_hub(store_id: UUID, hub_id: UUID) -> Hub | None
    def find_hub_by_mac(mac_address: str) -> Hub | None
    def find_hubs_by_store(store_id: UUID) -> list[Hub]
    def find_hub_with_nodes(store_id: UUID, hub_id: UUID) -> HubWithNodes | None
    def update_hub_store(hub_id: UUID, store_id: UUID | None) -> None
    def update_hub_name(hub_id: UUID, name: str) -> None
    def find_unregistered_hubs() -> list[Hub]

    # Store
    def store_exists(store_id: UUID) -> bool
```

### Layer 4: Adapter (Repository 구현)

**`app/core/adapters/outbound/postgres_device_repository.py`** (신규)

- `sqlalchemy.text()` + raw SQL (기존 PostgresRepository 패턴)
- `Engine` 주입, `public.*` 테이블 쿼리
- Upsert: 단일 atomic SQL (`INSERT ON CONFLICT DO UPDATE`)
- 에어컨+노드: `LEFT JOIN nodes` (node_type으로 sensor/ir 분리)

### Layer 5: Usecase (오케스트레이션)

Usecase는 Domain Service를 조합만 한다. 로직 없음.

**Dashboard usecases** (`app/core/application/dashboard/`):

| 파일 | 주입 서비스 | 오케스트레이션 |
|------|------------|----------------|
| `list_aircons_usecase.py` | AirconService | `aircon_svc.list_by_store(store_id)` |
| `create_aircon_usecase.py` | AirconService | `aircon_svc.create(...)` |
| `get_aircon_detail_usecase.py` | AirconService | `aircon_svc.get_detail(...)` |
| `delete_aircon_usecase.py` | NodeService, AirconService | `node_svc.unpair_all(aircon_id)` → `aircon_svc.delete(...)` |
| `pair_nodes_usecase.py` | NodeService | for each → `validate` → `unpair_slot` → `pair` |
| `unpair_node_usecase.py` | NodeService | `node_svc.unpair(node_id, aircon_id)` |
| `list_hubs_usecase.py` | HubService | `hub_svc.list_by_store(store_id)` |
| `register_hub_usecase.py` | HubService | `hub_svc.register(...)` |
| `get_hub_detail_usecase.py` | HubService | `hub_svc.get_detail(...)` |
| `unregister_hub_usecase.py` | HubService | `hub_svc.unregister(...)` |
| `list_unassigned_nodes_usecase.py` | NodeService | `node_svc.list_unassigned(store_id)` |
| `list_unregistered_hubs_usecase.py` | HubService | `hub_svc.list_unregistered()` |

**Device usecases** (`app/core/application/device/`):

| 파일 | 주입 서비스 | 오케스트레이션 |
|------|------------|----------------|
| `set_protocol_usecase.py` | NodeConfigService, CommandService | `build` → `send_command` |
| `set_interval_usecase.py` | NodeConfigService, CommandService | `build` → `send_command` |
| `reset_node_usecase.py` | NodeConfigService, CommandService | `build` → `send_command` |
| `reset_hub_usecase.py` | NodeConfigService, CommandService | `build` → `send_command` |

### Layer 6: DTO

**Request** (`dto/dashboard_request.py` 추가):
- `CreateAirconRequest` — name, brand, protocol, rated_kw(필수, `gt=0` 검증), model?, install_location?
- `PairNodesRequest` — nodes: list[{node_type, node_id}] (1~2개)
- `RegisterHubRequest` — name, mac_address

**Request** (`dto/device_request.py` 추가):
- `SetProtocolRequest` — protocol: str
- `SetIntervalRequest` — interval_sec: int (5~3600)

**Response** (`dto/dashboard_response.py` 추가):
- `AirconListItem` — id, name, brand, protocol, rated_kw, status, sensor_node?, ir_node?
- `AirconDetail` — 위 + model, install_location
- `NodeBrief` — id, mac_address, status, last_seen_at
- `HubListItem` — id, name, mac_address, status, node_count, last_seen_at
- `HubDetail` — 위 + nodes[]
- `UnregisteredHub` — id, mac_address, status, created_at, last_seen_at
- `UnassignedNode` — id, hub_id, mac_address, node_type, status, last_seen_at
- `PairResult` — aircon_id, aircon_name, sensor_node?, ir_node?

백엔드 담당 기존 DTO (store detail 전용)는 수정하지 않음.

### Layer 7: Router

- `dashboard_router.py`에 12개 endpoint 추가 (백엔드 담당 기존 6개 미수정)
- `device_router.py`에 4개 endpoint 추가 (기존 5개 미수정)

### Layer 8: DI Wiring

**`app/main.py`** lifespan:
- `PostgresDeviceRepository(engine)` 생성
- Domain Service 5개 인스턴스화 (AirconService, NodeService, HubService, DeviceRegistrationService, NodeConfigService)
- Usecase 16개 인스턴스화 (서비스 주입)
- `app.state.*`에 등록

**`app/common/dependencies.py`**:
- 16개 usecase getter 추가

---

## 완료된 작업

- ✅ Domain model 수정 (device.py — Optional FK: Hub.store_id, Node.aircon_id, Hub.firmware_version)
- ✅ Composite model 추가 (AirconWithNodes, HubWithNodes)
- ✅ 에러 코드 정의 (DashboardErrorCode 10개, DeviceErrorCode 4개)
- ✅ `DeviceRepository` port 인터페이스 (23개 메서드)
- ✅ Domain Service 스텁 5개 (시그니처만, 미구현)
- ✅ 테스트 인프라: `FakeDeviceRepository` + conftest fixtures + factory functions
- ✅ 서비스 테스트 작성 (~28개): aircon/node/hub/device_registration/node_config
- ✅ Usecase 스텁 16개 (시그니처만, 미구현)
- ✅ Usecase 테스트 작성 (22개): 단순위임 18개 + 오케스트레이션 4개
- ✅ 추가 서비스 테스트 작성 (8개): optional fields, list, pair, unpair_slot, get_detail

현재 상태: **58개 테스트가 NotImplementedError로 실패 (TDD red)**. 서비스/usecase 구현만 하면 green 전환.

---

## 구현 체크리스트 (순서대로)

> 다음 세션에서 "이어서 해"로 시작. 서브에이전트(sonnet) Writer→Runner 사이클.

### Phase 1: 기반 인프라
- [x] `PostgresDeviceRepository` SQL adapter 구현 (`app/core/adapters/outbound/postgres_device_repository.py`)
- [x] `DeviceRegistrationService` 구현 (upsert_hub, upsert_node) — 4 tests green
- [ ] DB 마이그레이션 적용 (`migrations/20260608_0001_nullable_device_fks.py`)
- [ ] DI wiring: main.py lifespan에 PostgresDeviceRepository + DeviceRegistrationService 등록
- [x] **커밋**: `bdc2c04` (Phase 2~5와 합산 커밋)

### Phase 0: MQTT 디바이스 자동등록
- [ ] `MqttSubscriber`에 자동등록 콜백 추가 (리포트 수신 → upsert_hub → upsert_node)
- [ ] main.py lifespan에서 콜백 연결
- [ ] **커밋**: `feat: MQTT 디바이스 자동등록`

### Phase 2: 에어컨 CRUD
- [x] `AirconService` 구현 (create, delete, get_detail, list_by_store) — 6+2 tests
- [x] `NodeService.unpair_all` 구현 — unpair_all 테스트 포함
- [x] Dashboard usecase 4개 구현 (create/list/get_detail/delete_aircon) — 4 tests
- [x] **커밋**: `bdc2c04`

### Phase 3: 노드 페어링
- [x] `NodeService` 나머지 구현 (validate_for_pairing, pair, unpair, unpair_slot, list_unassigned) — 8+4 tests
- [x] Dashboard usecase 3개 구현 (pair_nodes, unpair_node, list_unassigned_nodes) — 5 tests
- [x] **커밋**: `bdc2c04`

### Phase 4: 허브 관리
- [x] `HubService` 구현 (register, unregister, get_detail, list_by_store, list_unregistered) — 6+1 tests
- [x] Dashboard usecase 5개 구현 (list/register/get_detail/unregister_hub, list_unregistered_hubs) — 5 tests
- [x] **커밋**: `bdc2c04`

### Phase 5: 노드 설정 + 리셋
- [x] `NodeConfigService` 구현 (build_set_protocol, build_set_interval, build_reset, build_hub_reset) — 4 tests
- [x] Device usecase 4개 구현 (set_protocol, set_interval, reset_node, reset_hub) — 4 tests
- [x] **커밋**: `bdc2c04`

### 후속 (Router + DTO + 통합)
- [ ] DTO 작성 (Request/Response)
- [ ] Router endpoint 16개 추가
- [ ] DI wiring 완성 (dependencies.py)
- [ ] Router 테스트 (~20개)
- [ ] 코드 리뷰 (Reviewer 에이전트)

---

## 구현 워크플로

### 커밋 규칙

**Phase별 1 커밋**. 각 Phase 완료 시 해당 Phase의 서비스 구현 + 테스트 green 확인 후 커밋.

```
Phase 1 → commit: "feat: 디바이스 관리 기반 인프라 (repo adapter, MQTT 자동등록)"
Phase 2 → commit: "feat: 에어컨 CRUD 서비스 구현"
Phase 3 → commit: "feat: 노드 페어링 서비스 구현"
Phase 4 → commit: "feat: 허브 관리 서비스 구현"
Phase 5 → commit: "feat: 노드 설정/리셋 서비스 구현"
```

### 에이전트 활용

```
[Writer] sonnet 서브에이전트 — Phase N 서비스 로직 구현
    ↓
[Runner] sonnet 서브에이전트 — pytest 실행 + 결과 요약
    ↓ fail
[Writer] 실패 내용 전달 → 재수정 (SendMessage로 이어서)
    ↓ pass
[Commit] Phase N 커밋
    ↓ Phase 2~3 완료 시점
[Reviewer] sonnet 서브에이전트 — 코드 품질 + 정합성 리뷰
    ↓ 이슈 있으면
[Fix] 수정 후 amend or 추가 커밋
```

- **Writer**: Phase 하나를 통째로 구현. 서비스 로직 + usecase orchestration.
- **Runner**: `uv run pytest tests/ -v` 실행 → pass/fail 결과 + 실패 내역 요약 반환.
- **Reviewer**: 2~3 Phase 묶어서 한번. 비용 효율 + 전체 정합성 확인.
- 모든 서브에이전트는 **sonnet** 모델 사용.
- 메인 루프(opus)는 오케스트레이션만 — 에이전트 간 결과 전달 + 커밋 + 의사결정.

---

## 구현 순서

인증 없이 진행. store_id는 path param으로 신뢰.

### Phase 0: MQTT 디바이스 자동 등록

**목표**: MQTT 리포트 수신 시 public.hubs / public.nodes에 레코드 자동 생성.
이게 없으면 "미등록 허브", "미배정 노드" 조회가 항상 빈 배열.

**전제**:
- MQTT 토픽 `tempio/{hub_id}/report`의 `hub_id` = 허브 MAC 주소.
- `SensorReport.node_id` = 노드 MAC 주소.
- DB의 `hubs.mac_address`, `nodes.mac_address`가 식별자 역할 → ON CONFLICT 대상.

**NOT NULL 대응**:
- `hubs.name`: 자동등록 시 MAC 주소를 기본값으로 사용 (대시보드에서 허브 등록 시 이름 덮어씀)
- `hubs.firmware_version`, `nodes.firmware_version`: 'unknown' 기본값. hub_info/node_info 수신 시 업데이트.

**작업**:
1. `DeviceRepository`에 `upsert_hub()`, `upsert_node()` 정의
2. `PostgresDeviceRepository`에 단일 atomic SQL로 구현:
   ```sql
   INSERT INTO hubs (id, mac_address, name, firmware_version, status, store_id, ...)
   VALUES (gen_random_uuid(), :mac, :mac, 'unknown', 'ONLINE', NULL, ...)
   ON CONFLICT (mac_address) DO UPDATE SET last_seen_at = now(), status = 'ONLINE'
   ```
   Race condition 방지: read-then-write 금지, 단일 INSERT ON CONFLICT 문으로.
3. `MqttSubscriber`에 자동 등록 콜백 추가:
   - 리포트 수신 → hub MAC으로 hubs upsert (store_id=NULL) → node MAC으로 nodes upsert (aircon_id=NULL)
   - last_seen_at 갱신
4. `main.py` lifespan에서 콜백 연결
5. 테스트: FakeDeviceRepository + MqttSubscriber 단위

**Phase 1보다 먼저 구현 불가** — DeviceRepository port/adapter가 Phase 1에서 만들어지므로, 실제로는 Phase 1과 함께 진행.

### Phase 1: 기반 인프라

**작업**:
1. ~~Domain model 수정 (device.py — Optional FK)~~ ✅
2. ~~`DeviceRepository` port 인터페이스 전체 정의~~ ✅
3. `PostgresDeviceRepository` adapter 구현 (전체 SQL)
4. `DeviceRegistrationService` 구현 (upsert_hub, upsert_node)
5. DB 마이그레이션 적용 (`make up` → `alembic upgrade head`)
6. ~~테스트 conftest: `FakeDeviceRepository` (in-memory dict)~~ ✅

### Phase 2: 에어컨 CRUD (endpoints 1-4)

**작업**:
1. `AirconService` 구현 (create, delete, get_detail, list_by_store)
2. `NodeService` — unpair_all만 먼저 구현 (delete_aircon에 필요)
3. DTO: CreateAirconRequest, AirconListItem, AirconDetail, NodeBrief
4. Usecase: list_aircons, create_aircon, get_aircon_detail, delete_aircon
5. Router: 4 endpoints
6. DI wiring
7. ~~서비스 테스트 (6개)~~ ✅ + ~~usecase 테스트 (2개)~~ ✅ + router 테스트 (5개)

**핵심 시나리오**:
- POST 201 + rated_kw 필수 검증
- GET list 에어컨별 sensor_node/ir_node JOIN
- GET detail 404 (store 없음 or aircon 없음)
- POST store 없으면 404
- DELETE: NodeService.unpair_all() → AirconService.delete() 오케스트레이션
- DELETE 없는 에어컨 → 404

### Phase 3: 노드 페어링 (endpoints 5-6)

**작업**:
1. `NodeService` 나머지 구현 (validate_for_pairing, pair, unpair, unpair_slot, list_unassigned)
2. DTO: PairNodesRequest, PairResult
3. Usecase: pair_nodes, unpair_node
4. Router: 2 endpoints
5. DI wiring
6. ~~서비스 테스트 (8개)~~ ✅ + ~~usecase 테스트 (2개)~~ ✅ + router 테스트 (4개)

**핵심 시나리오**:
- PATCH: nodes 배열로 {node_type, node_id} 전달
- validate → unpair_slot → pair 순서 오케스트레이션
- 같은 타입 기존 페어링 → 해제 후 교체
- 다른 에어컨에 배정된 노드 → 409 (재배정 차단)
- request의 node_type과 DB의 node.node_type 불일치 → 400 (타입 검증)
- 빈 배열 → 400
- DELETE: node_id로 식별, 해당 에어컨 소속 아니면 404

### Phase 4: 허브 관리 (endpoints 7-12)

**작업**:
1. `HubService` 구현 (register, unregister, get_detail, list_by_store, list_unregistered)
2. DTO: RegisterHubRequest, HubListItem, HubDetail, UnregisteredHub, UnassignedNode
3. Usecase: list_hubs, register_hub, get_hub_detail, unregister_hub, list_unregistered_hubs, list_unassigned_nodes
4. Router: 6 endpoints
5. DI wiring
6. ~~서비스 테스트 (6개)~~ ✅ + router 테스트 (7개)

**핵심 시나리오**:
- POST /hubs: HubService.register() — 미등록 검증 + store_id 배정. 이미 등록 → 409
- DELETE /hubs/{hub_id}: HubService.unregister() — store_id=NULL + 소속 노드 aircon_id=NULL 해제.
- DELETE 없는 허브 → 404
- GET /hubs/unregistered: store_id IS NULL 필터
- GET /nodes/unassigned: NodeService.list_unassigned() — aircon_id IS NULL + 매장 허브 소속

### Phase 5: 노드 설정 + 리셋 (endpoints 13-16)

**작업**:
1. `NodeConfigService` 구현 (build_set_protocol, build_set_interval, build_reset, build_hub_reset)
2. DTO: SetProtocolRequest, SetIntervalRequest
3. Usecase: set_protocol, set_interval, reset_node, reset_hub (각각 NodeConfigService.build → CommandService.send_command)
4. Router: device_router에 4 endpoints 추가
5. DI wiring
6. ~~서비스 테스트 (4개)~~ ✅ + router 테스트 (4개)

**핵심 시나리오**:
- set-protocol: NodeConfigService.build_set_protocol() → CommandService.send_command()
- set-interval: interval_sec 범위 검증 (5~3600) → send_command
- reset: RESET 명령 발행 (ACK 대기는 선택 — 타임아웃 시 504)
- hub reset: HUB_RESET 명령 직접 MQTT 발행

---

## 에러 처리

### Dashboard 에러 (`dashboard_error_code.py` 추가)

| 코드 | HTTP | 의미 |
|------|------|------|
| STORE_NOT_FOUND | 404 | 매장 없음 |
| AIRCON_NOT_FOUND | 404 | 에어컨 없음 |
| HUB_NOT_FOUND | 404 | 허브 없음 |
| NODE_NOT_FOUND | 404 | 노드 없음 |
| HUB_ALREADY_REGISTERED | 409 | 이미 매장 배정된 허브 |
| HUB_NOT_UNREGISTERED | 404 | 미등록 목록에 없는 허브 |
| NODE_ALREADY_PAIRED | 409 | 다른 에어컨에 이미 배정된 노드 |
| NODE_TYPE_MISMATCH | 400 | request의 node_type과 실제 노드 타입 불일치 |
| NODE_NOT_IN_STORE | 400 | 해당 매장 소속 노드가 아님 |
| PAIR_EMPTY_REQUEST | 400 | nodes 배열이 비어있음 |

### Device 에러 (`device_error_code.py` 추가)

| 코드 | HTTP | 의미 |
|------|------|------|
| UNSUPPORTED_PROTOCOL | 400 | 지원하지 않는 프로토콜명 |
| INTERVAL_OUT_OF_RANGE | 400 | interval_sec가 5~3600 범위 밖 |
| HUB_TIMEOUT | 504 | MQTT ACK 미수신 (타임아웃) |
| NODE_NOT_CONNECTED | 404 | 허브에 해당 MAC 노드 없음 |

---

## 테스트 전략

백엔드 담당 패턴 따름: DB 없는 단위 테스트 (`tests/unit/`).

**원칙**: Service 테스트(비즈니스 규칙) + Router 테스트(HTTP 계약)가 핵심.
Usecase 테스트는 **복잡한 오케스트레이션만** — 단순 서비스 위임(list, get_detail 등)은 service + router 테스트로 충분.

### 테스트 인프라

**conftest.py**:
- `FakeDeviceRepository` — in-memory dict, 모든 메서드 구현
- `FakeCommandService` — send_command 호출 기록
- `build_test_client(overrides)` — FastAPI app + dependency_overrides

### 테스트 파일 구조

```
tests/unit/
├── conftest.py
├── test_aircon_service.py               # AirconService 비즈니스 규칙
├── test_node_service.py                 # NodeService 페어링 검증/조회
├── test_hub_service.py                  # HubService 등록/해제
├── test_node_config_service.py          # NodeConfigService 명령 빌드
├── test_dashboard_aircon_router.py      # 에어컨 CRUD 4 endpoints
├── test_dashboard_pairing_router.py     # 페어링 2 endpoints
├── test_dashboard_hub_router.py         # 허브 관리 6 endpoints
├── test_device_config_router.py         # 노드 설정 + 리셋 4 endpoints
├── test_delete_aircon_usecase.py        # unpair_all → delete 오케스트레이션
├── test_pair_nodes_usecase.py           # validate → unpair_slot → pair 루프
└── test_mqtt_auto_registration.py       # MQTT 자동 등록 로직
```

### Phase별 예상 테스트 수

| Phase | Router | Service | Usecase | 기타 | 소계 |
|-------|--------|---------|---------|------|------|
| 0. MQTT 자동등록 | — | 2 | — | 3 | 5 |
| 2. 에어컨 CRUD+삭제 | 5 | 6 | 2 | — | 13 |
| 3. 노드 페어링 | 4 | 8 | 2 | — | 14 |
| 4. 허브 관리+삭제 | 7 | 6 | — | — | 13 |
| 5. 노드 설정+리셋 | 4 | 4 | — | — | 8 |
| **합계** | **20** | **26** | **4** | **3** | **~45** |

Usecase 테스트 대상 (복잡 오케스트레이션만):
- `DeleteAirconUsecase`: unpair_all → delete 순서, unpair 실패 시 롤백 없음 확인
- `PairNodesUsecase`: 다건 페어링 루프, 중간 실패 시 동작

---

## 안 하는 것

- 백엔드 담당 기존 6 dashboard endpoint 수정
- 백엔드 담당 기존 5 device endpoint 수정
- Supabase Auth / JWT 미들웨어
- 에어컨/허브 수정(PATCH) — 등록+삭제만 우선
- Overview endpoint
- Readings / Commands / Decisions / Feedback
- OTA 펌웨어 업데이트
- 배치 명령 (여러 노드 동시 설정)

---

## 의존 관계

```
Phase 1 (기반 인프라: domain model, port, adapter, migration)
    ├── Phase 0 (MQTT 자동등록 — Phase 1의 repo/service 필요)
    ├── Phase 2 (에어컨 CRUD — AirconService)
    │       └── Phase 3 (노드 페어링 — NodeService, 에어컨 있어야 의미 있음)
    ├── Phase 4 (허브 관리 — HubService + NodeService.list_unassigned)
    └── Phase 5 (노드 설정 + 리셋 — NodeConfigService + CommandService)
```

Phase 1이 선행. Phase 0, 2~5는 Phase 1 완료 후 독립 진행 가능.
실제 구현 순서: Phase 1 → Phase 0 → Phase 2 → Phase 3 → Phase 4 → Phase 5.
