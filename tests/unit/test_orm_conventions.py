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

import pytest
from sqlalchemy import Table

from app.core.adapters.outbound.persistence.orm.device import AirconRow
from app.core.domain.models.device.aircon import Aircon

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
    일치·주석·docstring 안의 `text()` 언급(예: dev_seed.py, postgres_aircon_repository.py의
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

    C-1e가 저장소 4갈래(postgres_admin_auth_repository·postgres_control_zone_queries·
    postgres_device_command_repository·postgres_feedback_repository·
    postgres_insights_queries·postgres_schema_readiness·postgres_store_repository·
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


# ----------------------------------------------------------------------------
# 저장소는 Engine 을 받지 못한다 (C-2 래칫)
# ----------------------------------------------------------------------------

# C-2 가 저장소의 자원 형태를 session_factory 로 수렴시켰다. 여기 남은 둘은
# 개별 실측·구조적 근거로 잔류가 맞다고 판정된 저장소다 — 새 저장소가 이유 없이
# 여기 들어오면 그 자체가 회귀다.
_ENGINE_ALLOWED_REPOSITORIES: frozenset[str] = frozenset(
    {
        # 기동 시 도는 fail-fast 스키마 프로브다 — 저장소 포트를 구현하지 않고(도메인
        # Row 매핑 대상이 아니다), 필요한 테이블 존재만 확인하는 메타 질의(여러 스키마에
        # 걸쳐 to_regclass 로 묻는다, postgres_schema_readiness.py:55-62 참조)라 ORM
        # 엔티티로 표현할 대상 자체가 없다 — session_factory 로 바꿔도 매핑할 Row가
        # 없어 Core select()/insert() 대신 지금과 똑같은 to_regclass 원시 표현식을 그대로
        # 써야 한다(전환 실익 없음). sessionmaker(engine) 자체는 I/O 없는 순수 생성자라
        # (실측: 라우팅 불가 호스트로 생성해도 0.085ms, 커넥션 시도 없음) 기동 순서 문제는
        # 애초에 아니다.
        "postgres_schema_readiness",
        # 단건 INSERT 를 MQTT 메시지(센서 리포트)마다 반복하는 저장소다. ABBA 교차
        # 측정(engine/session 순서를 번갈아 arm당 12표본)한 결과 engine.begin
        # 1.913ms/op vs session+commit 2.110ms/op — 세션 경유가 +10.3%(+197µs/op)
        # 느리다(A/B를 교차하지 않은 원 벤치는 10~33% 범위를 구별하지 못했다 —
        # 자세한 재현·자기모순 근거는 container.py의 telemetry_repo 조립부 주석 참조).
        # 실측 트래픽(리포트 주기 30초 → 노드당 0.0333건/s) 환산 시 노드당 6.6µs/s
        # (≈0.0007% CPU)로 부하 자체는 무시할 수준이지만, 배치·요청 스코프 없이
        # 메시지마다 단건 INSERT 하는 유일한 경로라 세션 도입 실익이 없어 엔진을
        # 유지한다.
        "postgres_telemetry_repository",
    }
)


def _import_aliases_for(tree: ast.Module, target_name: str) -> set[str]:
    """이 모듈이 `from ... import target_name [as alias]` 로 들여온 로컬 이름(별칭 포함)을 모은다.

    `from sqlalchemy.engine import Engine as PgEngine` 뒤 `PgEngine` 으로만 타입을
    적어도(우회 ①) 이 매핑으로 원래 이름을 복원해 잡는다.
    """
    aliases: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name == target_name:
                    aliases.add(alias.asname or alias.name)
    return aliases


def _annotation_mentions_engine(node: ast.expr | None, engine_aliases: set[str]) -> bool:
    """타입 힌트 노드가 `Engine`(별칭 포함)을 가리키는지 판정한다.

    잡는 형태:
    - `Engine`(직접 이름) · 별칭 import(우회 ①, 위 `_import_aliases_for` 참조)
    - `sqlalchemy.engine.Engine`·`engine.Engine`(속성 접근 — 속성 이름 자체가
      리터럴 `Engine`이면 모듈을 어떻게 import했든 상관없이 잡힌다)
    - `Optional[Engine]`·`Engine | None`(구독·이항연산 내부까지 재귀)
    - 문자열 annotation(우회 ②, `engine: "Engine"`) — 문자열을 다시 `ast.parse`로
      파싱해 같은 판정을 재귀 적용한다.

    우회 ③ 확인 결과 — `from __future__ import annotations`: **잡는다, 별도 처리
    불필요.** 이 future import는 컴파일 후반부(바이트코드 생성) 단계에서만
    `__annotations__`을 문자열로 바꾸고, `ast.parse()`가 만드는 AST 노드 자체는
    이 파일 유무와 무관하게 항상 `ast.Name`/`ast.Attribute` 그대로다(실측:
    `from __future__ import annotations` 유무 두 버전을 각각 파싱해 동일한
    `Name(id='Engine')` 노드가 나오는 것을 확인). "우회일 것"이라는 추측을
    실제 파싱 결과로 반증했다.
    """
    if node is None:
        return False
    if isinstance(node, ast.Name):
        return node.id == "Engine" or node.id in engine_aliases
    if isinstance(node, ast.Attribute):
        return node.attr == "Engine"
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        try:
            parsed = ast.parse(node.value, mode="eval").body
        except SyntaxError:
            return "Engine" in node.value
        return _annotation_mentions_engine(parsed, engine_aliases)
    if isinstance(node, ast.Subscript):
        return _annotation_mentions_engine(node.slice, engine_aliases)
    if isinstance(node, ast.BinOp):
        return _annotation_mentions_engine(node.left, engine_aliases) or _annotation_mentions_engine(
            node.right, engine_aliases
        )
    if isinstance(node, ast.Tuple):
        return any(_annotation_mentions_engine(elt, engine_aliases) for elt in node.elts)
    return False


_INIT_DEF_TYPES = (ast.FunctionDef, ast.AsyncFunctionDef)


def _init_args(node: ast.FunctionDef | ast.AsyncFunctionDef) -> list[ast.arg]:
    """`__init__`의 모든 파라미터 — 위치·키워드뿐 아니라 `*args`/`**kwargs`(우회 ②·③)까지."""
    args = [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]
    if node.args.vararg is not None:
        args.append(node.args.vararg)
    if node.args.kwarg is not None:
        args.append(node.args.kwarg)
    return args


def _is_bare_engine_named_param(arg: ast.arg) -> bool:
    """어노테이션을 아예 지우는 우회(①) — 이름이 `engine`인데 타입 힌트가 없으면 잡는다.

    이 레포 관례상 실제로 Engine을 받는 파라미터는 예외 없이 `engine`이라 부른다(허용된
    두 저장소 — `postgres_schema_readiness.py:43`·`postgres_telemetry_repository.py:44` —
    도 마찬가지). 세션을 받는 파라미터는 전부 `session_factory`로 부르지 `engine`을 쓴
    사례가 없다(실측: 레포 전체 grep 0건). 그래서 "어노테이션 없는 `engine`"은 사실상
    이 레포에서 오탐 없이 우회만 잡아내는 신호다 — 기본값(우회 ⑨, `engine=_DEFAULT`)이
    붙어도 파라미터 이름·어노테이션 부재만 보므로 그대로 잡힌다.

    완전한 방어는 아니다: 파라미터 이름을 `eng`·`db_engine`처럼 바꾸면 이 이름 휴리스틱도
    못 잡는다 — 아래 `test_postgres_repositories_do_not_accept_engine` docstring의
    "못 잡는 것" 항목 참조.
    """
    return arg.annotation is None and arg.arg == "engine"


def _engine_param_offenders(paths: list[Path]) -> list[str]:
    offenders: list[str] = []
    for path in paths:
        if path.stem in _ENGINE_ALLOWED_REPOSITORIES:
            continue
        tree = ast.parse(path.read_text(), filename=str(path))
        engine_aliases = _import_aliases_for(tree, "Engine")
        for node in ast.walk(tree):
            if isinstance(node, _INIT_DEF_TYPES) and node.name == "__init__":
                for arg in _init_args(node):
                    if _annotation_mentions_engine(arg.annotation, engine_aliases):
                        offenders.append(f"{path}:{node.lineno}: __init__ param '{arg.arg}' typed as Engine")
                    elif _is_bare_engine_named_param(arg):
                        offenders.append(
                            f"{path}:{node.lineno}: __init__ param '{arg.arg}' has no annotation "
                            "(named 'engine' — annotation-strip bypass heuristic)"
                        )
    return offenders


def test_postgres_repositories_do_not_accept_engine() -> None:
    """`persistence/`(orm/ 제외) 어디서든 `__init__`이 `Engine`을 받으면 실패한다(C-2 래칫).

    C-2가 저장소가 받는 자원 형태를 `session_factory`(`sessionmaker[Session]`)로
    수렴시켰다 — 커밋 기본값이 반대인 두 형태(`engine.begin()`은 자동 커밋,
    `session_factory()`는 반대로 자동 롤백)를 저장소마다 섞어 받던 것을 하나로
    좁힌다. 새 저장소나 되돌린 저장소가 다시 `Engine`을 받으면 즉시 잡는다.
    `_ENGINE_ALLOWED_REPOSITORIES`에 실측·구조적 근거로 잔류가 확정된 둘만 예외로
    남긴다(각 이유는 그 목록의 주석 참조).

    타입 힌트만으로는 "이 타입을 받지 마라"를 표현할 방법이 없고(정적 타입 시스템은
    허용 목록만 표현한다), `lint-imports`의 `forbidden_modules`는 import 자체를
    막을 뿐이라 `Engine`을 타입 힌트로만 쓰는 이 상황을 못 잡는다 — 그래서 AST로
    직접 판정한다.

    스캔 대상은 `postgres_*.py`가 아니라 `_persistence_files_excluding_orm()`(orm/ 제외
    persistence/ 전체, 하위 디렉터리 포함 `rglob`)이다 — 파일명이 `postgres_*`가 아니거나
    하위 디렉터리에 있으면 안 보이던 두 구멍(우회 ④·⑤)을 막는다. `_engine_param_offenders`는
    `__init__`이 `FunctionDef`뿐 아니라 `AsyncFunctionDef`(우회 ⑥, `async def __init__`)여도
    잡고, `*args`/`**kwargs` 어노테이션(우회 ②·③)과 어노테이션을 지운 `engine` 이름 파라미터
    (우회 ①, `_is_bare_engine_named_param` 참조)도 잡는다.

    이 래칫이 못 잡는 것(정직하게 남긴다 — 막으면 오탐이 큰 우회):
    - 대체 생성자(우회 ⑦) — `@classmethod def from_engine(cls, engine: Engine): ...`처럼
      `__init__`이 아닌 별도 클래스메서드로 Engine을 받아 인스턴스를 만드는 경우. 어떤
      클래스메서드든 원칙적으로 허용되는 패턴이라, "Engine 타입 파라미터가 있는
      classmethod는 전부 금지"는 오탐이 너무 크다.
    - 생성 후 세터(우회 ⑧) — `repo = PostgresXRepository(session_factory); repo.bind_engine(e)`
      처럼 `__init__` 밖에서 속성을 주입하는 경우. `self.<attr> = <Engine 표현식>` 대입을
      전부 훑는 건 클래스 전체 데이터플로 분석이 필요해 이 파일의 AST 훑기 범위를 넘는다.
    - 파라미터 이름을 `engine`이 아닌 다른 이름(`eng`·`db_engine` 등)으로 바꾸면서
      어노테이션도 지우는 이중 우회 — 이름 휴리스틱(`_is_bare_engine_named_param`)의
      태생적 한계.
    """
    offenders = _engine_param_offenders(_persistence_files_excluding_orm())
    assert offenders == [], (
        "persistence/ 의 __init__ 이 Engine 을 받는다 — 자원은 session_factory 로 수렴해야 "
        "한다(C-2). 정말 잔류가 맞으면 _ENGINE_ALLOWED_REPOSITORIES 에 이유를 남기고 등록하라:\n"
        + "\n".join(offenders)
    )


def test_engine_allowed_repositories_still_accept_engine() -> None:
    """허용목록에 올린 저장소가 실제로 아직 Engine 을 받는지 확인한다.

    이미 session_factory 로 전환됐는데 허용목록에 남아 있으면, 다음 사람이 "왜
    이게 허용됐지"를 오해한다(`test_error_code_catalog.py`의 죽은-허용목록-방지
    테스트와 같은 패턴).
    """
    if not _ENGINE_ALLOWED_REPOSITORIES:
        return
    all_files = {p.stem: p for p in PERSISTENCE_ROOT.glob("postgres_*.py")}
    stale: list[str] = []
    for name in sorted(_ENGINE_ALLOWED_REPOSITORIES):
        path = all_files.get(name)
        if path is None:
            stale.append(f"{name} (파일이 없다)")
            continue
        tree = ast.parse(path.read_text(), filename=str(path))
        engine_aliases = _import_aliases_for(tree, "Engine")
        found = any(
            _annotation_mentions_engine(arg.annotation, engine_aliases)
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef) and node.name == "__init__"
            for arg in _init_args(node)
        )
        if not found:
            stale.append(name)
    assert stale == [], f"허용목록에 있지만 실제로는 Engine 을 안 받는(이미 전환된) 저장소: {stale}"


# ----------------------------------------------------------------------------
# 정본 CRUD 슬롯의 컬럼 1:1 드리프트 래칫
# ----------------------------------------------------------------------------

# 정본 CRUD 어댑터 등록부: (persistence/ 파일 stem, 저장 테이블, 복원 대상 엔티티).
#
# 오늘은 Aircon 하나다 — U 슬롯을 연 엔티티가 그것뿐이라서다. 나머지 9개는 각자 U 를
# 열 때 여기 한 줄씩 들어온다(설계문서 §H 가 Hub/Node 를 아직 막아두고 있다). 새 줄을
# 더하는 것 말고 이 아래 테스트를 고칠 일은 없어야 한다 — 그러라고 등록부로 뺐다.
_CANON_CRUD_ADAPTERS: list[tuple[str, Table, type]] = [
    ("postgres_aircon_repository", AirconRow.__table__, Aircon),
]

_CANON_CRUD_IDS = [module for module, _table, _entity in _CANON_CRUD_ADAPTERS]


def _sole_values_call_keys(module_stem: str, method: str) -> set[str]:
    """`persistence/<module_stem>.py` 의 `method` 안에 있는 **유일한** `.values(...)` 키 집합.

    손으로 나열한 목록(어댑터의 `.values(...)`, 짝 테스트의 assert 줄)은 "지금 있는 것"만
    말하고 "빠진 것"은 말하지 못한다 — 그래서 컬럼이 하나 더 생겨도 아무도 안 빨개진다.
    이 헬퍼는 그 목록을 사람이 아니라 AST 에서 읽어와 테이블 컬럼 집합과 맞대게 한다.

    래칫을 무력화하는 두 형태는 여기서 **먼저** 실패시킨다(조용히 통과시키면 안 된다):
    - `.values({...})`(positional dict) · `.values(**payload)` — 키가 AST 에 안 남아
      집합을 못 만든다. 못 읽는 것을 "0개"로 접으면 그 순간 래칫이 죽는다.
    - `.values(...)` 가 0개거나 2개 이상 — 어느 것을 계약으로 볼지 이 파일이 정할 수
      없다. 슬롯이 두 문장으로 갈렸다는 뜻이므로 그 자체가 검토 대상이다.
    """
    path = PERSISTENCE_ROOT / f"{module_stem}.py"
    tree = ast.parse(path.read_text(), filename=str(path))
    defs = [node for node in ast.walk(tree) if isinstance(node, _INIT_DEF_TYPES) and node.name == method]
    assert len(defs) == 1, f"{module_stem}.{method} 정의가 {len(defs)}개다 — 래칫이 어느 것을 볼지 모른다"

    calls = [
        node
        for node in ast.walk(defs[0])
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "values"
    ]
    assert len(calls) == 1, (
        f"{module_stem}.{method} 안의 `.values(...)` 호출이 {len(calls)}개다(기대 1개) — "
        "슬롯이 한 문장이라는 전제가 깨졌다"
    )
    call = calls[0]
    assert not call.args, (
        f"{module_stem}.{method} 의 `.values(...)` 가 위치인자(dict)를 받는다 — "
        "키가 AST 에 안 남아 이 래칫이 무력해진다. 키워드로 나열하라"
    )
    assert all(kw.arg is not None for kw in call.keywords), (
        f"{module_stem}.{method} 의 `.values(**...)` 언패킹 — 같은 이유로 키를 읽을 수 없다"
    )
    return {kw.arg for kw in call.keywords if kw.arg is not None}


@pytest.mark.parametrize(("module_stem", "table", "entity"), _CANON_CRUD_ADAPTERS, ids=_CANON_CRUD_IDS)
def test_stored_columns_and_entity_fields_are_one_to_one(module_stem, table, entity) -> None:
    """저장 테이블 컬럼 집합 == 엔티티 필드 집합.

    U 슬롯이 "잠근 행 → 엔티티 복원 → mutate → 통짜 UPDATE" 라서, 이 1:1 이 U 의 안전
    조건이다. 엔티티에 없는 컬럼이 생기면 그 컬럼은 복원에도 저장에도 못 들어간다 —
    (`.values()` 에서 빠진 컬럼은 지워지진 않지만) 그 컬럼을 아는 코드가 도메인 쪽에 0이
    되어, 갱신이 필요해지는 순간 어디서 해야 할지가 사라진다.

    이 등식은 U 를 열기 전에 사람이 세어보고 산문으로 적어둔 것이었다(어댑터 (4) 주석).
    산문은 마이그레이션이 컬럼을 더할 때 같이 안 바뀐다 — 그래서 여기로 옮긴다.
    """
    columns = set(table.columns.keys())
    fields = set(entity.model_fields)
    assert columns == fields, (
        f"{module_stem}: 저장 컬럼과 엔티티 필드가 어긋난다 — U 슬롯의 통짜 UPDATE 전제가 깨졌다\n"
        f"컬럼에만 있음(엔티티에 없음): {sorted(columns - fields)}\n"
        f"엔티티에만 있음(컬럼 없음): {sorted(fields - columns)}"
    )


@pytest.mark.parametrize(("module_stem", "table", "entity"), _CANON_CRUD_ADAPTERS, ids=_CANON_CRUD_IDS)
def test_whole_row_update_names_every_column_but_the_identifier(module_stem, table, entity) -> None:
    """U 슬롯 `.values(...)` 키 집합 == 저장 컬럼 집합 − {id}.

    **왜 이 래칫이 있나.** 실패 모드가 직관과 반대라서다. `.values()` 에서 빠진 컬럼은
    UPDATE 가 아예 건드리지 않으므로 **지워지지 않는다** — 그래서 사람이 목록을 훑어도
    "빠져도 별일 없네"로 읽힌다. 진짜 사고는 반대 방향이다:

        마이그레이션이 컬럼을 더한다
        → 엔티티에 (기본값 있는) 필드가 생긴다
        → U 의 (2) 복원이 그 컬럼을 읽어 엔티티에 담는다
        → mutate 가 그 값을 바꾼다
        → 그런데 `.values()` 에 그 키가 없다
        → **저장이 조용히 유실된다.** 예외 0, 로그 0. 응답은 RETURNING 행으로
          재구성되니 안 바뀐 옛 값이 200 으로 나간다.

    손으로 나열한 짝 테스트는 이걸 못 잡는다 — 11개를 손으로 적어두면 12번째 컬럼이
    생겨도 그 11개는 여전히 다 통과한다. 집합끼리 맞대야만 "새로 생긴 것"이 보인다.

    `id` 만 빼는 이유: 식별자는 WHERE 술어라 SET 대상이 아니다. `id` 를 `.values()` 에
    넣는 순간 그건 갱신이 아니라 재식별이다.
    """
    expected = set(table.columns.keys()) - {"id"}
    actual = _sole_values_call_keys(module_stem, "update")
    assert actual == expected, (
        f"{module_stem}.update 의 `.values(...)` 가 저장 컬럼과 어긋난다\n"
        f"저장은 하는데 `.values()` 에 없음(갱신이 조용히 유실된다): {sorted(expected - actual)}\n"
        f"`.values()` 에만 있음(그런 컬럼이 없다): {sorted(actual - expected)}"
    )


@pytest.mark.parametrize(("module_stem", "table", "entity"), _CANON_CRUD_ADAPTERS, ids=_CANON_CRUD_IDS)
def test_insert_names_every_column(module_stem, table, entity) -> None:
    """C 슬롯 `.values(...)` 키 집합 == 저장 컬럼 집합(`id` 포함).

    같은 드리프트의 C 쪽 얼굴이다. 여기서 빠진 컬럼은 DB 기본값(또는 NULL)으로 태어나
    엔티티가 들고 온 값이 버려진다 — U 와 달리 `id`·시각까지 엔티티가 들고 오므로
    (어댑터 `create` 주석 참조) 빼는 자리가 하나도 없다.
    """
    expected = set(table.columns.keys())
    actual = _sole_values_call_keys(module_stem, "create")
    assert actual == expected, (
        f"{module_stem}.create 의 `.values(...)` 가 저장 컬럼과 어긋난다\n"
        f"컬럼인데 `.values()` 에 없음(엔티티 값이 버려진다): {sorted(expected - actual)}\n"
        f"`.values()` 에만 있음(그런 컬럼이 없다): {sorted(actual - expected)}"
    )
