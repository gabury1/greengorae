from pathlib import Path


def test_memberships_schema_enforces_one_active_store_per_member():
    migration = Path("migrations/versions/20260606_0001_mvp_schema.py").read_text()
    decisions = Path("docs/database/db-physical-schema-decisions.md").read_text()

    assert "uq_memberships_active_member_one_store" in migration
    assert 'postgresql_where=sa.text("status = \'active\'")' in migration
    assert "unique(member_id) where status = 'active'" in decisions


def test_memberships_schema_allows_multiple_active_owners_per_store():
    migrations = "\n".join(
        path.read_text()
        for path in sorted(Path("migrations/versions").glob("*.py"))
    )
    schema_smoke = Path("scripts/db_schema_smoke.py").read_text()
    expected_indexes_block = schema_smoke.split("FORBIDDEN_INDEXES", 1)[0]

    assert "uq_memberships_active_owner_per_store" in migrations
    assert "op.drop_index(_INDEX_NAME, table_name=\"memberships\")" in migrations
    assert '"memberships": {"uq_memberships_active_owner_per_store"}' not in expected_indexes_block
    assert "FORBIDDEN_INDEXES" in schema_smoke
