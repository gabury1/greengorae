"""ORM 규약 가드 (O0-4).

07-ORM-전환-설계.md §4-1(select()-only)·§4-3/§4-4(엔진은 container 단독
소유)의 "검수 룰 씨앗"을 자동화한다 — 새 코드가 legacy `session.query(...)`나
`adapters/` 내부 `create_engine(...)`을 추가하면 이 테스트가 즉시 깨진다.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[2] / "app"
PYPROJECT_PATH = Path(__file__).resolve().parents[2] / "pyproject.toml"
PERSISTENCE_ROOT = APP_ROOT / "core" / "adapters" / "outbound" / "persistence"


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
    assert offenders == [], "legacy session.query() 사용 금지(select()-only 규약, §4-1):\n" + "\n".join(
        offenders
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


def test_persistence_repository_contract_nodes_match_files() -> None:
    """persistence/의 `postgres_*.py` 저장소 파일 수 == importlinter 독립성 계약의
    `modules` 노드 수 (드리프트 래칫).

    새 저장소 파일을 만들고 "Postgres 저장소 어댑터는 서로 무관하다 (파일 단위)" 계약의
    `modules`에 추가하는 걸 빠뜨리면, 그 신설 저장소는 독립성 계약 검사 대상에서 아예
    빠져 다른 저장소를 마음대로 import해도 `lint-imports`가 초록으로 나온다. 이 테스트가
    그 구멍을 막는다 — 파일 수와 노드 수가 어긋나는 순간 빨개진다.

    `postgres_*_repository.py`가 아니라 `postgres_*.py`로 잡는다 — `postgres_schema_readiness.py`처럼
    `_repository` 접미사가 없는 저장소 파일도 있다(이미 계약 노드에 들어있다). `persistence/`
    안에서 `postgres_` 접두사는 저장소 어댑터 파일에만 쓰인다(dev_seed·row_converters·orm/*
    같은 공유 헬퍼는 접두사가 없다).
    """
    repo_files = sorted(p.stem for p in PERSISTENCE_ROOT.glob("postgres_*.py"))

    pyproject = tomllib.loads(PYPROJECT_PATH.read_text())
    contracts = pyproject["tool"]["importlinter"]["contracts"]
    contract = next(
        c
        for c in contracts
        if c.get("type") == "independence"
        and c.get("name") == "Postgres 저장소 어댑터는 서로 무관하다 (파일 단위)"
    )
    node_names = sorted(module.rsplit(".", 1)[-1] for module in contract["modules"])

    assert node_names == repo_files, (
        "persistence/의 postgres_*_repository.py 파일과 독립성 계약의 modules 노드가 "
        "어긋난다(새 저장소 신설 시 계약 노드 추가를 빠뜨렸을 가능성):\n"
        f"파일에만 있음(계약에 없음): {sorted(set(repo_files) - set(node_names))}\n"
        f"계약에만 있음(파일 없음): {sorted(set(node_names) - set(repo_files))}"
    )
