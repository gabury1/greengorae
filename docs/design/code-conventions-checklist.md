# 코드 컨벤션 검증 체크리스트 (code-qa 에이전트 참조용)

tempio-server 리팩토링 diff를 검수할 때 사용하는 규칙 목록.
각 규칙은 이 레포의 실존 코드를 근거로 한다. 규칙과 코드가 어긋나면 코드가 아니라 diff를 의심하되,
규칙 자체가 낡았다고 판단되면 검수 리포트에 별도 표기한다.

---

## A. 레이어 경계 (헥사고날)

의존 방향: `adapters → application → domain`, `application → ports`, `adapters → ports`.
역방향은 전부 위반.

- [ ] **A1.** `app/core/application/` 아래 파일이 `app.core.adapters`를 import하면 위반 (HIGH).
  - 알려진 기존 위반 (리팩토링에서 제거 대상 — diff가 이를 새로 추가하거나 존치하면 지적):
    - `app/core/application/dashboard/create_store_usecase.py:3-4` — `from app.core.adapters.inbound.dto.dashboard_request import CreateStoreRequest` / `dashboard_response import StoreCreatedResponse`
    - `app/core/application/dashboard/manage_override_usecase.py:22` — `from app.core.adapters.inbound.dto.dashboard_request import CreateOverrideRequest`
  - 탐지: `grep -rn "app\.core\.adapters" app/core/application --include='*.py'`
- [ ] **A2.** `app/core/domain/` 아래 파일은 `app.core.ports`, `app.core.adapters` 둘 다 import 금지 (HIGH).
  현재 domain은 위반 0건이 기준선이다.
  - 탐지: `grep -rn "app\.core\.\(ports\|adapters\)" app/core/domain --include='*.py'`
- [ ] **A3.** 기술 라이브러리(`sqlalchemy`, `paho`, `aiomqtt`, `httpx`, `asyncpg` 등)는
  `app/core/adapters/`에서만 import 가능. `application/`, `domain/`, `ports/`에 나타나면 위반 (HIGH).
  - 탐지: `grep -rn "sqlalchemy\|paho\|aiomqtt\|httpx\|asyncpg" app/core/application app/core/domain app/core/ports --include='*.py'`
- [ ] **A4.** inbound DTO(`app/core/adapters/inbound/dto/`)는 router에서 도메인 모델/유즈케이스 입력으로 변환한 뒤 넘긴다.
  유즈케이스 시그니처에 DTO 타입이 등장하면 A1과 같은 위반.

## B. 네이밍 컨벤션

- [ ] **B1.** 유즈케이스: 클래스명 `*Usecase`, 파일명 `*_usecase.py`.
  예: `app/core/application/dashboard/create_aircon_usecase.py`, `app/core/application/mobile/get_mobile_home_usecase.py`.
  (묶음 파일 예외 존재: `dashboard_user_usecases.py` — 신규 파일은 단수 `*_usecase.py`가 기본.)
- [ ] **B2.** 포트(`app/core/ports/`)는 구현 없는 인터페이스: `ABC` + `@abstractmethod`
  (예: `app/core/ports/repository.py`, `app/core/ports/message_broker.py`의 `CommandPublisher`)
  또는 `typing.Protocol` (예: `app/core/ports/auth_repository.py`).
  포트 파일에 구현 로직·기술 import가 들어가면 위반 (MED).
- [ ] **B3.** outbound 구현체(`app/core/adapters/outbound/`)는 기술명 접두 파일명:
  `postgres_*` (예: `postgres_device_repository.py`), `mqtt_*` (예: `mqtt_publisher.py`),
  `jwt_*` (예: `jwt_auth_token_service.py`), 그 외 `in_memory_*`/`oauth_*`/`supabase_*` 패턴 준수 (MED).
- [ ] **B4.** 에러코드는 `app/common/error/errorcode/<도메인>_error_code.py`에 도메인별로 배치
  (실존: `auth_error_code.py`, `dashboard_error_code.py`, `device_error_code.py`, `infra_error_code.py`, `mobile_error_code.py`).
  `BaseErrorCode` 상속 + `(HTTPStatus, "한국어 메시지")` 튜플 형식. 유즈케이스/라우터 안에 인라인 에러 문자열·매직 status code가 생기면 위반 (MED).
- [ ] **B5.** 환경변수는 `TEMPIO_` 접두 + `app/common/config.py`의 `Settings`에 필드 등록
  (`env_prefix = "TEMPIO_"`, config.py:102). 필드 옆 `# TEMPIO_X` 주석 관례 유지.
  `os.environ`/`os.getenv` 직접 호출이 Settings 밖에 생기면 위반 (MED).

## C. 리팩토링 안전성

- [ ] **C1.** 유즈케이스 제거/병합 시 배선 3종 세트가 함께 갱신됐는지:
  1. `app/common/container.py` — `AppContainer` 필드 + `build_app_container()` 조립
  2. `app/common/dependencies.py` — `get_<usecase>()` provider
  3. 해당 router(`app/core/adapters/inbound/*_router.py`)의 `Depends(...)` 참조
  하나라도 dangling이면 부팅 실패 또는 죽은 코드 (HIGH).
  - 탐지: 삭제된 클래스명으로 `grep -rn "<ClassName>" app/ tests/`
- [ ] **C2.** 유즈케이스/모듈 이동·삭제 시 대응 테스트(`tests/unit/`, `tests/integration/`)가 함께 이동·삭제·수정됐는지.
  삭제된 프로덕션 코드를 아직 import하는 테스트가 남으면 HIGH.
- [ ] **C3.** alembic 리비전 head 단일성. `migrations/versions/`에 새 리비전이 추가된 diff라면
  `uv run alembic heads`가 head 1개인지 확인. 과거 head 분기 사례:
  `migrations/versions/20260709_0001_merge_setpoint_offset_work_order_heads.py` (MED~HIGH).
- [ ] **C4.** 위임-only 유즈케이스(도메인 서비스 한 줄 호출만 하는 껍데기)를 병합할 때,
  기존 껍데기가 하던 인증/스코프 체크·로깅이 병합처에 유실되지 않았는지 (HIGH).

## D. 회귀 위험

- [ ] **D1.** raw SQL 변경(`app/core/adapters/outbound/persistence/postgres_*.py`의
  `text(...)` 쿼리)에는 대응 통합테스트 `tests/integration/test_*_db.py`가
  존재/갱신되어야 한다
  (예: `test_postgres_device_repository_db.py`, `test_postgres_repo_temperature_range_db.py`). 없으면 HIGH.
  ※ 옛 예시였던 `postgres_repo.py`(God 저장소)는 2026-07-27에 해체돼 더 이상 없다.
- [ ] **D2.** 발행 성공 가드(sent vs reachable) 패턴 유지:
  `app/core/application/control/auto_control_usecase.py`의
  `sent == reachable` / `sent < reachable_probe` 비교와 "일부 발행 실패 시 last_occupied 미갱신 → 다음 tick 재시도" 로직
  (157-176행, 253-288행, 317-324행 부근). 리팩토링이 이 비교를 단순 `if sent:` 등으로 뭉개면 HIGH.
- [ ] **D3.** dashboard 라우트 인증: `app/core/adapters/inbound/dashboard_router.py`의
  모든 endpoint는 `Security(get_dashboard_admin_session)` 파라미터를 가진다.
  신규/이동된 dashboard endpoint에 이 dependency가 빠지면 HIGH.
  - 탐지: `@dashboard_router.<method>` 데코레이터 수와 `Security(get_dashboard_admin_session)` 수 대조.
- [ ] **D4.** MQTT publish 실패 처리: `app/core/adapters/outbound/mqtt_publisher.py`의
  재연결 1회 재시도 + `AppException(InfraErrorCode.MQTT_NOT_CONNECTED)` 전파 경로가 보존되는지 (MED).

## E. 컨벤션 리추얼 (TDD)

- [ ] **E1.** 레포 `CLAUDE.md` "기능 구현 사이클" 준수 흔적:
  신규 기능/동작 변경 diff에는 대응 테스트가 같은 diff에 포함되어야 한다
  (기능 분석 → 엣지 케이스 테스트 → RED → 구현 → GREEN).
  프로덕션 코드만 있고 테스트 0줄이면 MED, 동작 변경인데 기존 테스트 수정도 없으면 HIGH.
- [ ] **E2.** 커밋 이력이 보이는 경우: 테스트가 구현보다 먼저(또는 같은 커밋에) 들어왔는지.
  순수 이동(move-only) 리팩토링은 예외 — 단 C2를 대신 적용.
- [ ] **E3.** unrelated refactor 혼입 금지: TG-222 범위(서버 리팩토링) 밖의 기능 추가·문서 확대가
  같은 diff에 섞이면 LOW~MED로 지적.

---

## 심각도 기준

| 심각도 | 기준 |
|--------|------|
| HIGH | 런타임 장애·보안 구멍·데이터 정합성 위험·부팅 실패·레이어 역전 |
| MED | 컨벤션 위반으로 유지보수 비용 증가, 테스트 공백 |
| LOW | 스타일·범위 혼입 등 즉시 위험 없음 |
