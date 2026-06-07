from pathlib import Path


def test_memberships_schema_enforces_one_active_store_per_member():
    migration = Path("migrations/versions/20260606_0001_mvp_schema.py").read_text()
    decisions = Path("docs/database/db-physical-schema-decisions.md").read_text()

    assert "uq_memberships_active_member_one_store" in migration
    assert 'postgresql_where=sa.text("status = \'active\'")' in migration
    assert "unique(member_id) where status = 'active'" in decisions
