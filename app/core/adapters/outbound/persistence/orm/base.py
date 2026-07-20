"""ORM 공통 Base + select()-only 규약 (O0-4).

근거: 07-ORM-전환-설계.md §4-1(sync/select()-only), §4-2(엔티티 경계),
§4-3(declarative 모델 배치), §4-4(엔진/Session 수명).

## 엔티티 경계 규약 (§4-2, §4-3)
- ORM 엔티티는 `app/core/adapters/outbound/orm/` 안에서만 정의한다. 포트
  (`ports/`)·도메인(`domain/models/`)·inbound 어디서도 이 패키지를 import하지
  않는다 — ORM 엔티티가 outbound 밖으로 새면(포트 반환타입으로 노출 등)
  유즈케이스가 세션에 묶여 detached/lazy-load 문제가 생긴다. 금지.
- 테이블당 1클래스, `__tablename__` 지정. `runtime` 스키마 테이블
  (`sensor_reports`, `command_logs`)은 `__table_args__ = {"schema": "runtime"}`로
  명시해 손작성 마이그레이션과 정확히 일치시킨다.
- `relationship()`은 §6의 3조건(AND: 온전 엔티티 반환 · 유한 순회 ·
  write/identity-map 필요)을 통과한 경우에만 추가한다. 이번 마이그레이션
  범위에서 통과분은 0 — 신규 `relationship()` 없음.

## select()-only 규약 (§4-1)
SQLAlchemy 2.0 스타일 `session.execute` + `select(...)`만 사용한다. legacy
`Query` API — `session` 뒤에 `.query` 메서드 호출 — 는 전면 금지한다.
이렇게 하면 나중에 async로 승격할 때 `session.execute(...)` →
`await session.execute(...)` 기계적 치환만으로 끝난다(드라이버가 이미
psycopg3라 async 엔진/세션 승격에 저비용).

가드: `tests/unit/test_orm_conventions.py`가 `app/` 전역에 새 legacy
`.query` 호출 등장과 `adapters/`에 새 `create_engine` 직접 호출 등장을
자동으로 차단한다(이 규약을 코드리뷰 눈에만 의존하지 않게).

## 엔진/Session 수명 (§4-4)
엔진과 `sessionmaker`는 `app/common/container.py`가 단독 소유한다(어댑터가
자체 엔진 생성 함수를 호출하지 않는다). repo 메서드 하나 = Session 하나
(open → commit/rollback → close) — 현행 "메서드=트랜잭션" 경계를 그대로
보존한다.
"""

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """모든 ORM 엔티티(O1의 `WorkOrder`/`WorkOrderDevice` 등)가 상속하는
    공통 declarative base. 이 클래스 자체는 어떤 테이블도 매핑하지 않는다
    — 테이블별 모델은 O1부터 슬라이스 단위로 이 패키지에 추가된다.
    """
