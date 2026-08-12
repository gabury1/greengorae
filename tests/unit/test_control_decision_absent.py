"""드리프트 래칫 — `control_decisions` 가 되살아나지 못하게 막는다.

왜 필요한가: 이 테이블은 자동제어(qp/rule)가 쓰던 판단 이력인데, 자동제어가
`57729c4`(TG-222)에서 철거되면서 **쓰는 주체가 사라지고 읽는 쿼리 5개만 남았다.**
테이블은 항상 비어 있었고, 그 결과 절감 산정은 2026-06-10 실캡처 기준 이미
`insufficient_data`였다(greengorae-dashboard/src/lib/api/__fixtures__/savings-estimate.json).

「빈 테이블을 읽는 조인」은 터지지 않고 조용히 빈 값을 만든다 — 그래서 테스트도
lint도 이걸 못 잡는다. 이 래칫이 그 자리를 대신한다.

되살릴 때는 이 파일을 지우는 게 아니라, **쓰는 주체(자동제어)를 먼저 붙이고**
그 다음에 지워라. 순서가 뒤집히면 같은 상태로 돌아온다.
"""

from __future__ import annotations

import ast
from pathlib import Path

from app.core.adapters.outbound.persistence.orm.base import Base

APP_DIR = Path(__file__).resolve().parents[2] / "app"

# 이 이름들이 app/ 의 **실행되는 코드**에 나타나면 안 된다.
#
# 주석·docstring 은 일부러 허용한다 — "왜 이걸 걷었는지"를 적어두는 자리이고,
# 그 기록까지 막으면 다음 사람이 같은 조인을 다시 짠다. 대신 **문자열 리터럴**은
# 막는다: `text("select ... from control_decisions")` 같은 raw SQL 이 그 형태로
# 되살아나는 게 실제 위험이기 때문이다(AST 로 심볼만 보면 이걸 놓친다).
FORBIDDEN_NAMES = ("control_decisions", "ControlDecisionRow")


def _code_strings(tree: ast.AST) -> list[tuple[int, str]]:
    """docstring 을 뺀 나머지 문자열 리터럴만 (줄번호, 값) 으로 돌려준다."""
    docstrings = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = getattr(node, "body", [])
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                if isinstance(body[0].value.value, str):
                    docstrings.add(id(body[0].value))
    return [
        (n.lineno, n.value)
        for n in ast.walk(tree)
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docstrings
    ]


def _app_sources() -> list[Path]:
    return sorted(p for p in APP_DIR.rglob("*.py") if "__pycache__" not in p.parts)


def test_orm_metadata_has_no_control_decisions() -> None:
    """ORM 이 스키마 진실원이므로(D25), 메타데이터에 없으면 DB 에도 없어야 한다."""
    assert "control_decisions" not in Base.metadata.tables


def test_device_commands_has_no_decision_id_column() -> None:
    """FK 컬럼이 남아 있으면 테이블을 지워도 계약이 되살아난다."""
    device_commands = Base.metadata.tables["device_commands"]
    assert "decision_id" not in device_commands.c


def test_app_sources_have_no_control_decision_string_literals() -> None:
    """raw SQL·테이블명 문자열로 되살아나는 경로를 막는다(docstring 은 예외)."""
    offenders: list[str] = []
    for path in _app_sources():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for lineno, value in _code_strings(tree):
            for name in FORBIDDEN_NAMES:
                if name in value:
                    offenders.append(f"{path.relative_to(APP_DIR.parent)}:{lineno} :: {name}")
    assert offenders == [], "control_decisions 문자열이 되살아났다:\n" + "\n".join(offenders)


def test_app_sources_do_not_import_control_decision_row() -> None:
    """문자열 스캔이 놓칠 수 있는 `from ... import *` 뒤 사용까지 AST 로 한 번 더 본다."""
    offenders: list[str] = []
    for path in _app_sources():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and node.id == "ControlDecisionRow":
                offenders.append(f"{path.relative_to(APP_DIR.parent)}:{node.lineno}")
            if isinstance(node, ast.Attribute) and node.attr == "ControlDecisionRow":
                offenders.append(f"{path.relative_to(APP_DIR.parent)}:{node.lineno}")
    assert offenders == [], "ControlDecisionRow 참조가 되살아났다:\n" + "\n".join(offenders)


def test_dashboard_has_no_savings_estimate_route() -> None:
    """대시보드 절감 엔드포인트는 호출자가 0건이라(FE fixture 만 존재) 철거했다.

    모바일 `/mobile/home` 의 `savings_estimate` 조각은 **유지**한다 — 앱이 읽는다.
    그쪽은 근거가 사라져도 `insufficient_data` 를 그대로 반환하므로 계약이 안 바뀐다.
    """
    from app.core.adapters.inbound.dashboard_router import dashboard_router

    paths = {getattr(route, "path", "") for route in dashboard_router.routes}
    assert not any("savings" in path for path in paths)
