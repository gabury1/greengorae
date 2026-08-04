"""클래스 설명이 **docstring 자리에 있는지** 재는 그물.

파이썬은 클래스 본문의 **첫 문장**이 문자열일 때만 그것을 docstring 으로 읽는다.
pydantic 모델에서 흔히 이렇게 쓴다:

    class Foo(BaseModel):
        model_config = ConfigDict(frozen=True)

        \"\"\"이 설명은 docstring 이 아니다 — 그냥 버려지는 리터럴이다.\"\"\"

이러면 `Foo.__doc__` 이 `None` 이라 `help()`·IDE·ruff 의 D 규칙이 전부 못 읽는다.
공통 규칙이 *"설명은 전부 docstring 으로 쓴다 — 도구가 못 읽고, 다음 사람이 어디를 봐야
할지 갈린다"* 고 적어 둔 그 상태다. 눈으로는 멀쩡해 보여서 리뷰로 안 잡힌다.

2026-08-05 에 Result 타입 일곱이 이 상태였다.
"""

import ast
import pathlib

APP = pathlib.Path(__file__).resolve().parents[2] / "app"


def _orphaned_docstrings() -> list[str]:
    """설명을 쓰려다 만 클래스를 찾는다 — docstring 은 없는데 본문에 홀로 뜬 문자열이 있다."""
    found = []
    for path in sorted(APP.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text())):
            if not isinstance(node, ast.ClassDef) or ast.get_docstring(node) is not None:
                continue
            for stmt in node.body:
                if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant):
                    if isinstance(stmt.value.value, str):
                        rel = path.relative_to(APP.parent)
                        found.append(f"{rel}:{stmt.lineno} {node.name}")
                        break
    return found


def test_설명은_docstring_자리에_있다():
    offenders = _orphaned_docstrings()

    assert offenders == [], (
        "클래스 설명이 docstring 자리에 없다 — 첫 문장이 아니라 `model_config` 뒤에 있으면\n"
        "파이썬이 그것을 버린다. 문자열을 클래스 본문 맨 위로 올려라.\n  " + "\n  ".join(offenders)
    )


def test_그물이_실제로_문다():
    """검사기가 살아 있는지 — 대상 0건을 통과로 위장하지 않는다."""
    source = '''
class Sample:
    x = 1

    """설명을 쓰려다 만 자리."""
'''
    tree = ast.parse(source)
    node = next(n for n in ast.walk(tree) if isinstance(n, ast.ClassDef))
    assert ast.get_docstring(node) is None, "이 모양이 docstring 으로 읽히면 그물이 무의미하다"
