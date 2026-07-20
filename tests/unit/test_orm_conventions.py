"""ORM 규약 가드 (O0-4).

07-ORM-전환-설계.md §4-1(select()-only)·§4-3/§4-4(엔진은 container 단독
소유)의 "검수 룰 씨앗"을 자동화한다 — 새 코드가 legacy `session.query(...)`나
`adapters/` 내부 `create_engine(...)`을 추가하면 이 테스트가 즉시 깨진다.
"""

from __future__ import annotations

from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[2] / "app"


def _iter_py_files(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*.py") if "__pycache__" not in p.parts)


def test_no_legacy_session_query_api() -> None:
    """legacy `session.query(...)` 금지 — SQLAlchemy 2.0 `select()`만 (§4-1)."""
    offenders = [
        f"{path}:{lineno}: {line.strip()}"
        for path in _iter_py_files(APP_ROOT)
        for lineno, line in enumerate(path.read_text().splitlines(), start=1)
        if ".query(" in line
    ]
    assert offenders == [], (
        "legacy session.query() 사용 금지(select()-only 규약, §4-1):\n" + "\n".join(offenders)
    )


def test_create_engine_only_in_container() -> None:
    """`create_engine(` 신규 호출은 `container.py` 단독 소유 — `adapters/` 금지 (§4-3/§4-4)."""
    adapters_root = APP_ROOT / "core" / "adapters"
    offenders = [
        f"{path}:{lineno}: {line.strip()}"
        for path in _iter_py_files(adapters_root)
        for lineno, line in enumerate(path.read_text().splitlines(), start=1)
        if "create_engine(" in line
    ]
    assert offenders == [], (
        "adapters/ 내부 create_engine( 신규 금지(엔진은 container 단독 소유, §4-3/§4-4):\n"
        + "\n".join(offenders)
    )
