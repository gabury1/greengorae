"""`execute` 에 번호 붙인 절차가 달려 있는지 재는 래칫 (규율 `Usecase.md` §5).

절차를 다는 이유는 장식이 아니다. 유즈케이스의 일은 **순서를 소유하는 것**이고,
그 순서가 글로 안 적히면 "왜 감사가 해제 뒤인가"·"왜 검증이 배정 앞인가" 같은 계약이
코드를 읽어야만 보인다. 순서가 계약인 자리를 옮길 때 무엇이 깨지는지도 안 보인다.

**갈래별로 켠다.** 전 레포에 한 번에 걸면 26/49 가 빨개져서 아무도 못 고친다 —
갈래 전환이 끝난 곳부터 이 목록에 넣어 다시는 늘지 않게 잠근다.
"""

import ast
import pathlib
import re

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
APPLICATION_ROOT = REPO_ROOT / "app" / "core" / "application"

# 전환이 끝나 §5 를 강제하는 갈래. **여기서 빼지 마라** — 갈래를 넣는 것만 한다.
_ENFORCED_PACKAGES = ("device",)

_NUMBERED = re.compile(r"^\s*1\.", re.MULTILINE)


def _execute_docstrings() -> list[tuple[str, str, str | None]]:
    """강제 갈래 안 모든 `execute` 의 (파일, 클래스, docstring)."""
    found = []
    for package in _ENFORCED_PACKAGES:
        for path in sorted((APPLICATION_ROOT / package).rglob("*_usecase.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for cls in (n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)):
                execute = next(
                    (
                        n
                        for n in cls.body
                        # `async def execute` 도 같다 — 처음엔 `FunctionDef` 만 봐서
                        # 명령 갈래 여섯이 통째로 안 걸렸다(2026-08-05).
                        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                        and n.name == "execute"
                    ),
                    None,
                )
                if execute is not None:
                    rel = str(path.relative_to(REPO_ROOT))
                    found.append((rel, cls.name, ast.get_docstring(execute)))
    return found


def test_강제_갈래에_실제로_유즈케이스가_있다():
    """목록이 비거나 경로가 틀리면 아래 테스트가 조용히 통과한다."""
    found = _execute_docstrings()
    assert len(found) >= 20, f"device 유즈케이스를 {len(found)}개만 찾았다 — 경로가 틀렸나"


def test_execute_에_번호_절차가_달려_있다():
    missing = [
        f"{path}::{cls}"
        for path, cls, doc in _execute_docstrings()
        if not doc or not _NUMBERED.search(doc)
    ]
    assert not missing, (
        "`execute` 에 번호 붙인 절차가 없다(규율 §5). "
        "클래스 docstring 의 '실행 흐름:' 은 이 자리가 아니다 — 절차는 그것을 실행하는 "
        "메서드에 붙는다.\n  " + "\n  ".join(missing)
    )
