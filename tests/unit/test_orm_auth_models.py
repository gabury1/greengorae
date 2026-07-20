"""RefreshToken/StoreInvitation declarative 모델 규약 검증 (O5).

07-ORM-전환-설계.md §4-3(테이블당 1클래스·손작성 마이그레이션과 컬럼 일치)·
§5-1(락/advisory 대상은 auth 전반 — R5)을 코드로 고정한다.
`Base.metadata.create_all()`이 죽지 않는다는 것 자체가 회귀 가드다 —
`stores`가 O6(`orm/store.py`)에서 매핑돼 `StoreInvitation.store_id → stores.id`
FK가 복원됐으므로, create_all에 `stores`를 함께 넣으면 FK가 해소된다(orm/auth.py
모듈 docstring 참조). `members`/`memberships`는 O3가 이미 매핑했으므로 이
파일에서 재정의하지 않는다 — 재사용 자체가 회귀 가드다(같은 `__tablename__`을
두 번 등록하면 import 시점에 `InvalidRequestError`).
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
    # stores가 O6(orm/store.py)에서 매핑돼 store_id → stores.id FK가 복원됐다
    # (모듈 docstring 참조). created_by_member_id → members.id와 함께 두 FK가 남는다.
    fk_targets = {fk.target_fullname for fk in StoreInvitation.__table__.foreign_keys}
    assert fk_targets == {"members.id", "stores.id"}


def test_no_relationship_defined_this_migration():
    """§6: 이 마이그레이션에서 relationship() 신규 도입 = 0."""
    assert RefreshToken.__mapper__.relationships.keys() == []
    assert StoreInvitation.__mapper__.relationships.keys() == []


def test_metadata_create_all_resolves_restored_store_invitation_fk():
    """stores가 O6에서 매핑돼 store_invitations.store_id FK가 복원된 뒤에도
    create_all이 죽지 않아야 한다.

    과거엔 stores가 미매핑이라 store_id에 FK를 붙이면 `NoReferencedTableError`로
    깨졌다. 이제 stores가 같은 `Base.metadata`에 있으므로 FK 타깃이 해소되고
    create_all이 정상 동작한다 — 실 Postgres 없이 SQLite in-memory로 확인
    (포트/행위 테스트가 아니라 스키마 형태 가드). stores 자체는 JSONB 컬럼을
    가져 SQLite가 렌더 못 하므로 생성 목록엔 넣지 않는다 — store_invitations의
    `REFERENCES stores` DDL은 SQLite가 그대로 허용한다. members는 O3가 매핑한
    걸 재사용해 RefreshToken/StoreInvitation의 FK 대상으로 함께 만든다.
    """
    engine = create_engine("sqlite+pysqlite:///:memory:")
    tables = [Member.__table__, RefreshToken.__table__, StoreInvitation.__table__]
    Base.metadata.create_all(engine, tables=tables)
    Base.metadata.drop_all(engine, tables=list(reversed(tables)))
