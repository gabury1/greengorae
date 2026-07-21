"""ORM 공통 declarative Base + 저장소 규약. 테이블은 매핑하지 않는다.

- 엔티티 경계: ORM 엔티티는 outbound 안에서만 정의·사용한다. 포트·도메인·inbound
  어디서도 이 패키지를 import하지 않는다 — 밖으로 새면(포트 반환타입 노출 등)
  유즈케이스가 세션에 묶여 detached/lazy-load 문제가 난다. 금지.
- select()-only: SQLAlchemy 2.0 `session.execute` + `select(...)`만 쓴다. legacy
  `.query` API 전면 금지 — async 승격 시 `execute` → `await execute` 기계 치환으로
  끝나도록(드라이버가 이미 psycopg3). `tests/unit/test_orm_conventions.py`가 새
  `.query`/adapters 내 `create_engine` 직접 호출을 자동 차단한다.
- 엔진/Session 수명: 엔진·`sessionmaker`는 `app/common/container.py`가 단독 소유한다
  (어댑터는 자체 엔진 생성 안 함). repo 메서드 하나 = Session 하나
  (open → commit/rollback → close) — "메서드=트랜잭션" 경계 보존.
- `relationship()`은 신규로 추가하지 않는다(read는 raw 유지). `runtime` 스키마
  테이블은 `__table_args__ = {"schema": "runtime"}`로 명시해 마이그레이션과 일치.
"""

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """모든 ORM 엔티티가 상속하는 공통 declarative base. 이 클래스 자체는 테이블을 매핑하지 않는다."""
