"""ORM 규약 가드 (O0-4, C-1e).

07-ORM-전환-설계.md §4-1(select()-only)·§4-3/§4-4(엔진은 container 단독
소유)의 "검수 룰 씨앗"을 자동화한다 — 새 코드가 legacy `session.query(...)`나
`adapters/` 내부 `create_engine(...)`을 추가하면 이 테스트가 즉시 깨진다.

C-1e가 저장소 4갈래의 raw SQL을 전부 SQLAlchemy Core/ORM 표현으로 전환한 뒤,
`text()`가 persistence/ 저장소에 되돌아오지 못하게 네 번째 래칫을 추가한다
(`test_no_raw_text_calls_in_persistence_repositories`).
"""

from __future__ import annotations

import ast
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


def _persistence_files_excluding_orm() -> list[Path]:
    """`orm/` 서브디렉토리를 뺀 persistence/ 전체 `.py` 파일 목록.

    `orm/`은 DDL 선언(`server_default=text("'ACTIVE'")`, `postgresql_where=text(...)`
    같은 컬럼 기본값·부분 인덱스 조건) 자리라 raw SQL 왕복(§6)과 무관해서 뺀다.
    """
    return [p for p in _iter_py_files(PERSISTENCE_ROOT) if p.relative_to(PERSISTENCE_ROOT).parts[0] != "orm"]


def _text_call_offenders(paths: list[Path]) -> list[str]:
    """각 파일을 AST로 파싱해 실제 `text(...)` 호출(Call)만 찾는다.

    문자열 grep(`"text(" in line`)은 단어경계를 도구에 맡기는 것이라
    `_context(`·`hashtext(`·`ensure_dev_membership_context(`·`AuthMembershipContext(`
    같은 무관한 식별자까지 위반으로 부풀린다(착수 시 실측 — `grep -c "text("`가
    이런 오탐으로 부풀려진 수치를 냈다). AST는 실제 호출 노드만 보므로 식별자 접미사
    일치·주석·docstring 안의 `text()` 언급(예: dev_seed.py, postgres_device_repository.py의
    역사적 서술)에 반응하지 않는다.
    """
    offenders: list[str] = []
    for path in paths:
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            is_text_call = (isinstance(func, ast.Name) and func.id == "text") or (
                isinstance(func, ast.Attribute) and func.attr == "text"
            )
            if is_text_call:
                offenders.append(f"{path}:{node.lineno}: {ast.unparse(node)}")
    return offenders


def test_no_raw_text_calls_in_persistence_repositories() -> None:
    """persistence/ 저장소에 raw `sqlalchemy.text()` 호출이 0인지 검증한다(C-1e 래칫).

    C-1e가 저장소 4갈래(postgres_admin_auth_repository·postgres_control_zone_repository·
    postgres_device_command_repository·postgres_feedback_repository·
    postgres_insights_repository·postgres_schema_readiness·postgres_store_repository·
    postgres_telemetry_repository)의 raw SQL을 전부 Core/ORM 표현으로 전환해 실질
    `text()` 호출을 0으로 만들었다. 이 테스트는 그 상태가 다시 무너지지 않게 잠근다 —
    새 저장소 메서드가 raw `text()`로 되돌아가는 순간 즉시 빨개진다.

    `orm/`의 `server_default=text(...)`(DDL 기본값 선언)는 대상이 아니다(위
    `_persistence_files_excluding_orm` 참조). `migrations/`는 alembic 전용이라
    애초에 `persistence/` 바깥이라 대상이 아니다.
    """
    offenders = _text_call_offenders(_persistence_files_excluding_orm())
    assert offenders == [], (
        "persistence/ 저장소에 raw text() 호출 재등장 금지(C-1e ORM Core 전환 완료 이후 래칫):\n"
        + "\n".join(offenders)
    )
