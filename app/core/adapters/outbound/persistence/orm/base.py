"""ORM 공통 declarative Base + 저장소 규약. 테이블은 매핑하지 않는다."""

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
