# 알고리즘 상태 테이블 스키마 제안서 (controller_state_snapshots)

- 작성: Xian (임준현) · 2026-06-20
- 대상: 은수 (서버/DB 오너) 검토용
- 맥락: M1(`controller_states` 부재) 해소 + Phase 1B 영속화 계약 + 알고리즘 분석 대시보드의 데이터 소스
- 관련: `docs/superpowers/plans/2026-06-19-tempio-control-port-phase1a.md`, `greengorae_control.serialization`

---

## 1. 왜 필요한가

Phase 1A에서 `decide()` 파이프라인은 end-to-end로 돌지만, `ControllerState`(W·drift·온라인학습 상태 = **알고리즘의 뇌**)가 **메모리 어댑터**(`InMemoryControllerStateRepository`)에 산다 → **재시작하면 휘발**. 그래서:

1. **제어 루프**가 재시작 시 학습된 W를 잃고 seed로 리셋됨 (Phase 1B가 풀어야 할 본래 문제).
2. **알고리즘 대시보드**(setpoint 설정 / W값 조회 / 유지보수 분석)가 읽을 **durable한 데이터가 없음**.

`control_policies.parameters`(jsonb)는 정적 config용이지, 매 사이클 진화하는 학습상태용이 아니다. → 전용 테이블 필요. 이게 M1이다.

## 2. 핵심 결정 (이번 합의)

| 항목 | 결정 | 근거 |
|---|---|---|
| **append-only 스냅샷 로그** | 매 사이클(5분) **새 행 insert**. 덮어쓰기 X | W 수렴/발산 **궤적**을 보존해야 유지보수 분석 가능. `created_at` = 스냅샷 시각. 제어 루프는 "최신 행" 로드 |
| **`store_id` 포함** | 테이블에 store_id 차원 추가 | W는 매장별 M×N 행렬. algorithm_id만으론 "어느 매장 W"가 안 잡힘 |
| **`algorithm_id`** | 알고리즘 변종 식별 (실험단계 여러 알고리즘 A/B) | `(store_id, algorithm_id)`로 매장×변종 시계열 분리 |
| **W 등 중요데이터 = JSONB 묶음** | `state` jsonb 컬럼에 `state_to_dict()` 전체 | 실험단계 상태 shape 미확정 → 컬럼 못박으면 churn. JSON이 정답 |
| **hot 필드 일부만 승격** | `schema_version`·`phase`만 top-level, 나머지 JSON 유지 | 마이그레이션 가드·운영 필터는 자주 쓰임. 그 외는 안정화 후 승격 |

## 3. 테이블 정의

### 3.1 컬럼

| 컬럼 | 타입 | 제약 | 의미 |
|---|---|---|---|
| `id` | uuid | PK | 서러게이트 키 |
| `store_id` | uuid | NOT NULL, FK `stores.id` | 매장 (W의 M×N 차원 귀속) |
| `algorithm_id` | text | NOT NULL | 알고리즘 변종 라벨 (`'qp'`, `'pd'`, …) |
| `schema_version` | int | NOT NULL | = `state.schema_version`. JSON 마이그레이션 가드 |
| `phase` | text | NOT NULL, CHECK | `'PROBING'` / `'IDENTIFIED'` / `'CONTROLLING'` (콜드스타트 단계, 운영 필터) |
| `state` | jsonb | NOT NULL | `state_to_dict(state)` 전체 (아래 §4) |
| `created_at` | timestamptz | NOT NULL, default `now()` | **스냅샷 시각** (= 사이클 시각) |

> `updated_at` 없음 — append-only라 행은 불변. `created_at`이 스냅샷 시각이자 정렬 키.

### 3.2 인덱스

```
ix_controller_state_snapshots_store_algo_created
  ON controller_state_snapshots (store_id, algorithm_id, created_at DESC)
```

- **최신 로드**(제어 루프): `WHERE store_id=? AND algorithm_id=? ORDER BY created_at DESC LIMIT 1` — 인덱스 첫 행.
- **궤적 조회**(대시보드): 같은 인덱스로 range scan.

### 3.3 Alembic 마이그레이션 (은수 헬퍼 컨벤션)

```python
op.create_table(
    "controller_state_snapshots",
    sa.Column("id", uuid_col(), nullable=False),
    sa.Column("store_id", uuid_col(), nullable=False),
    sa.Column("algorithm_id", sa.Text(), nullable=False),
    sa.Column("schema_version", sa.Integer(), nullable=False),
    sa.Column("phase", sa.Text(), nullable=False),
    sa.Column("state", postgresql.JSONB(), nullable=False),
    sa.Column("created_at", ts_col(), nullable=False, server_default=sa.text("now()")),
    fk("store_id", "stores.id", "fk_controller_state_snapshots_store_id_stores"),
    sa.PrimaryKeyConstraint("id", name="pk_controller_state_snapshots"),
    check("ck_controller_state_snapshots_phase",
          "phase in ('PROBING', 'IDENTIFIED', 'CONTROLLING')"),
)
op.create_index(
    "ix_controller_state_snapshots_store_algo_created",
    "controller_state_snapshots",
    ["store_id", "algorithm_id", sa.text("created_at DESC")],
)
```

## 4. `state` JSONB 내용 (= `state_to_dict()`, 패키지가 이미 생성)

직렬화 코드(`greengorae_control/serialization.py`)가 이미 이 dict를 뱉는다. **새로 만들 게 아니라 그대로 JSONB에 넣으면 됨**:

```jsonc
{
  "schema_version": 1,
  "phase": "CONTROLLING",
  "aircon_order": ["<aircon_id>", ...],   // 배열 행순서 ↔ 물리 AC id (W 해석에 필수)
  "zone_order":   ["<zone_id>", ...],     // 배열 열순서 ↔ 물리 zone id
  "prediction_gain": [[...], ...],        // ★ (N,M) = W (A_step), qp 예측 gain — "W값 조회"의 본체
  "drift": [...],                          // (N,) drift observer
  "previous_temperatures": [...] | null,
  "last_command": [...],                   // (M,) u warm-start
  "actuator_latch": [bool, ...],
  "command_hysteresis": [...],
  "disturbance_coeffs": { "ambient": [...], "solar": [...], "internal": [...] },
  "excitation_buffer": [[...], ...],
  "online_previous": { "temperatures": [...], "ambient": 0.0, "occupied": true } | null,
  "update_counters": { "applied": 0, "skipped": 0 }
}
```

- **`prediction_gain` = W**. 대시보드 "W값 조회"는 이 필드를 읽어 `aircon_order × zone_order` 라벨로 히트맵 렌더.
- `aircon_order`/`zone_order` 덕분에 **배열 인덱스 → 물리 id 매핑이 자기완결적**(테이블 join 없이 W 해석 가능).
- pickle 금지(JSON-able). round-trip은 `state_from_dict()`로 대칭 복원.

## 5. 읽기/쓰기 계약 (Phase 1B 어댑터)

`ControllerStateRepository` port:

```python
def load(self, store_id: str) -> Optional[ControllerState]: ...
def save(self, store_id: str, state: ControllerState) -> None: ...
```

- **`save`** = `INSERT` 한 행 (append-only). `state_to_dict()` → JSONB, `phase`/`schema_version`은 dict에서 꺼내 top-level에도 기록.
- **`load`** = 최신 1행 → `state_from_dict()` → `ControllerState`. (없으면 `None` → cold-start seed)

> ⚠️ **포트 변경 1건 필요**: 현 시그니처에 `algorithm_id`가 없다. append-only + 변종 구분을 하려면 어댑터가 algorithm_id를 알아야 함. 두 선택지:
> - (a) 어댑터를 **algorithm_id 바인딩으로 생성** (DI에서 현재 돌리는 변종 주입) — port 시그니처 불변, 가장 가벼움. **추천.**
> - (b) port에 `algorithm_id` 인자 추가 — 멀티 변종 동시구동 시 명시적.

## 6. M1 / M2 와의 관계

- **M1 (controller_states 부재)** → 이 테이블이 해소. ✅
- **M2 (per-aircon `control_decisions` vs per-store joint `decide()`)** → 이 테이블이 **per-store 공유 상태(W·근거)**를 담으므로, 기존 `control_decisions`(per-aircon)는 그대로 두고 **이 스냅샷을 가리키는 nullable FK 하나만 추가**하면 깔끔하게 연결됨:

  ```
  control_decisions.controller_state_snapshot_id  uuid NULL  FK controller_state_snapshots.id
  ```

  → "이 에어컨 결정은 어느 매장-joint W 스냅샷에서 나왔나"가 추적됨. per-aircon 행에 W를 중복 저장할 필요 없음(M2가 짚은 "공유 근거 저장 위치" 문제 해소). **이 FK 추가는 선택 — 은수 결정.**

## 7. 대시보드 쿼리 예시 (이 스키마가 바로 푸는 것)

```sql
-- 현재 W (최신 스냅샷)
SELECT state->'prediction_gain', state->'aircon_order', state->'zone_order'
FROM controller_state_snapshots
WHERE store_id = :store AND algorithm_id = :algo
ORDER BY created_at DESC LIMIT 1;

-- W 수렴 궤적 (drift_norm 추이 등 — 유지보수 분석)
SELECT created_at, phase, state->'drift', state->'update_counters'
FROM controller_state_snapshots
WHERE store_id = :store AND algorithm_id = :algo AND created_at > now() - interval '7 days'
ORDER BY created_at;

-- 알고리즘 변종 비교 (실험단계 A/B)
SELECT algorithm_id, count(*), max(created_at)
FROM controller_state_snapshots
WHERE store_id = :store GROUP BY algorithm_id;
```

## 8. 데이터량 / 보존

- append-only = **288 행/매장/일** (5분 사이클). 매장 1개 ~10.5만 행/년.
- 실험단계(소수 매장)는 무시 가능. 운영 확장 시:
  - 옵션 A: 시간 경과 스냅샷 **다운샘플**(예: 7일 지나면 1시간당 1행 유지).
  - 옵션 B: 파티셔닝(`created_at` 월 단위) — 나중.
- **지금 결정 불요**, 백로그로만 기록.

## 9. 은수에게 묻는 열린 질문

1. **테이블명**: `controller_state_snapshots`(append-only 명시) vs `controller_states`(M1 표기). → 어댑터/포트는 `ControllerStateRepository`라 둘 다 호환. 선호?
2. **`algorithm_id` 타입**: 지금은 text 라벨(`'qp'`)로 충분. 변종 메타(생성시각·config·설명)를 별도 `algorithms` 레지스트리 테이블로 정규화할지(= FK)? → 실험단계엔 text, 안정화 후 승격이 내 추천.
3. **`phase` top-level 승격** 동의? (JSON 안에도 있지만 운영 필터용 중복) — 아니면 JSON만?
4. **M2 링크** (§6의 `control_decisions.controller_state_snapshot_id` FK) 지금 추가 vs 나중?
5. **포트 algorithm_id 주입** §5의 (a)/(b) 중 선호?

---

## 10. 합의되면 따라오는 것 (대시보드까지의 경로)

```
[이 제안서 합의]  ← 지금
   → Phase 1B: PostgresControllerStateRepository (이 테이블로 save/load, 메모리 어댑터 무수정 교체)
   → 대시보드 읽기뷰: W 히트맵 · drift 궤적 · 변종 비교 (위 §7 쿼리)
   → 대시보드 쓰기뷰: per-store setpoint (control_policies 연결, confirm/안전게이트) ← 나중
```

이 테이블 정의가 곧 **Phase 1B 영속화 계약**이자 **대시보드 데이터 소스**다. 여기만 못박으면 나머진 거의 기계적으로 따라온다.
