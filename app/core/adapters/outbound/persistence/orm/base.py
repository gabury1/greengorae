"""SQLAlchemy ORM 선언적 기반 (outbound 어댑터 전용).

목적: 모든 ORM 엔티티가 상속하는 DeclarativeBase 하나를 제공한다.
     Base.metadata 는 alembic autogenerate 의 대상(target_metadata)이 될 수 있다.

⚠️ 이 모듈과 여기서 파생한 *Orm 엔티티는 adapters/outbound 안에만 존재한다.
   도메인·application·ports 는 SQLAlchemy 를 몰라야 하므로 이걸 import 하지 않는다.
   ORM 엔티티 ↔ 도메인 모델 변환은 각 리포지토리가 책임진다(_to_domain/_to_orm).
"""

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass
