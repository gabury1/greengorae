# TG-192 설치 작업(work order) 관리 — 설계 스펙

- 날짜: 2026-07-06 / 작성: leejhy 세션
- 근거: 설치 프로세스 SOP(`tgates-team/memory/product/greengorae/ops/install-process-sop.md`), Linear TG-192
- 범위: DB 신규 엔티티 + BE CRUD + web-dashboard 화면

## 배경

설치 SOP 2단계(사무실 하드웨어 할당)에서 운영이 "설치 작업서"를 만들고, 3단계(설치일)에서 설치기사가 현장 설치 후 **수동 "완료" 버튼**으로 작업을 닫는다. 완료 시 매장이 `ONBOARDING → ACTIVE`로 전환되어 자동제어가 가동된다. 현재 테이블·API·화면 전무(2026-07-06 실측).

## 확정 요구사항 (사용자 결정)

| 항목 | 결정 |
|---|---|
| 설치기사 | 자유텍스트(`installer_name` + 연락처 선택) — 계정/역할 시스템 없음 |
| 장치묶음 | FK 조인 테이블(`work_order_devices`) — MAC 스냅샷 아님 |
| 상태 | `SCHEDULED` / `COMPLETED` / `CANCELED` 3개 |
| 화면 | 전역 "설치 작업" 목록 페이지 + 매장 상세에서 생성 |
| 완료 처리 | 수동 버튼, 같은 트랜잭션에서 매장 `ONBOARDING→ACTIVE` 전환(멱등) |

## 1. 데이터 모델 — Alembic `20260706_0001_add_work_orders`

```
work_orders
  id              UUID PK (uuid7)
  store_id        UUID NOT NULL FK → stores.id
  installer_name  TEXT NOT NULL
  installer_phone TEXT NULL
  scheduled_date  DATE NOT NULL
  status          TEXT NOT NULL DEFAULT 'SCHEDULED'
                  CHECK (status IN ('SCHEDULED','COMPLETED','CANCELED'))
  note            TEXT NULL
  completed_at    TIMESTAMPTZ NULL
  created_at / updated_at TIMESTAMPTZ

work_order_devices
  id              UUID PK
  work_order_id   UUID NOT NULL FK → work_orders.id ON DELETE CASCADE
  device_kind     TEXT NOT NULL CHECK (device_kind IN ('HUB','NODE'))
  hub_id          UUID NULL FK → hubs.id ON DELETE SET NULL
  node_id         UUID NULL FK → nodes.id ON DELETE SET NULL
  mac_address     TEXT NOT NULL   -- 배정 시점 스냅샷 (장치 삭제돼도 이력 유지)
  name            TEXT NULL       -- 배정 시점 스냅샷
  CHECK (device_kind = 'HUB' AND node_id IS NULL
      OR device_kind = 'NODE' AND hub_id IS NULL)
  부분 UNIQUE (work_order_id, hub_id) WHERE hub_id IS NOT NULL
  부분 UNIQUE (work_order_id, node_id) WHERE node_id IS NOT NULL
  INDEX (work_order_id), (hub_id) WHERE NOT NULL, (node_id) WHERE NOT NULL
```

work_orders 추가: `canceled_at TIMESTAMPTZ NULL`(감사 대칭), 인덱스 `(status, scheduled_date)` + `(store_id)`. 모든 UPDATE는 `updated_at = now()`를 명시.

- 컨벤션: raw SQL `op.create_table`, CHECK 제약(enum 미사용), `uuid_col()/ts_col()/fk()` 헬퍼, 파일명 `YYYYMMDD_NNNN_*` — `20260705_0001_add_aircon_zone_influence` 뒤에 체이닝.
- **적용 금지**: 기존 미적용 마이그레이션과 동일하게 `alembic upgrade`는 실행하지 않는다. 라이브 DB 적용은 사람이 결정.
- 장치 삭제 시 조인 행만 CASCADE 제거, 작업서 본체는 유지.

## 2. BE API — `dashboard_router` (admin 인증 동일)

| Method | Path | 동작 |
|---|---|---|
| POST | `/dashboard/stores/{store_id}/work-orders` | 생성: installer_name(필수), installer_phone, scheduled_date(필수), note, device_ids(hub/node UUID 목록) |
| GET | `/dashboard/work-orders?status=&store_id=` | 전역 목록 — 매장명·장치 수 포함 |
| GET | `/dashboard/work-orders/{id}` | 상세 — 장치 목록(타입·MAC·상태 포함) |
| POST | `/dashboard/work-orders/{id}/complete` | 완료: status=COMPLETED, completed_at 기록 + 매장 ONBOARDING→ACTIVE (단일 트랜잭션) |
| POST | `/dashboard/work-orders/{id}/cancel` | 취소: status=CANCELED |

규칙:
- 완료/취소는 `SCHEDULED` 상태에서만 — 아니면 409.
- 매장이 이미 `ACTIVE`면 상태 그대로(멱등 전환). `INACTIVE/ARCHIVED`면 전환하지 않고 완료만 기록.
- 생성 검증: hub는 해당 매장 소속이어야 하고, node는 소속 hub가 해당 매장 소속이면 허용(에어컨 페어링 여부는 묻지 않음 — 페어링 전 노드도 설치 대상일 수 있음). 존재하지 않는 장치는 `HUB_NOT_FOUND`/`NODE_NOT_FOUND`(404), 존재하지만 매장 불일치는 `WORK_ORDER_DEVICE_NOT_IN_STORE`(422). 매장 없으면 404.
- 입력 강화(codex 반영): `installer_name` strip 후 1~100자, `installer_phone` 최대 32자, `note` 최대 500자, `hub_ids/node_ids`는 `default_factory=list`. 목록 `status` 필터는 Literal enum(오타 422 자동화), `limit` 기본 50·최대 200.

### codex 설계 검토 (2026-07-06, 세션 019f35d0)

채택: 장치 스냅샷 컬럼(device_kind/mac/name) + FK `SET NULL`(이력 보존), FK 인덱스, 부분 unique, `canceled_at`, `(status, scheduled_date)` 인덱스, DTO 길이 제한, status Literal, limit, 에러 세분화.

Phase A 적대검증(challenge, 2026-07-06): 채택 — 장치 id 목록 `max_length=200` 캡(트랜잭션 고갈 차단), DB CHECK 심층방어(installer_name 빈값 금지+100자, phone 32자, note 500자). 기각 — 커서 페이지네이션(파일럿 <200건), 목록 기본 정렬 변경(FE 기본 status=SCHEDULED 필터로 해소), CI 통합테스트 상시 실행(CI에 Postgres 없음 — 별도 과제).

> **추기(2026-07-22)**: 위 기각 사유 중 "CI에 Postgres 없음"은 **더 이상 사실이 아니다.** `ci-cd.yml`의 `test` job에 `services.postgres`(postgres:17-alpine)가 있고, 2026-07-22 `TEMPIO_REQUIRE_DB=1` 도입으로 DB 미가용이 skip이 아니라 실패가 됐다. 즉 "별도 과제"는 집행됐다. **위 문장은 그 시점의 판단 기록이므로 고쳐 쓰지 않고 여기 추기로 남긴다.**

Phase B 적대검증(challenge, 2026-07-06): 3건 전부 채택 — ① 결과 detail을 커밋 후가 아닌 같은 트랜잭션에서 조회(`_fetch_detail` 공유 — "상태 전이됐는데 500→재시도 409" 경로 제거) ② 승격 시 매장 row `FOR UPDATE` 잠금 후 결정적 store_status 계산 ③ 동시 complete-vs-cancel 스레드 레이스 통합테스트(W11 — 정확히 하나만 OK).

기각(근거 기록): ① 매장당 SCHEDULED 1개 제약 — 추가설치(2차 방문) 허용이 스펙 ② `scheduled_date`→timestamptz — 파일럿 운영은 날짜 단위 ③ ARCHIVED 매장 완료 409 — 완료 기록은 남기고 승격만 생략(멱등 승격 규칙 유지) ④ complete 시점 장치 재검증 — 작업서는 "설치 지시·수행 기록"이지 현재 상태 단언이 아님(스냅샷으로 의미 고정) ⑤ 생성 검증 단일 SQL(TOCTOU 방지) — 관리자 전용 API + 파일럿 규모에서 수용, usecase 계층 검증 유지(테스트 용이) ⑥ `can_complete/can_cancel` 응답 필드 — FE가 status로 파생 가능.
- 계층: DTO(`dto/dashboard_request.py`·`dashboard_response.py`) → usecase(`application/dashboard/`) → port(`ports/repository.py`) → `adapters/outbound/postgres_repo.py` raw SQL. 기존 `create_store`/`register_hub` 패턴 복제.

## 3. web-dashboard

- **전역 페이지** `/(dashboard)/work-orders`: 테이블(매장/설치기사/예정일/장치 수/상태) + 상태 필터, 행 액션 완료/취소(확인 다이얼로그 — 완료 시 "매장이 가동(ACTIVE) 시작" 안내).
- **매장 상세**: "설치 작업" 카드 — 해당 매장 작업서 목록 + 생성 버튼 → 모달(설치기사/연락처/예정일/메모 + 매장 매핑 장치 체크박스 목록, 기본 전체 선택).
- 배선: BFF route `app/api/dashboard/work-orders/**` → `tempioFetch` 데이터 함수(`src/lib/api/index.ts`) + mapper(`mappers.ts`) + 타입(`types.ts`). mock 모드 fixture 추가. 기존 `store-create-modal` 패턴 복제.

## 4. 에러·테스트

- BE: 기존 응답 envelope, 에러코드는 `dashboard_error_code.py` 결 따라 추가(404/409/422).
- FE: `Result` err → 토스트. 완료 실패 시 화면 상태 변화 없음.
- 테스트(TDD 사이클 준수):
  - BE 유닛: usecase(fake repo) — 생성 검증, 완료 시 ACTIVE 전환·멱등·409, 취소 규칙 / 라우터 — 입력검증·인증.
  - BE 통합: `postgres_repo` — 테이블 CRUD, 완료 트랜잭션 원자성.
  - FE: mapper 유닛 + 모달·목록 컴포넌트(Vitest).

## 5. 진행 방식 (사용자 지시)

한 번에 다 구현하지 않고 **기능 단위로 사용자 검사 후 다음 단계 진행**:

1. **DB 마이그레이션 + BE 생성/목록/상세** → 테스트 결과·API 예시로 검사
2. **BE 완료/취소 + ACTIVE 전환** → 테스트 결과로 검사
3. **대시보드 전역 목록 페이지** → `drafts/` + 로컬 URL로 시각 확인
4. **매장 상세 생성 모달 + 배선 마무리** → drafts/로컬 URL로 확인

UI는 각 단계에서 draft를 만들어 로컬 URL로 보여주고 승인 후 소스에 반영한다.

작업 환경: `be/.worktrees/tg-192` (브랜치 `feature/tg-192`) — 다른 세션이 쓰는 `feature/tg-195` dirty tree와 격리. web-dashboard는 UI 단계 진입 시 별도 브랜치 생성.

## 범위 밖 (YAGNI)

- 설치기사 계정/권한(installer role) — 자유텍스트로 충분, 필요 시 FK 승격
- 설치 체크리스트 구조화(SOP 백로그 #7) — note 필드로 대체, 추후 흡수
- `IN_PROGRESS` 상태, 작업서 수정(edit) API — 취소 후 재생성으로 대체
- **삭제(DELETE) API/버튼 — 없음(사용자 확정, 게이트③ 문답)**: 작업서는 설치 이력 기록이라 지우지 않고 취소(CANCELED)로 닫는다. 잘못 만든 건도 취소로 처리, 목록은 상태 필터로 가린다.
