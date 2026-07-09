from __future__ import annotations

import importlib.util
import inspect
from pathlib import Path


def test_store_default_policy_backfill_migration_exists_after_current_head():
    path = (
        Path(__file__).resolve().parents[2]
        / "migrations"
        / "versions"
        / "20260710_0001_backfill_store_default_control_policies.py"
    )
    assert path.is_file()

    spec = importlib.util.spec_from_file_location("store_default_policy_backfill", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    assert module.revision == "20260710_0001"
    assert module.down_revision == "20260709_0002"

    upgrade_source = inspect.getsource(module.upgrade).lower()
    assert "insert into control_policies" in upgrade_source
    assert "from stores" in upgrade_source
    assert "not exists" in upgrade_source
    assert "aircon_id is null" in upgrade_source
    assert "24.00" in upgrade_source
    assert "26.00" in upgrade_source
    assert "25.00" in upgrade_source
