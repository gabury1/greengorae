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
- `naming_convention`은 실제 DB(`pg_constraint`/`pg_indexes`)에서 관측한 이름 패턴을
  그대로 옮긴 것이다(pk_<table>, fk_<table>_<column>_<referred_table> 등) — 추측이
  아니다. 이미 `name=`을 하드코딩한 제약(CheckConstraint·UniqueConstraint·Index 전부와
  `SensorReadingRow`의 `PrimaryKeyConstraint`)은 이 규약보다 우선한다 — `pk`/`fk`/`uq`/`ix`
  템플릿에 `%(constraint_name)s` 토큰이 없어야 그렇다. alembic autogenerate가 PK/FK
  이름을 존재하지 않는 이름으로 잘못 알고 `op.drop_constraint`를 뱉는 사고를 막는다.
- 🚨 **`ck` 키를 넣지 않는다.** `%(constraint_name)s` 토큰이 들어간 템플릿은 SQLAlchemy가
  이미 있는 `name=`을 "덮어쓰기 방지 대상"이 아니라 "조합 재료"로 취급해
  `ck_aircons_rated_kw` 같은 기존 완성 이름을 `ck_aircons_ck_aircons_rated_kw`로
  이중 접두해버린다(shadow DB 대조로 실측 확인). 이 레포의 `CheckConstraint`는 전부
  이미 완성된 이름을 `name=`으로 하드코딩하므로 `ck` 컨벤션 자체가 불필요하고,
  넣으면 위 사고가 100% 재현된다.
"""

from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase

NAMING_CONVENTION = {
    "pk": "pk_%(table_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ix": "ix_%(table_name)s_%(column_0_label)s",
}


class Base(DeclarativeBase):
    """모든 ORM 엔티티가 상속하는 공통 declarative base. 이 클래스 자체는 테이블을 매핑하지 않는다."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)
