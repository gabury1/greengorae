#!/usr/bin/env python3
"""`06 배선 전환 계획` 의 **구조적 주장**을 기계로 검증한다.

왜 산문이 아니라 검사기인가
---------------------------
그 계획 문서는 두 라운드를 돌았고 두 번 다 반려됐다. 2차 반증 다섯이 **전부 1차
수정이 새로 넣은 것**이었다 — 문서가 596 → 944줄로 크면서 주장 표면이 고치는
속도보다 빨리 넓어졌다. 같은 실패가 이 레포의 clock 규약에서 여섯 번 halt 났고,
원인은 내용이 아니라 형식이었다(전칭·개수 주장을 더 구체적인 전칭·개수 주장으로
교체하고 있었다). 처방은 하나였다 — **산문이 주장하던 것을 검사기로 옮긴다.**
산문은 조용히 썩고 CI 는 못 썩는다. 선례: `tests/unit/test_clock_injection_convention.py`.

재는 것 일곱
------------
  1. ⟨선행⟩ 무결성   — 필드 존재 · 참조 실재 · 순환 없음 · 범위 표기(`A~B`) 없음
  2. ⟨DB⟩ 배정       — 필드 존재 · `tempio_pN` 플레이스홀더 잔존 · 머리 배정표와 일치
  3. 프로비저닝 조상성 — DB 를 쓰는 모든 항목이 P0 을 **위상 조상**으로 갖는가
  4. 병렬 안전성     — 위상상 서로 조상이 아닌(= 같은 시각에 착수 가능한) 쌍 중
                        **같은 DB 를 배정받은 쌍** 전량
  5. 좌표 실재성     — `파일:줄` · `파일:심볼` 의 파일/줄/심볼 실재
  6. ⟨닫기⟩ 경로     — 테스트 경로 실재. **신설 예정 파일은 별도 범주**(없는 게 정상)
  7. 서명 게이트     — 헤더 서명표 ↔ 본문의 ⛔/U-N 표시 일치

규율
----
* 출력은 **사람이 읽는 리포트 + exit code**. 위반이 있으면 non-zero(1), 파싱이
  깨지면 2.
* **각 검사가 무엇을 못 보는지**를 리포트 머리에 적는다. "위반 0" 과
  "검사기가 안 봄" 은 다르다.
* **파싱이 실패하면 조용히 0건을 반환하지 않고 죽는다.** 스캐너가 깨진 날에도
  초록이 나오는 것이 이 레포에서 반복된 실패다. 구조적 전제(항목 수 · 표 존재 ·
  필드 검출률 · 좌표 검출 수)가 무너지면 즉시 exit 2.
* 표준 라이브러리만. `uv run python scripts/check_wiring_plan.py` 로 돈다.

사용법
------
    uv run python scripts/check_wiring_plan.py [문서경로]
    uv run python scripts/check_wiring_plan.py --doc <경로> --repo <경로>
"""

from __future__ import annotations

import argparse
import ast
import re

_SIGN_WORDS = re.compile(r"은수 (?:승인|결정|서명|판단)")
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

# ─────────────────────────────────────────────────────────────────────────────
# 상수
# ─────────────────────────────────────────────────────────────────────────────

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DOC = Path.home() / "Obsidian" / "work" / "그린고래" / "도메인 규칙" / "06 배선 전환 계획.md"

LANG = "⟨"  # ⟨
RANG = "⟩"  # ⟩

#: 이 항목이 갈래 DB 를 만든다. 없으면 첫 항목의 게이트가 하드 실패다.
PROVISIONING_ITEM = "P0"

#: 검사기가 훑지 않는 디렉터리
SKIP_DIRS = {
    ".git",
    ".venv",
    "node_modules",
    "__pycache__",
    ".mypy_cache",
    ".ruff_cache",
    ".pytest_cache",
    ".grimp_cache",
    ".import_linter_cache",
    ".github",
}

#: 좌표로 인정하는 확장자. `.ts` 는 **일부러 뺐다** — FE 레포 좌표라 이 레포에
#: 없는 게 정상이고, 넣으면 검사기가 매번 거짓 빨간불을 낸다(개수만 따로 센다).
COORD_EXTS = ("py", "toml", "json", "ini", "cfg", "yaml", "yml", "sh")
FOREIGN_EXTS = ("ts", "tsx", "js")

FIELD_NAMES = ("선행", "DB", "닫기", "병렬", "트레일러")

STOP_WORDS = ("⛔", "미결", "결정", "확정", "승인")

LIMITS = """\
## 이 검사기가 못 보는 것 — 읽기 전에 (「위반 0」과 「검사기가 안 봄」은 다르다)

[1 선행]   · 선행이 **의미상** 옳은지는 안 본다. 그래프가 닫혀 있고 순환이 없다는
             것만 본다. "이 선행이 진짜 인과인가"(원문의 `H4 → W2` 같은 것)는
             사람이 판정한다.
           · 체크리스트 밖의 §4 병렬 그래프는 **안 읽는다.** 문서가 "선행 필드가
             정답"이라고 못박았으므로 그림과의 불일치는 이 검사기의 사정권 밖이다.
[2 DB]     · DB 가 실제로 존재하는지(`psql`)는 안 본다. 문서 안의 배정 일관성만 본다.
[3 조상성] · P0 이 정말 그 DB 를 만드는지는 안 본다. 항목 id 가 `P0` 이라는 것만 믿는다.
[4 병렬]   · "동시에 착수한다"는 **가능성**만 잰다. 사람이 직렬로 돌리기로 정했으면
             위반이 아니다 — 다만 그 규율은 문서가 아니라 사람 머릿속에 있다.
           · 파일 충돌·좌표 밀림(§0-3 의 고정 UUID 충돌 같은 것)은 안 본다. DB 만 본다.
[5 좌표]   · **줄 번호는 드리프트한다.** 이 검사기는 오늘의 레포 상태만 본다 —
             문서를 쓴 시점의 HEAD 와 다르면 여기가 빨개지는 것이 정상 동작이다.
           · `모듈.함수:줄`(`command_service.process_ack:122-123`) 처럼 확장자가
             없는 좌표, `04:567` 같은 **다른 문서** 좌표는 안 본다.
           · `.ts` 좌표는 FE 레포라 안 본다(개수만 센다).
           · 파일명만 있고 레포에 동명 파일이 여럿이면 `모호`로 분류하고 넘어간다.
[6 닫기]   · 그 경로가 **정말 그 항목을 덮는지**는 안 본다(문서 §8 이 스스로
             "안 재 봤다"고 적어 둔 자리). 경로 실재만 본다.
           · 「신설 예정」 판정은 문서의 산문(`테스트를 신설하는 항목(...)` 문장과
             항목 본문의 "신설")에 기댄다 — 그 문장이 썩으면 이 분류도 썩는다.
[7 서명]   · U-N 의 **내용**이 옳은지는 안 본다. 헤더 표와 본문 표시의 대응만 본다.
[전역]     · 문서 형식에 의존하는 파서다. 형식이 바뀌면 조용히 0건을 내지 않고
             exit 2 로 죽는다(구조 전제 검사).
"""


# ─────────────────────────────────────────────────────────────────────────────
# 예외 · 자료구조
# ─────────────────────────────────────────────────────────────────────────────


class ParseError(RuntimeError):
    """문서 형식이 파서의 전제를 벗어났다. 조용히 0건을 내는 대신 죽는다."""


@dataclass
class Item:
    ident: str
    tag: str
    order: int
    line_no: int
    headline: str
    body_lines: list[tuple[int, str]] = field(default_factory=list)
    fields: dict[str, str] = field(default_factory=dict)
    extra_annotations: list[str] = field(default_factory=list)
    subchecks: int = 0

    @property
    def block_text(self) -> str:
        return "\n".join([self.headline] + [t for _, t in self.body_lines])


@dataclass
class Violation:
    check: str
    item: str
    message: str


@dataclass
class Note:
    check: str
    message: str


# ─────────────────────────────────────────────────────────────────────────────
# 문서 파싱
# ─────────────────────────────────────────────────────────────────────────────

ITEM_RE = re.compile(r"^- \[[ xX]\]\s+(?P<rest>.*)$")
SUBITEM_RE = re.compile(r"^\s+- \[[ xX]\]\s+(?P<rest>.*)$")
HEADING_RE = re.compile(r"^#{1,6}\s")
ID_RE = re.compile(r"^(?:\{(?P<tag>[A-Za-z]+)\}\s*)?\*\*(?P<id>[A-Za-z][A-Za-z0-9\-ㄱ-힝]*)\*\*")
STRUCK_RE = re.compile(r"^~~")
FIELD_RE = re.compile(rf"{LANG}([^{RANG}]*){RANG}")


def read_doc(path: Path) -> list[str]:
    if not path.is_file():
        raise ParseError(f"문서를 못 찾았다: {path}")
    text = path.read_text(encoding="utf-8")
    if LANG not in text:
        raise ParseError(
            f"문서에 {LANG}…{RANG} 필드가 하나도 없다 — 형식이 바뀌었거나 잘못된 파일이다: {path}"
        )
    return text.splitlines()


def parse_items(lines: list[str]) -> tuple[list[Item], list[str]]:
    """체크리스트 최상위 항목을 뽑는다. 취소선(~~W6~~) 항목은 별도로 돌려준다."""
    items: list[Item] = []
    struck: list[str] = []
    current: Item | None = None
    order = 0

    for idx, raw in enumerate(lines, start=1):
        m = ITEM_RE.match(raw)
        if m:
            rest = m.group("rest")
            if STRUCK_RE.match(rest):
                struck.append(f"L{idx}: {rest[:70]}")
                current = None
                continue
            idm = ID_RE.match(rest)
            if not idm:
                raise ParseError(
                    f"L{idx}: 체크리스트 항목인데 **ID** 를 못 읽었다 → {rest[:80]!r}\n"
                    "  (형식이 바뀌었다. 조용히 넘기지 않는다.)"
                )
            current = Item(
                ident=idm.group("id"),
                tag=idm.group("tag") or "",
                order=order,
                line_no=idx,
                headline=rest,
            )
            order += 1
            items.append(current)
            continue

        if current is None:
            continue
        if HEADING_RE.match(raw) or raw.strip() == "---":
            current = None
            continue
        if SUBITEM_RE.match(raw):
            current.subchecks += 1
        current.body_lines.append((idx, raw))

    if len(items) < 10:
        raise ParseError(f"항목을 {len(items)}개밖에 못 읽었다. 파서가 깨졌다고 본다(최소 10 기대).")

    dupes = [i for i in {it.ident for it in items} if sum(1 for x in items if x.ident == i) > 1]
    if dupes:
        raise ParseError(f"항목 id 가 중복이다: {sorted(dupes)}")

    return items, struck


def attach_fields(items: list[Item]) -> None:
    """항목 블록에서 ⟨필드⟩ 를 뜯는다.

    항목 줄 자체 + 이어지는 **평범한 줄**만 본다. 하위 체크박스(`  - [ ]`)와
    인용 노트(`>`)는 뺀다 — 노트에는 "원문 선행 …를 걷었다" 같은 **이력**이
    들어 있어서 현재 선행과 섞으면 안 된다.
    """
    for it in items:
        sources = [it.headline]
        for _, raw in it.body_lines:
            s = raw.strip()
            if s.startswith("- [") or s.startswith("> ") or s.startswith(">"):
                continue
            sources.append(raw)
        for src in sources:
            for content in FIELD_RE.findall(src):
                head, sep, tail = content.partition(":")
                key = re.sub(r"[*`\s]", "", head)
                if sep and key in FIELD_NAMES:
                    if key in it.fields:
                        it.fields[key] += " ;; " + tail.strip()
                    else:
                        it.fields[key] = tail.strip()
                else:
                    it.extra_annotations.append(content.strip())

    covered = sum(1 for it in items if "선행" in it.fields)
    if covered < len(items) // 2:
        raise ParseError(f"⟨선행⟩ 을 {covered}/{len(items)} 항목에서만 읽었다 — 필드 파서가 깨졌다고 본다.")
    covered_db = sum(1 for it in items if "DB" in it.fields)
    if covered_db < len(items) // 2:
        raise ParseError(f"⟨DB⟩ 를 {covered_db}/{len(items)} 항목에서만 읽었다 — 필드 파서가 깨졌다고 본다.")


def parse_db_table(lines: list[str]) -> dict[str, str]:
    """머리의 DB 배정표(`| \\`tempio_p1\\` | 갈래 | 항목 · 항목 · … |`)를 읽는다."""
    mapping: dict[str, str] = {}
    for raw in lines:
        if not raw.startswith("|"):
            continue
        cells = [c.strip() for c in raw.strip().strip("|").split("|")]
        if len(cells) < 3:
            continue
        dbm = re.fullmatch(r"`(tempio_p\w+)`", cells[0])
        if not dbm:
            continue
        db = dbm.group(1)
        for tok in cells[-1].split("·"):
            ident = re.sub(r"[*`~]", "", tok).strip()
            if not ident:
                continue
            mapping[ident] = db
    if not mapping:
        raise ParseError("머리의 DB 배정표를 못 읽었다 — 표 형식이 바뀌었다.")
    return mapping


def parse_signature_table(lines: list[str]) -> list[dict]:
    """헤더의 「착수 전 은수 서명」 표를 읽는다."""
    rows: list[dict] = []
    in_section = False
    for raw in lines:
        if raw.startswith("####"):
            in_section = "은수 서명" in raw
            continue
        if raw.startswith("###"):
            in_section = False
            continue
        if not in_section or not raw.startswith("|"):
            continue
        cells = [c.strip() for c in raw.strip().strip("|").split("|")]
        if len(cells) < 4:
            continue
        um = re.search(r"U-(\d+)", cells[0])
        if not um:
            continue
        targets = [
            re.sub(r"[*`~]", "", t).strip() for t in cells[1].split("·") if re.sub(r"[*`~]", "", t).strip()
        ]
        rows.append(
            {
                "u": f"U-{um.group(1)}",
                "targets": targets,
                "blocking": "⛔" in cells[-1],
                "raw": raw,
            }
        )
    if not rows:
        raise ParseError("헤더의 서명표를 못 읽었다 — 표 형식이 바뀌었다.")
    return rows


def parse_planned_new_tests(lines: list[str]) -> set[str]:
    """「테스트를 신설하는 항목(H1a·N6·N7)」 문장에서 신설 예정 항목을 뽑는다."""
    for raw in lines:
        m = re.search(r"테스트를 신설하는 항목\(([^)]*)\)", raw)
        if m:
            return {
                re.sub(r"[*`~]", "", t).strip()
                for t in m.group(1).split("·")
                if re.sub(r"[*`~]", "", t).strip()
            }
    return set()


# ─────────────────────────────────────────────────────────────────────────────
# 선행 토큰
# ─────────────────────────────────────────────────────────────────────────────


@dataclass
class PrereqToken:
    raw: str
    kind: str  # "item" | "signature" | "none" | "range"
    value: str
    u_number: str | None = None


def parse_prereq(text: str) -> list[PrereqToken]:
    out: list[PrereqToken] = []
    for part in text.split("·"):
        raw = part.strip()
        if not raw:
            continue
        um = re.search(r"U-(\d+)", raw)
        if "은수" in raw or um or "§7" in raw:
            out.append(PrereqToken(raw, "signature", raw, f"U-{um.group(1)}" if um else None))
            continue
        clean = re.sub(r"~~.*?~~", "", raw)
        clean = re.sub(r"[*`]", "", clean)
        clean = re.sub(r"\([^)]*\)", "", clean)
        clean = re.sub(r"\s*(필수|확정|결정|승인|먼저)\s*$", "", clean).strip()
        if not clean:
            continue
        if clean in ("없음", "none"):
            out.append(PrereqToken(raw, "none", clean))
            continue
        if "~" in clean:
            out.append(PrereqToken(raw, "range", clean))
            continue
        out.append(PrereqToken(raw, "item", clean))
    return out


# ─────────────────────────────────────────────────────────────────────────────
# 레포 인덱스
# ─────────────────────────────────────────────────────────────────────────────


class RepoIndex:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.by_basename: dict[str, list[Path]] = defaultdict(list)
        self.all_files: list[Path] = []
        for path in root.rglob("*"):
            if not path.is_file():
                continue
            if any(part in SKIP_DIRS for part in path.relative_to(root).parts):
                continue
            self.all_files.append(path)
            self.by_basename[path.name].append(path)
        if len(self.all_files) < 50:
            raise ParseError(
                f"레포 파일을 {len(self.all_files)}개밖에 못 찾았다 — 레포 경로가 틀렸다: {root}"
            )
        self._lines: dict[Path, int] = {}
        self._symbols: dict[Path, dict[str, list[int]]] = {}
        self._global_symbols: dict[str, list[tuple[Path, int]]] | None = None

    def resolve(self, ref: str) -> tuple[str, list[Path]]:
        """'ok' | 'missing' | 'ambiguous' + 후보들.

        경로가 부분(`ports/queries/device_queries.py` — 앞의 `app/core/` 생략)일
        수 있으므로 접미사 일치도 시도한다.
        """
        if "/" in ref:
            cand = self.root / ref
            if cand.is_file():
                return "ok", [cand]
            suffix_hits = [p for p in self.all_files if str(p).endswith("/" + ref)]
            if len(suffix_hits) == 1:
                return "ok", suffix_hits
            if len(suffix_hits) > 1:
                return "ambiguous", suffix_hits
            return "missing", []
        hits = self.by_basename.get(ref, [])
        if not hits:
            return "missing", []
        if len(hits) > 1:
            return "ambiguous", hits
        return "ok", hits

    def line_count(self, path: Path) -> int:
        if path not in self._lines:
            try:
                self._lines[path] = len(path.read_text(encoding="utf-8").splitlines())
            except (OSError, UnicodeDecodeError):
                self._lines[path] = -1
        return self._lines[path]

    def symbols(self, path: Path) -> dict[str, list[int]]:
        """이름 → 정의 줄 후보(데코레이터 첫 줄과 `def` 줄 둘 다 담는다)."""
        if path in self._symbols:
            return self._symbols[path]
        table: dict[str, list[int]] = defaultdict(list)
        if path.suffix == ".py":
            try:
                tree = ast.parse(path.read_text(encoding="utf-8"))
            except (OSError, SyntaxError, UnicodeDecodeError):
                tree = None
            if tree is not None:
                for node in ast.walk(tree):
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        table[node.name].append(node.lineno)
                        for dec in node.decorator_list:
                            table[node.name].append(dec.lineno)
                    elif isinstance(node, ast.Assign):
                        for tgt in node.targets:
                            if isinstance(tgt, ast.Name):
                                table[tgt.id].append(node.lineno)
                    elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                        table[node.target.id].append(node.lineno)
        self._symbols[path] = table
        return table

    def global_symbols(self) -> dict[str, list[tuple[Path, int]]]:
        if self._global_symbols is None:
            table: dict[str, list[tuple[Path, int]]] = defaultdict(list)
            for path in self.all_files:
                if path.suffix != ".py":
                    continue
                for name, linenos in self.symbols(path).items():
                    table[name].append((path, min(linenos)))
            self._global_symbols = table
        return self._global_symbols


# ─────────────────────────────────────────────────────────────────────────────
# 그래프
# ─────────────────────────────────────────────────────────────────────────────


def build_graph(items: list[Item]) -> dict[str, set[str]]:
    graph: dict[str, set[str]] = {it.ident: set() for it in items}
    known = set(graph)
    for it in items:
        for tok in parse_prereq(it.fields.get("선행", "")):
            if tok.kind == "item" and tok.value in known:
                graph[it.ident].add(tok.value)
    return graph


def ancestors_of(graph: dict[str, set[str]], node: str) -> set[str]:
    seen: set[str] = set()
    stack = list(graph.get(node, ()))
    while stack:
        cur = stack.pop()
        if cur in seen:
            continue
        seen.add(cur)
        stack.extend(graph.get(cur, ()))
    return seen


def find_cycles(graph: dict[str, set[str]]) -> list[list[str]]:
    cycles: list[list[str]] = []
    color: dict[str, int] = defaultdict(int)  # 0 white 1 grey 2 black
    stack: list[str] = []

    def walk(node: str) -> None:
        color[node] = 1
        stack.append(node)
        for nxt in sorted(graph.get(node, ())):
            if color[nxt] == 0:
                walk(nxt)
            elif color[nxt] == 1:
                cyc = stack[stack.index(nxt) :] + [nxt]
                if cyc not in cycles:
                    cycles.append(cyc)
        stack.pop()
        color[node] = 2

    for node in sorted(graph):
        if color[node] == 0:
            walk(node)
    return cycles


# ─────────────────────────────────────────────────────────────────────────────
# 좌표
# ─────────────────────────────────────────────────────────────────────────────

_EXT_ALT = "|".join(COORD_EXTS)
FILE_LINE_RE = re.compile(
    rf"(?P<path>[A-Za-z0-9_][A-Za-z0-9_./-]*\.(?:{_EXT_ALT}))"
    rf":(?P<nums>\d+(?:[-,]\d+)*)"
    rf"(?:`?\s+(?:class\s+|def\s+|async\s+def\s+)?(?P<sym>[A-Za-z_][A-Za-z0-9_]*))?"
)
FOREIGN_LINE_RE = re.compile(rf"[A-Za-z0-9_][A-Za-z0-9_./-]*\.(?:{'|'.join(FOREIGN_EXTS)}):\d+")
PYTEST_SYM_RE = re.compile(r"(?P<path>[A-Za-z0-9_][A-Za-z0-9_./-]*\.py)::(?P<sym>[A-Za-z_][A-Za-z0-9_]*)")
BARE_LINE_SYM_RE = re.compile(
    r"`:(?P<num>\d+)\s+(?:class\s+|def\s+|async\s+def\s+)?(?P<sym>[A-Za-z_][A-Za-z0-9_]*)"
)


@dataclass
class Coord:
    line_no: int
    kind: str  # "file:line" | "file:line+symbol" | "file::symbol" | "bare:line+symbol"
    ref: str
    nums: list[int]
    symbol: str | None
    text: str


def extract_coords(lines: list[str]) -> tuple[list[Coord], int]:
    coords: list[Coord] = []
    foreign = 0
    for idx, raw in enumerate(lines, start=1):
        foreign += len(FOREIGN_LINE_RE.findall(raw))
        consumed_spans: list[tuple[int, int]] = []
        for m in PYTEST_SYM_RE.finditer(raw):
            coords.append(Coord(idx, "file::symbol", m.group("path"), [], m.group("sym"), m.group(0)))
            consumed_spans.append(m.span())
        for m in FILE_LINE_RE.finditer(raw):
            if any(s <= m.start() < e for s, e in consumed_spans):
                continue
            nums = [int(n) for n in re.findall(r"\d+", m.group("nums"))]
            sym = m.group("sym")
            coords.append(
                Coord(
                    idx,
                    "file:line+symbol" if sym else "file:line",
                    m.group("path"),
                    nums,
                    sym,
                    m.group(0),
                )
            )
            consumed_spans.append(m.span())
        for m in BARE_LINE_SYM_RE.finditer(raw):
            if any(s <= m.start() < e for s, e in consumed_spans):
                continue
            coords.append(
                Coord(
                    idx,
                    "bare:line+symbol",
                    "",
                    [int(m.group("num"))],
                    m.group("sym"),
                    m.group(0).lstrip("`"),
                )
            )
    if len(coords) < 20:
        raise ParseError(f"좌표를 {len(coords)}개밖에 못 뽑았다 — 좌표 파서가 깨졌다고 본다(최소 20 기대).")
    return coords, foreign


# ─────────────────────────────────────────────────────────────────────────────
# 리포트
# ─────────────────────────────────────────────────────────────────────────────


class Report:
    def __init__(self) -> None:
        self.violations: list[Violation] = []
        self.notes: list[Note] = []
        self.out: list[str] = []

    def h(self, title: str) -> None:
        self.out.append("")
        self.out.append(title)
        self.out.append("-" * len(title))

    def p(self, text: str = "") -> None:
        self.out.append(text)

    def fail(self, check: str, item: str, message: str) -> None:
        self.violations.append(Violation(check, item, message))
        self.out.append(f"  [FAIL] {item:<8} {message}")

    def warn(self, check: str, message: str) -> None:
        self.notes.append(Note(check, message))
        self.out.append(f"  [WARN] {message}")

    def info(self, message: str) -> None:
        self.out.append(f"  [INFO] {message}")

    def ok(self, message: str) -> None:
        self.out.append(f"  [OK]   {message}")

    def render(self) -> str:
        return "\n".join(self.out)


# ─────────────────────────────────────────────────────────────────────────────
# 검사 1 — ⟨선행⟩ 무결성
# ─────────────────────────────────────────────────────────────────────────────


def check_prereqs(rep: Report, items: list[Item], graph: dict[str, set[str]]) -> None:
    rep.h("1. ⟨선행⟩ 무결성 — 필드 존재 · 참조 실재 · 순환 · 범위 표기")
    known = {it.ident for it in items}
    missing = [it for it in items if "선행" not in it.fields]
    for it in missing:
        rep.fail("선행", it.ident, f"L{it.line_no}: ⟨선행⟩ 필드가 없다")
    dangling = 0
    ranges = 0
    roots: list[str] = []
    for it in items:
        text = it.fields.get("선행")
        if text is None:
            continue
        toks = parse_prereq(text)
        if not toks:
            rep.fail("선행", it.ident, f"L{it.line_no}: ⟨선행⟩ 이 비어 있다 → {text!r}")
            continue
        for tok in toks:
            if tok.kind == "range":
                ranges += 1
                rep.fail(
                    "선행",
                    it.ident,
                    f"L{it.line_no}: 범위 표기 `{tok.value}` — 기계가 못 읽는다. 말단 항목 이름만 적어라",
                )
            elif tok.kind == "item" and tok.value not in known:
                dangling += 1
                rep.fail(
                    "선행",
                    it.ident,
                    f"L{it.line_no}: 없는 항목을 참조한다 → `{tok.value}`",
                )
        if all(t.kind == "none" for t in toks):
            roots.append(it.ident)
        elif not any(t.kind == "item" for t in toks):
            roots.append(it.ident)

    cycles = find_cycles(graph)
    for cyc in cycles:
        rep.fail("선행", cyc[0], "순환: " + " → ".join(cyc))

    if not missing and not dangling and not ranges and not cycles:
        rep.ok(f"항목 {len(items)}개 — 필드 전량 존재 · 참조 전량 실재 · 범위 표기 0 · 순환 0")
    rep.info(f"위상 루트(선행이 항목이 아닌 것): {', '.join(roots) or '없음'}")


# ─────────────────────────────────────────────────────────────────────────────
# 검사 2 — ⟨DB⟩ 배정
# ─────────────────────────────────────────────────────────────────────────────


def check_db(rep: Report, items: list[Item], db_table: dict[str, str]) -> dict[str, str]:
    rep.h("2. ⟨DB⟩ 배정 — 필드 존재 · 플레이스홀더 · 머리 배정표와 일치")
    assigned: dict[str, str] = {}
    for it in items:
        raw = it.fields.get("DB")
        if raw is None:
            rep.fail("DB", it.ident, f"L{it.line_no}: ⟨DB⟩ 필드가 없다")
            continue
        value = re.sub(r"[*`\s]", "", raw)
        if re.fullmatch(r"tempio_p\d+", value):
            assigned[it.ident] = value
            continue
        if re.search(r"tempio_pN|<[^>]*>", value):
            rep.fail(
                "DB",
                it.ident,
                f"L{it.line_no}: 플레이스홀더가 남았다 → `{value}` (N 을 못박아라)",
            )
        else:
            rep.fail("DB", it.ident, f"L{it.line_no}: ⟨DB⟩ 값을 못 읽었다 → `{value}`")

    known = {it.ident for it in items}
    for ident, db in sorted(db_table.items()):
        if ident not in known:
            rep.fail("DB", ident, f"머리 배정표에 있는데 체크리스트에 항목이 없다({db})")
        elif ident in assigned and assigned[ident] != db:
            rep.fail(
                "DB",
                ident,
                f"배정표는 {db} 인데 항목 ⟨DB⟩ 는 {assigned[ident]} 다",
            )
    for ident in sorted(known - set(db_table)):
        rep.fail("DB", ident, "머리 DB 배정표에 안 실렸다")

    counts: dict[str, int] = defaultdict(int)
    for db in assigned.values():
        counts[db] += 1
    rep.info("배정 분포: " + ", ".join(f"{db}={n}" for db, n in sorted(counts.items())))
    if len(assigned) == len(items) and not any(v.check == "DB" for v in rep.violations):
        rep.ok(f"항목 {len(items)}개 전량 배정 · 플레이스홀더 0 · 배정표 일치")
    return assigned


# ─────────────────────────────────────────────────────────────────────────────
# 검사 3 — 프로비저닝 조상성
# ─────────────────────────────────────────────────────────────────────────────


def check_provisioning(
    rep: Report,
    items: list[Item],
    graph: dict[str, set[str]],
    assigned: dict[str, str],
) -> None:
    rep.h(f"3. 프로비저닝 조상성 — DB 를 쓰는 항목이 {PROVISIONING_ITEM} 을 위상 조상으로 갖는가")
    known = {it.ident for it in items}
    if PROVISIONING_ITEM not in known:
        rep.fail(
            "조상성",
            PROVISIONING_ITEM,
            f"프로비저닝 항목 `{PROVISIONING_ITEM}` 이 체크리스트에 없다 — "
            "없는 DB 는 skip 이 아니라 하드 실패다",
        )
        return
    orphans: list[str] = []
    for it in items:
        if it.ident == PROVISIONING_ITEM:
            continue
        if it.ident not in assigned:
            continue
        if PROVISIONING_ITEM not in ancestors_of(graph, it.ident):
            orphans.append(it.ident)
    for ident in orphans:
        rep.fail(
            "조상성",
            ident,
            f"⟨DB: {assigned[ident]}⟩ 를 쓰는데 {PROVISIONING_ITEM} 이 위상 조상이 아니다 "
            "— 이 항목부터 착수하면 DB 가 없어 게이트가 하드 실패한다",
        )
    if orphans:
        rep.info(
            f"조상 없는 {len(orphans)}개의 위상 루트를 거슬러 보면: "
            + ", ".join(
                sorted({r for o in orphans for r in (ancestors_of(graph, o) | {o}) if not graph.get(r)})
            )
        )
    else:
        rep.ok(f"DB 를 쓰는 {len(assigned) - 1}개 항목 전부가 {PROVISIONING_ITEM} 을 조상으로 갖는다")


# ─────────────────────────────────────────────────────────────────────────────
# 검사 4 — 병렬 안전성
# ─────────────────────────────────────────────────────────────────────────────


def check_parallel(
    rep: Report,
    items: list[Item],
    graph: dict[str, set[str]],
    assigned: dict[str, str],
) -> None:
    rep.h("4. 병렬 안전성 — 위상상 서로 조상이 아닌 쌍 중 같은 DB 를 받은 쌍 전량")
    order = {it.ident: it.order for it in items}
    anc = {it.ident: ancestors_of(graph, it.ident) for it in items}
    per_db: dict[str, list[tuple[str, str]]] = defaultdict(list)
    idents = [it.ident for it in items if it.ident in assigned]
    for i, a in enumerate(idents):
        for b in idents[i + 1 :]:
            if assigned[a] != assigned[b]:
                continue
            if a in anc[b] or b in anc[a]:
                continue
            per_db[assigned[a]].append((a, b))

    total = sum(len(v) for v in per_db.values())
    if total == 0:
        rep.ok("같은 DB 를 받은 동시 착수 가능 쌍 0")
        return

    for db in sorted(per_db):
        pairs = per_db[db]
        rep.p(f"  [FAIL] {db}: {len(pairs)}쌍")
        partners: dict[str, list[str]] = defaultdict(list)
        for a, b in pairs:
            first, second = sorted((a, b), key=lambda x: order[x])
            partners[first].append(second)
        for a in sorted(partners, key=lambda x: order[x]):
            names = sorted(partners[a], key=lambda x: order[x])
            rep.p(f"           {a:<8} ∥ {', '.join(names)}")
        rep.violations.append(Violation("병렬", db, f"{len(pairs)}쌍이 같은 DB 로 동시 착수 가능하다"))
    rep.info(
        "이 쌍들은 「사람이 직렬로 돌리기로 했다」면 실무상 안전하다 — 다만 그 규율이 "
        "선행 필드에 없으므로 dev-cycle 은 동시에 굴릴 수 있다."
    )


# ─────────────────────────────────────────────────────────────────────────────
# 검사 5 — 좌표 실재성
# ─────────────────────────────────────────────────────────────────────────────


def check_coords(rep: Report, coords: list[Coord], foreign: int, repo: RepoIndex) -> None:
    rep.h("5. 좌표 실재성 — 파일 · 줄 · 심볼")
    stats: dict[str, int] = defaultdict(int)
    ambiguous: list[str] = []
    for c in coords:
        stats[c.kind] += 1
        if c.kind == "bare:line+symbol":
            # 파일 이름이 없는 문맥 의존 좌표(`:114 test_x`). 레포 전체에서 그
            # 심볼의 정의를 찾아 줄이 맞는지 본다 — 후보가 여럿이어도 **아무도**
            # 그 줄을 갖지 않으면 드리프트로 본다.
            sym_hits = repo.global_symbols().get(c.symbol or "", [])
            cited = c.nums[0]
            matched = [(p, ln) for p, ln in sym_hits if cited in repo.symbols(p).get(c.symbol or "", [])]
            if not sym_hits:
                rep.fail(
                    "좌표",
                    f"L{c.line_no}",
                    f"`{c.text}` — 심볼 `{c.symbol}` 이 레포에 없다",
                )
            elif matched:
                pass
            elif len(sym_hits) == 1:
                path, lineno = sym_hits[0]
                rep.fail(
                    "좌표",
                    f"L{c.line_no}",
                    f"`{c.text}` — 실제 정의는 {path.relative_to(repo.root)}:{lineno} (줄 드리프트)",
                )
            else:
                ambiguous.append(
                    f"L{c.line_no} `:{cited} {c.symbol}`({len(sym_hits)}곳, 어느 후보도 그 줄이 아니다)"
                )
            continue

        status, hits = repo.resolve(c.ref)
        if status == "missing":
            rep.fail(
                "좌표",
                f"L{c.line_no}",
                f"`{c.text}` — 그런 파일이 레포에 없다: {c.ref} "
                "(축약 표기라면 기계가 못 읽는다 — 레포 상대경로로 적어라)",
            )
            continue
        if status == "ambiguous":
            ambiguous.append(f"L{c.line_no} `{c.ref}`({len(hits)}곳)")
            continue
        path = hits[0]
        n_lines = repo.line_count(path)
        rel = path.relative_to(repo.root)
        for num in c.nums:
            if n_lines >= 0 and num > n_lines:
                rep.fail(
                    "좌표",
                    f"L{c.line_no}",
                    f"`{c.text}` — {rel} 는 {n_lines}줄인데 :{num} 을 가리킨다",
                )
        if len(c.nums) >= 2 and c.nums[0] > c.nums[-1] and "-" in c.text:
            rep.fail("좌표", f"L{c.line_no}", f"`{c.text}` — 줄 범위가 거꾸로다")
        if c.symbol:
            table = repo.symbols(path)
            if c.symbol not in table:
                rep.fail(
                    "좌표",
                    f"L{c.line_no}",
                    f"`{c.text}` — 심볼 `{c.symbol}` 이 {rel} 에 없다",
                )
            elif c.nums and c.nums[0] not in table[c.symbol]:
                rep.fail(
                    "좌표",
                    f"L{c.line_no}",
                    f"`{c.text}` — `{c.symbol}` 의 실제 정의는 {rel}:{min(table[c.symbol])} (줄 드리프트)",
                )

    line_only = stats["file:line"]
    symbolic = stats["file:line+symbol"] + stats["file::symbol"] + stats["bare:line+symbol"]
    rep.info(
        f"좌표 {len(coords)}개 — 줄 번호만: {line_only} · 심볼 동반: {symbolic} "
        f"(file::symbol {stats['file::symbol']} · file:line+symbol "
        f"{stats['file:line+symbol']} · bare:line+symbol {stats['bare:line+symbol']})"
    )
    rep.warn(
        "좌표",
        f"줄 번호만 있는 좌표가 {line_only}개다. **줄 번호는 드리프트한다** — "
        "커밋 하나에 문서 전체가 조용히 틀려진다. 가능한 것은 "
        "`파일:심볼`(`파일.py::심볼` 또는 `파일.py:줄 심볼`)로 바꿔라. "
        "심볼이 동반되면 이 검사기가 줄 드리프트를 자동으로 잡는다.",
    )
    if ambiguous:
        rep.info(f"동명 파일이 여럿이라 못 정한 좌표 {len(ambiguous)}건: {', '.join(ambiguous[:8])}")
    if foreign:
        rep.info(f"FE 레포(.ts) 좌표 {foreign}건은 이 레포 밖이라 안 봤다")


# ─────────────────────────────────────────────────────────────────────────────
# 검사 6 — ⟨닫기⟩ 경로
# ─────────────────────────────────────────────────────────────────────────────

PATH_TOKEN_RE = re.compile(r"(?:tests|app|docs|scripts|migrations)/[A-Za-z0-9_./*-]+")
PLACEHOLDER_RE = re.compile(r"<[^>]+>")


def check_closing_paths(rep: Report, items: list[Item], planned_new: set[str]) -> None:
    rep.h("6. ⟨닫기⟩ 경로 실재성 — 신설 예정 파일은 별도 범주")
    if planned_new:
        rep.info(f"문서가 「신설」이라 밝힌 항목: {', '.join(sorted(planned_new))}")
    else:
        rep.warn(
            "닫기",
            "「테스트를 신설하는 항목(...)」 문장을 못 찾았다 — 신설 예정 분류가 "
            "항목 본문의 '신설' 단어에만 기댄다",
        )

    missing_real: list[str] = []
    planned_missing: list[str] = []
    checked = 0
    for it in items:
        text = it.fields.get("닫기")
        if text is None:
            rep.fail("닫기", it.ident, f"L{it.line_no}: ⟨닫기⟩ 필드가 없다")
            continue
        for ph in PLACEHOLDER_RE.findall(text):
            rep.fail("닫기", it.ident, f"L{it.line_no}: 닫는 명령에 플레이스홀더 `{ph}`")
        tokens = sorted(set(PATH_TOKEN_RE.findall(text)))
        if not tokens:
            rep.info(f"{it.ident}: ⟨닫기⟩ 에 경로가 없다(설명형) — 경로 검사 대상 아님")
            continue
        creates_new = it.ident in planned_new or "신설" in it.block_text
        for tok in tokens:
            checked += 1
            if "*" in tok:
                if not list(REPO_ROOT.glob(tok)):
                    if creates_new:
                        planned_missing.append(f"{it.ident}:{tok}")
                    else:
                        missing_real.append(f"{it.ident}:{tok}")
                        rep.fail("닫기", it.ident, f"글로브가 아무것도 안 맞는다 → {tok}")
                continue
            target = REPO_ROOT / tok
            if target.exists():
                continue
            if creates_new:
                planned_missing.append(f"{it.ident}:{tok}")
            else:
                missing_real.append(f"{it.ident}:{tok}")
                rep.fail("닫기", it.ident, f"경로가 없다 → {tok}")

    rep.info(f"닫는 명령 경로 {checked}건 검사")
    if planned_missing:
        rep.info(
            f"신설 예정이라 아직 없는 것 {len(planned_missing)}건(위반 아님): " + ", ".join(planned_missing)
        )
    if not missing_real:
        rep.ok("실재해야 할 경로 전량 존재")


# ─────────────────────────────────────────────────────────────────────────────
# 검사 7 — 서명 게이트
# ─────────────────────────────────────────────────────────────────────────────


def check_signature_gates(rep: Report, items: list[Item], sig_rows: list[dict]) -> None:
    rep.h("7. 서명 게이트 — 헤더 서명표 ↔ 본문의 ⛔ / U-N 표시")
    by_id = {it.ident: it for it in items}
    header_us = {row["u"] for row in sig_rows}
    rep.info(
        "헤더 서명표: "
        + ", ".join(f"{r['u']}→{'·'.join(r['targets'])}{'⛔' if r['blocking'] else ''}" for r in sig_rows)
    )

    # 본문에서 게이트 표시를 뽑는다: 항목 줄 + ⟨⟩ 필드만 본다(인용 노트는 이력이다).
    body_marks: dict[str, set[str]] = defaultdict(set)
    unnumbered: list[tuple[str, str]] = []
    for it in items:
        surfaces = [it.headline] + list(it.fields.values()) + it.extra_annotations
        for surface in surfaces:
            for um in re.finditer(r"U-(\d+)", surface):
                body_marks[it.ident].add(f"U-{um.group(1)}")
            # 이 문서가 실제로 쓰는 서명 어휘 넷을 전부 본다. 2026-08-01 검수가
            # "승인·결정" 둘만 보는 것을 실측으로 잡았다 — 정작 헤더 절 제목이 "은수 서명",
            # §7 제목이 "은수 판단 필요" 라 빠진 둘이 이 문서 자신의 어휘였다.
            # ⚠️ 어휘를 늘릴 때는 여기와 리포트의 「못 보는 것」 절을 함께 고쳐라.
            if _SIGN_WORDS.search(surface) and not re.search(r"U-\d+", surface):
                if it.ident not in {i for i, _ in unnumbered}:
                    snippet = _SIGN_WORDS.search(surface)
                    snippet = re.search(r".{0,30}" + re.escape(snippet.group(0)) + r".{0,30}", surface)
                    unnumbered.append((it.ident, (snippet.group(0) if snippet else surface)[:80].strip()))

    for row in sig_rows:
        for target in row["targets"]:
            if target not in by_id:
                rep.fail(
                    "서명",
                    row["u"],
                    f"헤더 서명표가 없는 항목을 가리킨다 → `{target}`",
                )
                continue
            if row["u"] not in body_marks[target]:
                msg = f"헤더는 {row['u']} 가 `{target}` 을 멈춘다는데 본문 항목에 그 표시가 없다"
                if row["blocking"]:
                    rep.fail("서명", target, "⛔ " + msg)
                else:
                    rep.warn("서명", msg + " (조건부라 경고)")

    for ident, marks in sorted(body_marks.items(), key=lambda kv: by_id[kv[0]].order):
        for mark in sorted(marks):
            if mark in header_us:
                continue
            surface = " ".join(
                [by_id[ident].headline] + list(by_id[ident].fields.values()) + by_id[ident].extra_annotations
            )
            window = ""
            m = re.search(rf".{{0,40}}{re.escape(mark)}.{{0,20}}", surface)
            if m:
                window = m.group(0)
            if any(w in window for w in STOP_WORDS):
                rep.fail(
                    "서명",
                    ident,
                    f"본문이 {mark} 을 정지 신호로 달고 있는데 헤더 서명표에 없다 → …{window.strip()}…",
                )
            else:
                rep.info(f"{ident}: {mark} 참조(정지 신호 아님) — 헤더 표 밖")

    for ident, surface in unnumbered:
        rep.fail(
            "서명",
            ident,
            f"번호 없는 서명이 박혀 있다(U-N 을 붙여 헤더 표에 올려라) → {surface}",
        )

    if not any(v.check == "서명" for v in rep.violations):
        rep.ok("헤더 서명표와 본문 표시가 일치한다")


# ─────────────────────────────────────────────────────────────────────────────
# main
# ─────────────────────────────────────────────────────────────────────────────


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="배선 전환 계획의 구조적 주장 검사기")
    ap.add_argument("doc", nargs="?", default=None, help="계획 문서 경로")
    ap.add_argument("--doc", dest="doc_opt", default=None)
    ap.add_argument("--repo", dest="repo", default=str(REPO_ROOT))
    args = ap.parse_args(argv)

    doc_path = Path(args.doc_opt or args.doc or DEFAULT_DOC).expanduser()
    repo_root = Path(args.repo).expanduser().resolve()

    lines = read_doc(doc_path)
    items, struck = parse_items(lines)
    attach_fields(items)
    db_table = parse_db_table(lines)
    sig_rows = parse_signature_table(lines)
    planned_new = parse_planned_new_tests(lines)
    coords, foreign = extract_coords(lines)
    repo = RepoIndex(repo_root)
    graph = build_graph(items)

    rep = Report()
    rep.p("=" * 78)
    rep.p("배선 계획 구조 검사 — scripts/check_wiring_plan.py")
    rep.p("=" * 78)
    rep.p(f"문서: {doc_path}")
    rep.p(f"      {len(lines)}줄 · 항목 {len(items)} · 하위 체크박스 {sum(i.subchecks for i in items)}")
    rep.p(f"레포: {repo_root} ({len(repo.all_files)} 파일)")
    if struck:
        rep.p(f"취소선으로 뺀 항목 {len(struck)}: " + " / ".join(struck))
    rep.p()
    rep.p(LIMITS)

    check_prereqs(rep, items, graph)
    assigned = check_db(rep, items, db_table)
    check_provisioning(rep, items, graph, assigned)
    check_parallel(rep, items, graph, assigned)
    check_coords(rep, coords, foreign, repo)
    check_closing_paths(rep, items, planned_new)
    check_signature_gates(rep, items, sig_rows)

    rep.h("요약")
    by_check: dict[str, int] = defaultdict(int)
    for v in rep.violations:
        by_check[v.check] += 1
    if rep.violations:
        for check in ("선행", "DB", "조상성", "병렬", "좌표", "닫기", "서명"):
            if by_check.get(check):
                rep.p(f"  위반 {by_check[check]:>4}  {check}")
        rep.p("  ─────────────")
        rep.p(f"  위반 {len(rep.violations):>4}  합계")
    else:
        rep.p("  위반 0 — 다만 위 「못 보는 것」 절을 다시 읽어라.")
    if rep.notes:
        rep.p(f"  경고 {len(rep.notes):>4}")
    rep.p()

    print(rep.render())
    return 1 if rep.violations else 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except ParseError as exc:  # 조용히 0건을 내지 않는다
        print(f"[PARSE ERROR] {exc}", file=sys.stderr)
        print(
            "  문서 형식이 파서의 전제를 벗어났다. 「위반 0」 이 아니라 "
            "「검사기가 깨졌다」 다 — 고치기 전까지 이 문서의 초록은 서명이 아니다.",
            file=sys.stderr,
        )
        sys.exit(2)
