from pathlib import Path


def test_memberships_schema_allows_member_active_in_multiple_stores():
    """회원당 활성 매장 1곳 제약이 되살아나지 않는지 래칫으로 못박는다.

    다점포 점주·겸직이 정상 운영이라 20260728_0001에서 철거했다. 같은 (회원, 매장) 쌍의
    중복 행은 `uq_memberships_member_id_store_id`가 계속 막는다.
    """
    migrations = "\n".join(path.read_text() for path in sorted(Path("migrations/versions").glob("*.py")))
    decisions = Path("docs/database/db-physical-schema-decisions.md").read_text()
    schema_smoke = Path("scripts/db_schema_smoke.py").read_text()

    assert "uq_memberships_active_member_one_store" in migrations
    assert "20260728_0001" in migrations
    assert "uq_memberships_active_member_one_store" in schema_smoke.split("FORBIDDEN_INDEXES", 1)[1]
    assert "`unique(member_id) where status = 'active'`는 `20260728_0001`에서 제거한다" in decisions


def test_memberships_schema_allows_multiple_active_owners_per_store():
    migrations = "\n".join(path.read_text() for path in sorted(Path("migrations/versions").glob("*.py")))
    schema_smoke = Path("scripts/db_schema_smoke.py").read_text()
    expected_indexes_block = schema_smoke.split("FORBIDDEN_INDEXES", 1)[0]

    assert "uq_memberships_active_owner_per_store" in migrations
    assert 'op.drop_index(_INDEX_NAME, table_name="memberships")' in migrations
    assert '"memberships": {"uq_memberships_active_owner_per_store"}' not in expected_indexes_block
    assert "FORBIDDEN_INDEXES" in schema_smoke
