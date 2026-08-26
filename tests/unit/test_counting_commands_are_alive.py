"""세는 명령 래칫 — `app/` 주석·docstring 이 인용한 grep 을 **실제로 돌린다**.

이 레포는 개수 대신 **세는 명령**을 적는 규율을 쓴다("2026-08-01 기준 셋" 이 아니라
"이 명령으로 재라"). 산문의 개수는 조용히 썩고 명령은 다시 잴 수 있기 때문인데, 명령도
썩는다 — 그리고 썩은 명령은 **틀린 답을 자신 있게** 낸다. 실제 사고 둘:

  · `telemetry_repository.create` 가 적었던 명령은 `.create(` 를 훑고 `telemetry` 로 다시
    걸렀는데, 실 호출부(`ReportService.process_report`)는 경로에도 내용에도 `telemetry`
    가 없어 걸러졌다. 남은 줄은 **그 주석 자신**뿐 → "부르는 프로덕션 경로가 0".
  · `Aircon.register(` · `Store.register(` 를 세는 명령 둘은 `rg` 철자였는데 이 레포의
    실행 환경에 `rg` 가 없어 **아무도 못 돌려 봤다**. 돌려 보니 둘 다 0건이었다.

그래서 명령을 CI 가 돌린다. 여기서 빨개지는 것은 "규율 위반"이 아니라 **"이 문서가
가리키는 재는 법이 지금 작동하지 않는다"** 다.

## 재는 것 — 테스트 셋

**(1) 명령이 살아 있는가** (`test_counting_commands_in_app_still_count_something`).
`app/**/*.py` 의 주석·docstring 에서 `grep`/`rg` 로 시작하는 인용 명령을 뽑아 레포
루트에서 실행하고, 아래 다섯 중 하나라도 걸리면 실패한다:

  1. 실행 자체가 안 된다(프로그램이 없다 · 종료코드 ≥ 2 = grep 의 "진짜 오류").
  2. stderr 에 잡음(바이너리 파일 안내)이 아닌 출력이 있다 — 경로 오타·이름 변경이
     여기로 나온다.
  3. 표준출력이 비었다(0건). 부재를 증명하고 싶으면 **부재를 직접 grep 하지 마라** —
     빈 출력은 "없다" 와 "명령이 썩었다" 를 구별해 주지 않는다. 대신 그 이름이 닿는
     자리를 뽑는 명령을 적고, 없다는 것은 그 출력에서 읽어라(이 레포의
     `Aircon.register` · `RefreshTokenRow` · `control_policies` 항목이 그 형태다).
  4. 잡힌 줄에 `파일:줄:` 접두사가 없다 — **그러면 자기참조를 아예 못 잰다.**
     `grep` 은 경로 인자가 파일 하나면 파일명을 안 붙이므로(`28:...` 만 나온다) 4번
     없이는 (5)번 판정이 그런 명령에서 영영 발동하지 않는다. 고치는 법은 명령에
     `-H` 를 붙이는 것이다(`-n` 도 함께 필요하다).
  5. 잡힌 줄이 **그 명령이 적힌 텍스트 블록 자신**뿐이다(자기참조). 위 첫 번째 사고가
     정확히 이 모양이었고, 4번이 없던 판에서는 단일파일 grep 이 이 판정을 아예 통과하지
     못한 채 통과했다 — 그 자리들은 지금 `-H` 를 달고 있다.

**(2) 수집 사정거리가 안 깎이는가** (`test_counting_command_census_is_frozen`).
파일별 수집 개수를 `_COMMAND_CENSUS` 에 인구조사로 박고 **등식**으로 잰다. 이유는
수집기의 사정거리가 **리포맷 한 번에 조용히 깎이기** 때문이다 — 예컨대 backtick 명령을
두 줄로 줄바꿈하면 `_INLINE_CODE`(같은 줄 backtick 쌍) 가 그것을 놓치고, 가드가
"하나도 못 뽑았다" 뿐이면 아무도 모른다. 여기 적힌 수를 고치는 행위가 **"내가 그
파일의 명령을 다시 셌다"는 서명**이다(`_TIMESTAMP_WRITERS` 와 같은 모양).

**(3) 명령 옆에 그 출력을 말로 요약하지 않았는가**
(`test_counting_commands_are_not_summarized_in_prose`). 이 레포에서 반복된 사고의
모양이 늘 같다: 명령을 적고, 그 옆에 그 출력을 말로 요약하고, 요약이 드리프트한다
(`membership_helpers.py` 의 "INSERT 하는 문장은 하나다" · `telemetry_repository.py` 의
자기참조 0건 · `orm/store.py` 의 "코드에서 이 값에 의존하지 않는다" · 합류 산문의
"세 번째 테이블"). **명령이 곧 답이다. 요약은 그 답의 사본이고, 사본은 낡는다.**
그래서 명령 바로 뒤 `_SUMMARY_WINDOW` 줄 안에 개수·전칭 어휘가 나오면 실패한다.
그 자리가 요약이 아니라고 판단했으면 `_MEASURED_SUMMARIES` 에 그 줄을 등록해라 —
등록 키가 **그 줄의 본문**이라, 산문을 고치면 등록이 깨져 다시 서명하게 된다.

## 안 보는 것 — "위반 0" 과 "검사기가 안 봄" 은 다르다

  · **`app/` 밖은 안 본다.** `tests/**` · `docs/**` · `scripts/**` 의 세는 명령은 이
    래칫의 사정거리 밖이다.
  · **`grep`/`rg` 로 시작하는 것만 본다.** `psql -c "\\d …"` · `uv run python -c …` 처럼
    다른 프로그램으로 세는 명령은 안 돈다. 늘리려면 `_COUNTING_PROGRAMS` 에 넣어라 —
    그때 그 프로그램의 "0건" 관례(종료코드·빈 출력)를 함께 정해야 한다.
  · **플래그로 시작하지 않으면 명령이 아니다.** 프로그램 이름 바로 뒤가 `-` 여야 뽑는다 —
    산문 안의 `` `grep` `` 이나 "grep 하면 …" 은 도구 이름이지 명령이 아니라서 건너뛴다.
    대신 `grep "패턴" 파일` 처럼 **플래그 없이 시작하는 진짜 명령도 안 본다.**
    반대로 플래그가 있으면 자리표시자(`grep -n "def <심볼>"`)여도 돌아가고, 0건이면
    빨개진다 — 자리표시자는 backtick 밖에 적어라.
  · **여러 줄에 걸친 backtick 명령은 안 뽑는다.** 줄바꿈 없이 이으려면 들여쓴 명령 줄
    (뒤에 `\\`)로 적어라. 이 손실을 조용히 두지 않으려고 (2) 인구조사가 있다.
  · **명령이 뱉는 줄 수가 옳은지는 안 본다.** 패턴이 느슨해져 무관한 줄까지 잡아도
    "0건이 아니고 자기참조도 아니면" 통과한다. 즉 이 래칫은 *명령이 살아 있는가*를 재지
    *답이 맞는가*를 재지 않는다.
  · **주석 밖 문자열은 안 본다.** docstring 이 아닌 일반 문자열 리터럴 안의 명령은
    안 뽑는다.
  · **(3) 은 명령 앞과 먼 뒤를 안 본다.** 같은 텍스트 블록에서 명령 뒤
    `_SUMMARY_WINDOW` 줄까지만 본다. 그 밖의 개수·전칭 주장은 이 검사기 밖이다.
  · **(3) 의 어휘 목록은 손으로 고른 것이다.** `_SUMMARY_VOCAB` 에 없는 한국어 수량
    표현(`두` · `여럿` · `대부분` · `-뿐`)은 안 걸린다. 한국어에는 낱말 경계가 없어
    기계적 일반화가 오탐을 부르므로, 늘릴 때는 오탐을 함께 재라.

## 규율

파싱이 실패하면 **에러로 죽는다.** `ast.parse`/`tokenize` 의 예외를 삼키지 않고,
docstring 안에서 명령 줄을 못 이어 붙이면 그 자리에서 assert 로 터진다. 스캐너가 깨진
날 초록이 나오는 것이 이 레포에서 반복된 실패다 — "0건" 과 "못 읽었다" 를 같은 값으로
접으면 안 된다.

표준 라이브러리와 `subprocess` 만 쓴다. 명령은 **레포 루트**에서, `stdin` 을 닫고
(`/dev/null`) 돌린다 — 경로 인자를 빠뜨린 명령이 표준입력을 기다려 멈추지 않게.
"""

from __future__ import annotations

import ast
import io
import re
import subprocess
import tokenize
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
APP_ROOT = REPO_ROOT / "app"

# 이 래칫이 실행할 프로그램. 늘릴 때는 "0건"의 관례를 함께 정해야 한다(모듈 docstring).
_COUNTING_PROGRAMS = ("grep", "rg")
# 프로그램 이름 바로 뒤에 **플래그**(`-` 로 시작)가 와야 명령으로 본다. 이 조건이
# "grep 하면 …" 같은 **산문 속 도구 이름**과 실제 명령을 가른다. 대가는 모듈 docstring 의
# "안 보는 것" 에 적었다 — 플래그 없이 시작하는 진짜 명령은 사정거리 밖이다.
_COMMAND_START = re.compile(rf"^(?:{'|'.join(_COUNTING_PROGRAMS)})\s+-")
# 산문 안에 backtick 으로 감싼 한 줄 명령.
_INLINE_CODE = re.compile(r"`([^`]+)`")
# grep 이 바이너리 파일을 만났을 때의 안내 — 위반이 아니다(`__pycache__` 는 실행 흔적에
# 따라 있기도 없기도 하다). 그 밖의 stderr 는 경로 오타·이름 변경 신호로 본다.
_BINARY_NOTICE = re.compile(r"binary file matches", re.IGNORECASE)
# 위 안내가 표준출력으로 나오는 판본(`Binary file X matches`)도 있어 같이 걷어낸다.
_STDOUT_NOISE = re.compile(r"^Binary file .* matches$|__pycache__")

_COMMAND_TIMEOUT_SECONDS = 120
# grep 이 파일명·줄번호를 붙였을 때의 한 줄 모양. 이 접두사가 있어야 "그 줄이 어디냐"를
# 알 수 있고, 그래야 자기참조를 잰다. `-H` 없이 파일 하나만 훑는 grep 은 접두사를 안 붙여
# 이 판정을 통째로 무력화한다 — 실제로 그 상태로 통과하던 자리가 있었다.
_HIT_LOCATION = re.compile(r"^(?P<path>[^:]+):(?P<lineno>\d+):")

# ── (3) 세는 명령 옆 요약 금지 ────────────────────────────────────────────────
# 명령 뒤 이만큼의 줄을 본다(같은 텍스트 블록 안에서만).
_SUMMARY_WINDOW = 3
# 개수·전칭 어휘. 한국어는 낱말 경계가 없어 앞뒤를 손으로 막았다:
#   · 수사(`하나`·`둘`·`셋`·`넷`)는 앞이 한글이면 낱말 안이다(`리셋`·`인터넷`·`둘러`).
#     뒤는 조사(`이`·`은`·`는`…)만 허용한다 — `셋업`·`넷플릭스` 를 떨군다.
#   · `만`(한정 조사)은 연결어미 `-지만` 을 뺀다.
# 여기 없는 표현은 안 걸린다 — 모듈 docstring 의 "안 보는 것" 에 적었다.
_SUMMARY_VOCAB = re.compile(
    r"유일"
    r"|하나뿐"
    r"|전부"
    r"|모두"
    r"|(?<![가-힣])(?:하나|둘|셋|넷)(?:(?![가-힣])|(?=[이은는을를도의뿐씩째다]))"
    r"|(?<![\d.\-])\d+\s*[건개곳줄]"
    r"|(?<![가-힣]지)(?<=[가-힣A-Za-z0-9)\]_`])만(?=[\s,.·)]|$)"
)
# 위 어휘가 나왔지만 **요약이 아니라고 판단해 다시 잰** 자리.
# 키는 `(레포 상대경로, 그 줄의 본문)` 이다 — 줄이 옮겨도 살아 있고, **산문을 고치면
# 등록이 깨진다.** 그것이 이 등록부의 목적이다: 요약을 고치는 사람이 "내가 다시 쟀다"고
# 서명하게 만든다. 값은 왜 요약이 아닌지다.
_MEASURED_SUMMARIES: dict[tuple[str, str], str] = {
    (
        "app/core/ports/repositories/store_repository.py",
        "**`find_by` 는 안 연다 — 걸 자연키가 없다.** 실 DB 인덱스가 `pk_stores (id)` 하나뿐이다",
    ): (
        "위 `store_exists` 명령의 출력 요약이 아니다 — 그 명령은 '존재 판정을 어디서 하나'를 "
        "뽑고, 이 줄은 **다른 것을 잰 결과**다: `stores` 위의 인덱스. 그래서 명령도 다르고 "
        "(`psql -c \"select indexname from pg_indexes where tablename='stores'\"`) 이 래칫이 "
        "돌리는 프로그램 목록(`_COUNTING_PROGRAMS`) 밖이라 인용 명령으로 적을 수도 없다. "
        "2026-08-02 재측정: tempio_p2 에서 `pk_stores` 한 줄만 나온다."
    ),
}


class _TextBlock:
    """명령이 적힐 수 있는 텍스트 덩어리 — docstring 하나, 또는 잇닿은 주석 줄 묶음.

    `lines` 는 **문자열 값**이다(docstring 은 이스케이프가 풀린 값). 원문 그대로 쓰면
    `\\.` 가 셸에 `\\.` 로 넘어가 정규식 뜻이 달라진다.
    `first_lineno`/`last_lineno` 는 자기참조 판정에 쓰는 파일 안 줄 범위다.
    """

    def __init__(self, path: Path, lines: list[str], first_lineno: int, last_lineno: int) -> None:
        self.path = path
        self.lines = lines
        self.first_lineno = first_lineno
        self.last_lineno = last_lineno


def _docstring_blocks(path: Path, source: str) -> list[_TextBlock]:
    """모듈·클래스·함수의 docstring. 파싱 실패는 그대로 올린다(삼키지 않는다)."""
    tree = ast.parse(source, filename=str(path))
    blocks: list[_TextBlock] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        body = node.body
        if not body:
            continue
        first = body[0]
        if not (
            isinstance(first, ast.Expr)
            and isinstance(first.value, ast.Constant)
            and isinstance(first.value.value, str)
        ):
            continue
        literal = first.value
        assert literal.end_lineno is not None, f"{path}: docstring 의 끝 줄을 못 읽었다"
        blocks.append(_TextBlock(path, literal.value.splitlines(), literal.lineno, literal.end_lineno))
    return blocks


def _comment_blocks(path: Path, source: str) -> list[_TextBlock]:
    """잇닿은 `#` 주석 줄을 한 덩어리로 묶는다(여러 줄에 걸친 명령을 잇기 위해).

    `tokenize` 예외도 그대로 올린다 — 못 읽은 것을 "명령 없음"으로 접으면 래칫이 죽는다.
    """
    blocks: list[_TextBlock] = []
    lines: list[str] = []
    first = last = 0
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type != tokenize.COMMENT:
            continue
        lineno = token.start[0]
        text = token.string.lstrip("#")
        if lines and lineno == last + 1:
            lines.append(text)
            last = lineno
            continue
        if lines:
            blocks.append(_TextBlock(path, lines, first, last))
        lines, first, last = [text], lineno, lineno
    if lines:
        blocks.append(_TextBlock(path, lines, first, last))
    return blocks


class _Command:
    """뽑아낸 세는 명령 하나와 그것이 저장된 자리.

    `first_lineno`/`last_lineno` 는 **명령이 차지한 파일 줄 범위**다(이어붙인 줄 포함).
    (3) 의 요약 창은 `last_lineno` 뒤부터 센다 — 이어붙인 줄을 요약으로 오해하지 않으려고.
    """

    def __init__(self, text: str, block: _TextBlock, first_lineno: int, last_lineno: int) -> None:
        self.text = text
        self.block = block
        self.first_lineno = first_lineno
        self.last_lineno = last_lineno

    @property
    def where(self) -> str:
        return f"{self.block.path.relative_to(REPO_ROOT)}:{self.first_lineno}"


def _commands_in(block: _TextBlock) -> list[_Command]:
    """블록에서 명령을 뽑는다.

    두 모양을 본다:
      · 줄 자체가 명령으로 시작 — 뒤에 `\\` 가 붙으면 다음 줄과 잇는다.
      · 산문 안에 backtick 으로 감싼 **한 줄** 명령(여러 줄에 걸친 것은 안 본다 —
        모듈 docstring 의 "안 보는 것", 그 손실은 인구조사가 잡는다).
    """
    found: list[_Command] = []
    index = 0
    while index < len(block.lines):
        stripped = block.lines[index].strip()
        lineno = block.first_lineno + index
        if _COMMAND_START.match(stripped):
            parts = [stripped]
            while parts[-1].endswith("\\"):
                parts[-1] = parts[-1][:-1].strip()
                index += 1
                assert index < len(block.lines), (
                    f"{block.path}:{lineno} 의 세는 명령이 `\\` 로 끝났는데 이어지는 줄이 없다 — "
                    "못 읽은 것을 '명령 없음' 으로 접지 않는다"
                )
                parts.append(block.lines[index].strip())
            found.append(_Command(" ".join(parts), block, lineno, block.first_lineno + index))
        else:
            for match in _INLINE_CODE.finditer(block.lines[index]):
                inline = match.group(1).strip()
                if _COMMAND_START.match(inline):
                    found.append(_Command(inline, block, lineno, lineno))
        index += 1
    return found


def _collect() -> list[_Command]:
    """`app/` 전체의 세는 명령. 파일이 하나도 없으면 그 자체가 실패다."""
    paths = sorted(p for p in APP_ROOT.rglob("*.py") if "__pycache__" not in p.parts)
    assert paths, f"{APP_ROOT} 아래에서 파이썬 파일을 못 찾았다 — 스캐너가 깨졌다"
    collected: list[_Command] = []
    for path in paths:
        source = path.read_text()
        for block in _docstring_blocks(path, source) + _comment_blocks(path, source):
            collected.extend(_commands_in(block))
    return collected


def _significant(stream: str, pattern: re.Pattern[str]) -> list[str]:
    return [line for line in stream.splitlines() if line.strip() and not pattern.search(line)]


def _hit_is_self_reference(hit: str, block: _TextBlock) -> bool:
    """`파일:줄:...` 형태의 한 줄이 그 명령이 적힌 블록 자신을 가리키는가.

    호출 전에 `_HIT_LOCATION` 이 붙는 것을 확인한다 — 접두사가 없는 줄은 "자기참조가
    아니다" 가 아니라 **"못 쟀다"** 이고, 그 구별을 부르는 쪽이 진다.
    """
    location = _HIT_LOCATION.match(hit)
    assert location is not None, f"접두사 없는 줄로 자기참조를 판정하려 했다: {hit!r}"
    if location.group("path") != str(block.path.relative_to(REPO_ROOT)):
        return False
    return block.first_lineno <= int(location.group("lineno")) <= block.last_lineno


def test_counting_commands_in_app_still_count_something() -> None:
    """`app/` 이 인용한 세는 명령이 전부 **돌고, 뭔가를 돌려주고, 자기 자신이 아니다**.

    실패하면 고칠 것은 이 테스트가 아니라 **그 명령**이다. 부재를 증명하려던 명령이라면
    (0건이 정답이라면) 부재를 직접 grep 하는 대신 그 이름이 닿는 자리를 전부 뽑는
    명령으로 바꾸고, 없다는 사실은 그 출력에서 읽게 적어라 — 빈 출력은 "없다" 와
    "명령이 썩었다" 를 구별해 주지 않는다(모듈 docstring 의 사고 둘).

    NOTE 이 테스트는 명령이 **살아 있는지**만 잰다. 뱉는 줄이 옳은 줄인지는 안 본다.
    """
    collected = _collect()
    assert collected, (
        "`app/` 에서 세는 명령을 하나도 못 뽑았다 — 규율이 사라졌거나 스캐너가 깨졌다. "
        "둘 다 사람이 봐야 한다(0건을 '위반 없음' 으로 읽지 않는다)."
    )

    offenders: list[str] = []
    for entry in collected:
        command, block, where = entry.text, entry.block, entry.where
        try:
            result = subprocess.run(  # noqa: S602 - 레포 자기 문서가 인용한 명령을 그대로 돌린다
                ["bash", "-c", command],
                cwd=REPO_ROOT,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=_COMMAND_TIMEOUT_SECONDS,
            )
        except subprocess.TimeoutExpired:
            offenders.append(f"{where}: {_COMMAND_TIMEOUT_SECONDS}초 안에 안 끝났다 — {command}")
            continue

        if result.returncode >= 2:
            offenders.append(
                f"{where}: 종료코드 {result.returncode}(실행 오류 — 프로그램이 없거나 경로가 "
                f"틀렸다): {command}\n    stderr: {result.stderr.strip()[:300]}"
            )
            continue

        noise = _significant(result.stderr, _BINARY_NOTICE)
        if noise:
            offenders.append(f"{where}: stderr 가 비지 않았다: {command}\n    " + "\n    ".join(noise[:5]))
            continue

        hits = _significant(result.stdout, _STDOUT_NOISE)
        if not hits:
            offenders.append(
                f"{where}: 0건이다 — 이 명령이 가리키는 것이 사라졌거나 철자가 썩었다: {command}"
            )
            continue

        unlocatable = [hit for hit in hits if not _HIT_LOCATION.match(hit)]
        if unlocatable:
            offenders.append(
                f"{where}: 출력에 `파일:줄:` 접두사가 없어 **자기참조를 못 잰다** — grep 은 "
                f"경로 인자가 파일 하나면 파일명을 안 붙인다. `-H` 를 붙여라(`-n` 도 함께). "
                f"접두사가 없으면 남는 판정은 '한 줄이라도 나왔나' 뿐인데 그 한 줄을 명령 "
                f"자신이 늘 보장한다: {command}\n    예: {unlocatable[0][:120]}"
            )
            continue

        if all(_hit_is_self_reference(hit, block) for hit in hits):
            offenders.append(f"{where}: 잡히는 줄이 이 명령이 적힌 블록 자신뿐이다(자기참조): {command}")

    assert offenders == [], (
        "`app/` 의 세는 명령이 지금 작동하지 않는다 — 개수 대신 명령을 적는 이유가 "
        "'다음 사람이 다시 잴 수 있게' 인데, 틀린 답을 자신 있게 내는 명령은 개수보다 "
        "나쁘다.\n" + "\n".join(offenders)
    )


# 파일별 세는 명령 개수 — (2) 의 인구조사. 모듈 docstring 참조.
# 여기 수를 고치는 것이 "그 파일의 세는 명령을 내가 다시 셌다"는 서명이다.
_COMMAND_CENSUS: dict[str, int] = {
    "app/common/clock.py": 2,
    # 2026-08-06 `ops_error_code.py` 에 명령 하나가 붙었다(0 → 1). 노드 소속 거절을 404 로
    # 접으면서 `WORK_ORDER_DEVICE_NOT_IN_STORE` 의 생산자가 0이 됐는데, 그 코드를 지우지
    # 않고 남긴 판단("wire 표면이고 FE 가 아직 분기한다")의 전제를 다시 재는 명령이다.
    # 바로 아래 `auth_error_code.py` 항목과 같은 종류이고, 그쪽은 코드를 걷으면서 명령도
    # 함께 사라졌다 — 이쪽도 FE 와 함께 걷는 날 같이 지운다.
    "app/common/error/errorcode/ops_error_code.py": 1,
    # 2026-08-06 `auth_error_code.py` 의 명령 하나가 빠졌다(1 → 0, 등록 자체를 걷는다).
    # 그 명령은 생산자 0인 `AUTH_MEMBER_ALREADY_HAS_STORE` 를 "남긴다" 는 판단의 전제
    # ("지금 던지는 자리가 없다")를 다시 재는 것이었는데, 그 코드를 걷으면서 재는 대상이
    # 없어졌다 — 세는 대상이 사라진 명령은 남기지 않는다.
    "app/core/adapters/inbound/dashboard_router.py": 1,
    # 2026-08-04 "여덟 라우트 중 무엇이 밟히나" 를 대시보드 레포에서 세는 명령이 들어왔다.
    # 산문으로 "안 쓰인다" 라고 적으면 낡아도 티가 안 나는데, 명령이면 다시 세진다.
    # (처음엔 `rg` 로 적었다가 이 그물에 걸렸다 — 이 환경에 그 프로그램이 없어 127 이었다.)
    "app/core/adapters/inbound/device_router.py": 1,
    # 2026-08-02 걷힌 `insert_membership` 의 명령이 여기서 빠지고, 대신 "이 공유 모듈을 누가
    # 쓰나" 를 재는 명령이 들어왔다(산문 명부를 대체한다). 개수는 우연히 같다.
    "app/core/adapters/outbound/persistence/support/membership_helpers.py": 1,
    "app/core/adapters/outbound/persistence/orm/store.py": 1,
    "app/core/adapters/outbound/persistence/repositories/postgres_refresh_token_repository.py": 1,
    # 2026-08-02 U 슬롯의 "무변경 PATCH 로도 `updated_at` 이 오른다" 대가가 안 드러나는
    # 근거를 다시 재는 명령이 들어왔다 — 전 판본은 "호출자가 하나뿐" 이라고 적었는데 해제
    # 경로가 두 번째 호출자로 들어오면서 그 근거가 거짓이 됐다.
    "app/core/adapters/outbound/persistence/repositories/postgres_hub_repository.py": 1,
    # 2026-08-03 죽은 파일:줄 인용(`postgres_store_repository.py:729`)을 심볼명으로 바꾸며
    # 둘이 들어왔다. 하나는 그 심볼(`last_applied_at_expr`)이 지금 어디 사는지, 다른 하나는
    # "도메인이 이 규칙을 쥐고 있나" 를 각각 다시 재게 한다 — 옛 인용은 심볼이 옮겨 간 뒤
    # 아무것도 안 가리켰고, 그 사실을 아무도 못 봤다.
    "app/core/adapters/outbound/persistence/queries/postgres_feedback_queries.py": 2,
    "app/core/adapters/outbound/persistence/repositories/postgres_member_repository.py": 3,
    # 2026-08-02 걷힌 `membership_helpers.insert_membership` 이 들고 있던 "`memberships` 에
    # INSERT 하는 자리" 명령이 정본 C(`create`) 로 옮겨왔다(2 → 3).
    "app/core/adapters/outbound/persistence/repositories/postgres_membership_repository.py": 3,
    # 2026-08-02 `claim_slot` 이 UoW 로 안 접히는 근거 — 허브 저장소의 어느 슬롯이
    # `write_tx`(합류)이고 어느 슬롯이 `session_factory()`(비합류)인지 다시 잰다.
    "app/core/adapters/outbound/persistence/repositories/postgres_node_repository.py": 1,
    # 2026-08-02 StoreInvitation 정본화가 들여왔다. 정본 U 가 부분 UPDATE 를 통짜로 바꾸는
    # 자리라 "그 사이 남이 되감을 값이 있나" 를 다시 잴 수 있게 적었다.
    "app/core/adapters/outbound/persistence/repositories/postgres_store_invitation_repository.py": 1,
    "app/core/adapters/outbound/persistence/support/row_converters.py": 1,
    # 2026-08-01 UnitOfWork 포트 신설로 들어온 셋. 셋 다 `_ambient_session` 을 세는
    # 같은 명령이다 — 그 변수를 세우고 지우는 자리가 하나임을 다시 잴 수 있게 적었다.
    "app/core/adapters/outbound/persistence/sqlalchemy_unit_of_work.py": 1,
    "app/core/adapters/outbound/persistence/write_tx.py": 1,
    # 2026-08-03 `runtime.sensor_reports` 를 걷으면서 들여왔다. 로키 페이로드가 수신 원본의
    # 유일한 사본이 되어, "계약의 계측 필드를 다 싣고 있나" 를 다시 잴 수 있어야 한다.
    "app/core/domain/services/device/report_service.py": 1,
    "app/core/domain/models/device/aircon.py": 1,
    # 2026-08-05 `register_as_submitted` 를 걷으면서 그 안의 명령 둘이 함께 사라지고,
    # 대신 "매장을 세우는 자리가 이 팩토리뿐인가" 를 재는 명령 하나가 들어왔다.
    "app/core/domain/models/store/store.py": 1,
    # 2026-08-05 D4 를 "안 가른다"로 닫으면서, 그 근거(수요 0)를 다시 잴 명령이 들어왔다.
    "app/core/application/store/store/get_mobile_home_usecase.py": 1,
    "app/core/ports/queries/store_queries.py": 1,
    # 2026-08-02 원자 `decommission` → 정본 D `delete` 전환이 들여왔다. 이 레포에서
    # D 슬롯의 첫 점유자라 "어디가 D 를 열었나" 를 소스에서 다시 재는 명령이다.
    "app/core/ports/repositories/aircon_repository.py": 1,
    # 2026-08-05 셋에서 둘로. `AuthRefreshToken` 을 세던 명령이 그 읽기 모델과 함께
    # 걷혔다(읽기 모델 자루 비우기) — 세는 대상이 없어진 명령은 남기지 않는다.
    "app/core/ports/repositories/refresh_token_repository.py": 2,
    "app/core/ports/repositories/control_policy_repository.py": 1,
    "app/core/ports/repositories/device_command_repository.py": 1,
    "app/core/ports/repositories/feedback_repository.py": 1,
    "app/core/ports/repositories/member_repository.py": 2,
    "app/core/ports/repositories/store_repository.py": 1,
    "app/core/ports/repositories/telemetry_repository.py": 4,
    # 2026-08-02 정본 전환이 셋을 더했다: 원자 `schedule` 이 두 테이블에 INSERT 한다는
    # 실측(정본 C 로 개명하지 않는 근거) · 그 반환 투영을 받는 자리 · U 슬롯 밖에서
    # `work_orders` 를 갱신하는 자리(통짜 UPDATE 의 안전 근거).
    "app/core/ports/repositories/work_order_repository.py": 5,
    # 2026-08-14 존 포트가 들어오면서 같은 명령을 하나 더 들여왔다 — D 슬롯 재고를 산문에
    # 안 적고 소스에서 다시 재는 그 명령이다(바로 위 aircon 포트와 같은 자리·같은 이유).
    # 존은 이 레포에서 D 를 여는 두 번째 포트라, "몇 자리인지" 를 여기서도 세게 둔다.
    "app/core/ports/repositories/zone_repository.py": 1,
    # 호출자가 0인 슬롯이 "왜 남아 있나" 를 산문으로 주장하는 대신 세는 명령을 든다 —
    # `resolve_setpoint`·`next_switch`(도메인 서비스)다.
    # 2026-08-26 에 셋에서 둘로 줄었다: 5분 틱(`DispatchZoneScheduleUsecase`)이 들어오며
    # `find_effective`(모드 포트)에 점유자가 생겨 그 근거와 명령을 함께 걷었다. 시간표 쪽
    # 둘은 틱이 `switch_in_window` 를 부르는 바람에 여전히 0이라 명령이 남는다.
    "app/core/domain/services/zone/zone_schedule_service.py": 2,
    "app/core/ports/unit_of_work.py": 1,
}


def test_counting_command_census_is_frozen() -> None:
    """수집기의 **사정거리**가 조용히 깎이지 않는다.

    이 파일의 다른 테스트는 "뽑힌 명령" 만 재므로, 뽑기가 실패한 명령에 대해서는
    아무 말도 하지 않는다 — 그리고 뽑기는 리포맷 한 번에 실패한다(backtick 명령을
    두 줄로 나누면 `_INLINE_CODE` 가 놓친다). 그래서 파일별 개수를 등식으로 박는다.

    빨개졌을 때 고르는 길:
      · 명령을 지웠거나 옮겼으면 → 여기 수를 고친다(그것이 서명이다).
      · 리포맷으로 놓친 것이면 → 명령을 한 줄 backtick 으로 되돌리거나, 들여쓴 명령 줄
        (이어붙이려면 뒤에 `\\`)로 적는다. 수를 낮춰 덮지 마라.
    """
    measured: dict[str, int] = {}
    for entry in _collect():
        key = str(entry.block.path.relative_to(REPO_ROOT))
        measured[key] = measured.get(key, 0) + 1
    assert measured == _COMMAND_CENSUS, (
        "세는 명령 인구조사가 어긋났다 — 사정거리가 깎였거나 명령이 늘었다.\n"
        f"  잰 값: {sorted(measured.items())}\n"
        f"  등록부: {sorted(_COMMAND_CENSUS.items())}"
    )


def test_counting_commands_are_not_summarized_in_prose() -> None:
    """세는 명령 **뒤에 그 출력을 말로 요약하지 않는다.**

    명령이 곧 답이다. 요약은 그 답의 사본이고, 사본은 낡는다 — 이 레포에서 같은 사고가
    반복해서 났다(모듈 docstring). 요약을 지우거나, 요약이 아니라고 판단했으면
    `_MEASURED_SUMMARIES` 에 등록해라.

    NOTE 이 검사는 **어휘**를 볼 뿐 그 문장이 참인지는 모른다. 등록은 "이 문장이 참이다"가
    아니라 "이 문장이 위 명령의 출력 사본이 아니다"에 대한 서명이다.
    """
    offenders: list[str] = []
    for entry in _collect():
        block = entry.block
        rel = str(block.path.relative_to(REPO_ROOT))
        start = entry.last_lineno - block.first_lineno + 1
        for index in range(start, min(start + _SUMMARY_WINDOW, len(block.lines))):
            line = block.lines[index]
            words = sorted({match.group(0) for match in _SUMMARY_VOCAB.finditer(line)})
            if not words:
                continue
            if _MEASURED_SUMMARIES.get((rel, line.strip())):
                continue
            offenders.append(
                f"{rel}:{block.first_lineno + index}: 세는 명령({entry.where}) 뒤에 개수·전칭 "
                f"어휘 {words} 가 있다 — 명령 출력의 사본이면 지우고, 아니면 "
                f"`_MEASURED_SUMMARIES` 에 등록해라.\n    {line.strip()[:120]}"
            )

    assert offenders == [], (
        "세는 명령 옆에 그 출력을 요약한 산문이 있다 — 산문은 조용히 썩고 명령은 다시 "
        "잴 수 있다는 것이 이 규율의 전제인데, 요약을 옆에 두면 그 전제가 무너진다.\n" + "\n".join(offenders)
    )


def test_measured_summary_registry_has_no_stale_entries() -> None:
    """`_MEASURED_SUMMARIES` 의 등록이 실제로 그 자리에 남아 있다.

    등록 키는 `(경로, 줄 본문)` 이라 산문을 고치면 여기서 빨개진다 — 그 빨강이
    "요약을 고쳤으면 다시 서명하라" 는 뜻이다. 등록만 남고 산문이 사라진 경우도 잡는다.
    """
    live: set[tuple[str, str]] = set()
    for entry in _collect():
        block = entry.block
        rel = str(block.path.relative_to(REPO_ROOT))
        start = entry.last_lineno - block.first_lineno + 1
        for index in range(start, min(start + _SUMMARY_WINDOW, len(block.lines))):
            line = block.lines[index]
            if _SUMMARY_VOCAB.search(line):
                live.add((rel, line.strip()))
    stale = sorted(key for key in _MEASURED_SUMMARIES if key not in live)
    assert stale == [], f"`_MEASURED_SUMMARIES` 에 죽은 등록이 있다(산문이 바뀌었거나 사라졌다): {stale}"
