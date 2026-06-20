# Phase 1B — controller_state_snapshots Postgres 영속화

- 작성: Xian · 2026-06-20
- 브랜치: `feat/control-port-phase1a` (계속, 미머지·미푸시)
- 스펙: `docs/superpowers/specs/2026-06-20-algorithm-state-table-schema-proposal.md`
- 빌드 방침: 구현 Sonnet · 검수 Opus

## 되돌림 보장 (월요일 팀 합의 전까지 무영향) — 모든 태스크가 준수

- 마이그레이션은 **순수 additive**(새 테이블 1개만 생성), `downgrade()`로 drop 완비. 기존 테이블 무접촉.
- DI 기본 백엔드 = **memory** 유지. Postgres는 설정 opt-in. 런타임 기본 동작 불변.
- M2 FK(`control_decisions` 변경)는 **범위 외**(기존 테이블 변형 회피). 제안서 질문으로 남김.
- 미머지·미푸시·실DB 미적용. PR로만 은수 리뷰.

## 태스크 (의존순)

### T1 — Alembic 마이그레이션
- 파일: `migrations/versions/20260620_0001_controller_state_snapshots.py`
- `down_revision = "20260608_0001"` (현 head).
- `upgrade()`: 스펙 §3.3 그대로 — `controller_state_snapshots`(id PK, store_id FK stores, algorithm_id text, schema_version int, phase text+CHECK, state jsonb, created_at ts default now()) + 인덱스 `ix_controller_state_snapshots_store_algo_created (store_id, algorithm_id, created_at DESC)`.
- `downgrade()`: drop index + table.
- 기존 마이그레이션 헬퍼(`uuid_col`/`ts_col`/`fk`/`check`) 동일 사용. import 경로 기존 파일과 일치.

### T2 — PostgresControllerStateRepository
- 파일: `app/core/adapters/outbound/postgres_controller_state_repository.py`
- `ControllerStateRepository` port 구현. ctor: `__init__(self, engine: Engine, algorithm_id: str)` — algorithm_id **바인딩**(스펙 §5 옵션 a, port 시그니처 불변).
- `save(store_id, state)`: `state_to_dict(state)` → **INSERT 한 행**(append-only). `schema_version`/`phase`는 dict에서 꺼내 top-level 컬럼에도 기록. `state` 전체는 JSONB.
- `load(store_id)`: `WHERE store_id=:s AND algorithm_id=:a ORDER BY created_at DESC LIMIT 1` → 행 있으면 `state_from_dict(row["state"])`, 없으면 `None`.
- 패턴: `PostgresDeviceRepository` 그대로(engine 보관, `with self.engine.begin()/connect()`, `text()` 파라미터 바인딩). JSONB는 `json.dumps` 후 `cast(:state as jsonb)` 또는 psycopg JSONB 어댑테이션 — 기존 레포의 JSONB 기록 방식 따름(`reasoning`/`parameters` 쓰는 곳 참고).
- store_id는 text/uuid 캐스트 — 기존 `node_id` str/UUID 무해 캐스트 관례 따름(Phase 1A 결정).

### T3 — 설정 플래그 + DI 스왑
- `app/common/config.py` Settings: `controller_state_backend: str = "memory"` 추가(env `TEMPIO_CONTROLLER_STATE_BACKEND`).
- `app/common/container.py`: line ~157 분기. `"postgres"`면 `PostgresControllerStateRepository(repo.engine, algorithm_id=settings.control_algorithm_id)`, else 기존 `InMemoryControllerStateRepository()`. **기본 memory**.
- algorithm_id 출처: Settings에 `control_algorithm_id: str = "qp"` 추가(현 알고리즘 변종). 하드코딩 금지, 설정 경유.
- 타입: `AppContainer.controller_state_repository` 어노테이션을 port(`ControllerStateRepository`)로 일반화.

### T4 — 테스트
- **단위**(DB 무관, 항상 실행): `tests/unit/control/test_postgres_controller_state_repository.py` — FakeEngine으로 save가 INSERT(append-only, 덮어쓰기 아님) SQL 발행·load가 ORDER BY created_at DESC LIMIT 1 발행 확인. round-trip은 `state_to_dict`/`state_from_dict` 대칭 활용.
- **통합**(로컬 Postgres 있을 때만, 없으면 skip): `tests/integration/test_postgres_controller_state_repository_db.py` — 기존 `_make_engine()` skip 패턴. 실 시나리오: ① save 2회(같은 store/algo) → load가 **최신** 반환 ② append-only(행 2개 존재) ③ ControllerState round-trip 비트 동치(prediction_gain/drift/aircon_order 등) ④ 빈 상태 load=None ⑤ algorithm_id 격리(다른 algo는 안 섞임).
- 마이그레이션 정합: 통합테스트 전 `alembic upgrade head`가 새 테이블 만드는지(또는 기존 통합 셋업이 head까지 올리는지) 확인.

## 검증 (Opus 직접)
- 전체 pytest 그린(288 기준선 + 신규). 단위는 DB 없이 그린, 통합은 skip 혹은 로컬 DB서 그린.
- append-only 실증(load=최신·행 누적), 기본 백엔드 memory 불변 실증(플래그 미설정 시 기존 경로).
- 마이그레이션 additive·downgrade 왕복(upgrade→downgrade→upgrade) 검증.
- 되돌림 4보장 위배 0.
