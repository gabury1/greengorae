"""RefreshToken/StoreInvitation declarative 모델 규약 검증 (O5).

07-ORM-전환-설계.md §4-3(테이블당 1클래스·손작성 마이그레이션과 컬럼 일치)·
§5-1(락/advisory 대상은 auth 전반 — R5)을 코드로 고정한다.
`Base.metadata.create_all()`이 죽지 않는다는 것 자체가 회귀 가드다 —
`StoreInvitation.store_id`에 실수로 `ForeignKey("stores.id")`류를 붙이면
(대상 테이블이 아직 이 metadata에 없어) `NoReferencedTableError`로 즉시
깨진다(orm/auth.py 모듈 docstring 참조). `members`/`memberships`는 O3가 이미
매핑했으므로 이 파일에서 재정의하지 않는다 — 재사용 자체가 회귀 가드다
(같은 `__tablename__`을 두 번 등록하면 import 시점에 `InvalidRequestError`).
"""

from __future__ import annotations

from sqlalchemy import create_engine

from app.core.adapters.outbound.persistence.orm.auth import RefreshToken, StoreInvitation
from app.core.adapters.outbound.persistence.orm.base import Base
from app.core.adapters.outbound.persistence.orm.dashboard_user import Member


def test_refresh_token_table_matches_migration_columns():
    columns = {c.name for c in RefreshToken.__table__.columns}
    assert columns == {
        "id",
        "member_id",
        "expires_at",
        "revoked_at",
        "created_at",
    }
    assert RefreshToken.__table__.c.id.primary_key
    assert not RefreshToken.__table__.c.member_id.nullable
    assert not RefreshToken.__table__.c.expires_at.nullable
    assert RefreshToken.__table__.c.revoked_at.nullable
    fk_targets = {fk.target_fullname for fk in RefreshToken.__table__.foreign_keys}
    assert fk_targets == {"members.id"}


def test_store_invitation_table_matches_migration_columns():
    columns = {c.name for c in StoreInvitation.__table__.columns}
    assert columns == {
        "id",
        "store_id",
        "code_hash",
        "invite_role",
        "expires_at",
        "revoked_at",
        "used_at",
        "created_by_member_id",
        "created_at",
    }
    assert StoreInvitation.__table__.c.id.primary_key
    assert not StoreInvitation.__table__.c.store_id.nullable
    assert not StoreInvitation.__table__.c.code_hash.nullable
    assert not StoreInvitation.__table__.c.invite_role.nullable
    assert not StoreInvitation.__table__.c.expires_at.nullable
    assert StoreInvitation.__table__.c.revoked_at.nullable
    assert StoreInvitation.__table__.c.used_at.nullable
    assert StoreInvitation.__table__.c.created_by_member_id.nullable
    # store_id는 stores가 아직 미매핑이라 FK가 없어야 한다(모듈 docstring 참조).
    # created_by_member_id → members.id만 FK로 남는다.
    fk_targets = {fk.target_fullname for fk in StoreInvitation.__table__.foreign_keys}
    assert fk_targets == {"members.id"}


def test_no_relationship_defined_this_migration():
    """§6: 이 마이그레이션에서 relationship() 신규 도입 = 0."""
    assert RefreshToken.__mapper__.relationships.keys() == []
    assert StoreInvitation.__mapper__.relationships.keys() == []


def test_metadata_create_all_does_not_need_unmapped_stores_table():
    """stores가 이 Base.metadata에 없어도 create_all이 죽지 않아야 한다.

    store_id에 문자열 ForeignKey를 잘못 붙이면 여기서 NoReferencedTableError로
    즉시 드러난다 — 실 Postgres 없이 SQLite in-memory로 검증(포트/행위
    테스트가 아니라 스키마 형태 가드). members는 O3가 매핑한 걸 재사용해
    RefreshToken/StoreInvitation의 FK 대상으로 함께 만든다.
    """
    engine = create_engine("sqlite+pysqlite:///:memory:")
    tables = [Member.__table__, RefreshToken.__table__, StoreInvitation.__table__]
    Base.metadata.create_all(engine, tables=tables)
    Base.metadata.drop_all(engine, tables=list(reversed(tables)))
