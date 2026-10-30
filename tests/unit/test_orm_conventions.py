"""ORM 규약 가드 (O0-4, C-1e).

07-ORM-전환-설계.md §4-1(select()-only)·§4-3/§4-4(엔진은 container 단독
소유)의 "검수 룰 씨앗"을 자동화한다 — 새 코드가 legacy `session.query(...)`나
`adapters/` 내부 `create_engine(...)`을 추가하면 이 테스트가 즉시 깨진다.

C-1e가 저장소 4갈래의 raw SQL을 전부 SQLAlchemy Core/ORM 표현으로 전환한 뒤,
`text()`가 persistence/ 저장소에 되돌아오지 못하게 네 번째 래칫을 추가한다
(`test_no_raw_text_calls_in_persistence_repositories`).

파일 아래쪽은 정본 CRUD 슬롯이 스키마와 어긋나지 않게 잡는 래칫들이다 — 컬럼 드리프트
(`_CANON_CRUD_ADAPTERS` 등록부 + C/U 슬롯의 `.values(...)` 대조)와, `find_by` 슬롯이
실제 UNIQUE 제약에 뒷받침되는지(`test_find_by_slot_keys_match_a_full_unique_constraint`).
후자는 2026-07-31 Hub 전환에서 **처음 발동했다** — `find_by(mac_address=)` 가 첫 점유자다.
재고 수(`_EXPECTED_FIND_BY_*`)는 `test_find_by_slot_inventory_is_registered` 가 단언한다.
"""

from __future__ import annotations

import ast
import importlib
import json
import tomllib
import typing
from pathlib import Path

import pytest
from sqlalchemy import Index, MetaData, Table, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB

from app.core.adapters.outbound.persistence.orm.base import Base
from app.core.adapters.outbound.persistence.orm.auth import RefreshTokenRow
from app.core.adapters.outbound.persistence.orm.control import ControlPolicyRow, DeviceCommandRow
from app.core.adapters.outbound.persistence.orm.device import AirconRow, DeviceRow, HubRow, NodeRow
from app.core.adapters.outbound.persistence.orm.feedback import ComfortFeedbackRow
from app.core.adapters.outbound.persistence.orm.telemetry import CommandLogRow, SensorReadingRow
from app.core.adapters.outbound.persistence.orm.store import _STORE_SCHEDULE_SERVER_DEFAULT, StoreRow
from app.core.adapters.outbound.persistence.orm.invitation import StoreInvitationRow
from app.core.adapters.outbound.persistence.orm.member import MemberRow, MembershipRow
from app.core.adapters.outbound.persistence.orm.work_order import WorkOrderRow
from app.core.adapters.outbound.persistence.orm.zone import ZoneRow
from app.core.domain.models.auth.refresh_token import RefreshToken
from app.core.domain.models.device.aircon import Aircon
from app.core.domain.models.device.device import Device
from app.core.domain.models.device.device_command import DeviceCommand
from app.core.domain.models.device.hub import Hub
from app.core.domain.models.device.node import Node
from app.core.domain.models.feedback.comfort_feedback import ComfortFeedback
from app.core.domain.models.member.member import Member
from app.core.domain.models.member.membership import Membership
from app.core.domain.models.member.store_invitation import StoreInvitation
from app.core.domain.models.ops.work_order import WorkOrder
from app.core.domain.models.telemetry.sensor_reading import SensorReading
from app.core.domain.models.store.store import Store
from app.core.domain.models.store.values.schedule import StoreSchedule
from app.core.domain.models.zone.zone import Zone

REPO_ROOT = Path(__file__).resolve().parents[2]
APP_ROOT = REPO_ROOT / "app"
PYPROJECT_PATH = REPO_ROOT / "pyproject.toml"
PERSISTENCE_ROOT = APP_ROOT / "core" / "adapters" / "outbound" / "persistence"
ORM_ROOT = PERSISTENCE_ROOT / "orm"


def _persistence_module_path(module_stem: str) -> Path:
    """`postgres_*` 모듈의 실제 파일을 찾는다 — 폴더가 갈렸어도 찾아낸다.

    저장소는 `repositories/`, 조회는 `queries/` 로 갈렸고 `postgres_schema_readiness` 만
    최상위에 남았다. 경로를 손으로 이어 붙이면 폴더가 바뀔 때마다 여기가 조용히
    "파일이 없다"로 빠진다 — 그래서 찾아서 쓴다.
    """
    hits = list(PERSISTENCE_ROOT.rglob(f"{module_stem}.py"))
    assert len(hits) == 1, f"{module_stem}: 파일이 {len(hits)}개다 — {hits}"
    return hits[0]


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
    안에서 `postgres_` 접두사는 저장소 어댑터 파일에만 쓰인다(dev_seed·support/*·orm/*
    같은 공유 헬퍼는 접두사가 없다).

    파일이 `repositories/`·`queries/` 하위로 갈렸어도 **계약 노드는 파일 단위 그대로**다 —
    패키지 하나로 묶으면 그 안의 교차가 검출 불가가 되기 때문이다(계약 주석 참조).
    """
    # `rglob` 이다 — 저장소는 `repositories/`, 조회는 `queries/` 로 갈렸고
    # `postgres_schema_readiness` 만 최상위에 남았다. 비재귀 `glob` 이면 0건이 되어
    # 이 래칫이 조용히 통과한다.
    repo_files = sorted(p.stem for p in PERSISTENCE_ROOT.rglob("postgres_*.py"))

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
    `_context(`·`hashtext(`·`ensure_dev_membership_context(`·`SessionContextView(`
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

    C-1e가 저장소 여덟(postgres_admin_auth_repository·postgres_control_aircon_queries·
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
        # 자세한 재현·자기모순 근거는 container.py의 telemetry_repository 조립부 주석 참조).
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
    all_files = {p.stem: p for p in PERSISTENCE_ROOT.rglob("postgres_*.py")}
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

# 정본 CRUD 어댑터 등록부:
#   (persistence/ 파일 stem, 저장 테이블, 복원 대상 엔티티, **연 `.values()` 슬롯**,
#    **저장 컬럼이 아닌 파생 필드**, **C 가 일부러 안 넣어 DB 가 정하는 컬럼**).
#
# 엔티티가 저장 행에서 복원되는 어댑터는 전부 여기 한 줄씩 들어온다. 나머지 6개는 각자
# 그 자리가 생길 때 추가된다. 새 줄을 더하는 것 말고 이 아래 테스트를 고칠 일은
# 없어야 한다 — 그러라고 등록부로 뺐다.
# (설계문서 §H 가 Node 의 U 를 막고 있었는데, P1-c 로 복원(`to_node`)과 표시
#  (`to_displayed_node`)가 갈리면서 그 전제가 사라졌다 — 2026-07-31 Node 전환.)
#
# 네 번째 칸은 **그 어댑터가 연 C/U 슬롯**이다. 등록의 값은 두 갈래고 조건이 다르다:
#   · 컬럼↔필드 1:1 (test_stored_columns_and_entity_fields_are_one_to_one)
#     → 행에서 엔티티를 세우는 모든 어댑터에 걸린다. 슬롯과 무관하다.
#   · `.values()` 대조 (create/update 두 테스트)
#     → 그 슬롯이 실제로 있어야 잴 수 있다.
# WorkOrder 는 **U 를 연다(2026-08-02)** — 구 원자 `close` 가 정본 U 로 접혔고, 전이
# 3컬럼만 찍던 부분 UPDATE 가 통짜가 됐다(그래서 이제 통짜 래칫의 대상이다). C 는 계속
# 안 연다: 생성 경로가 원자 `schedule` 이고 그것은 `work_orders` 와 `work_order_devices`
# 두 테이블을 한 트랜잭션에 쓴다(정본 C 로 접히지 않는다 — 포트 docstring 의 세는 명령).
# 그 `.values()` 는 아래 `_ATOMIC_CREATE_SLOTS` 가 잰다.
# 컬럼↔필드 1:1 은 슬롯과 무관하게 필요하다 — `find`·`update` 가 행을 `WorkOrder(**row)`
# 로 복원하고, pydantic 기본이 `extra='ignore'` 라 컬럼이 하나 늘면 **예외 없이** 조용히
# 버려진다. Hub 는 C 를 안 연다 — 생성 경로가 원자 `announce`(upsert) 하나뿐이다.
# 빈 집합은 "빠뜨렸다"가 아니라 "안 열었다"는 선언이며,
# test_canon_crud_slot_declarations_match_the_adapter 가 그 선언을 실물과 맞댄다.
# NOTE **빈 집합은 곧 `.values()` 대조의 검사 범위 밖**이라는 뜻이기도 하다. WorkOrder 의
# 원자 `schedule` 이 2026-08-01 에 엔티티를 받게 되면서 그 `.values()` 도 계약을
# 지게 됐는데, 이 등록부로는 못 잰다(정본 C 는 컬럼 전부를 요구하고 저 자리는 시각 넷을
# 일부러 뺀다). 그래서 파일 맨 끝에 `_ATOMIC_CREATE_SLOTS` 등록부를 따로 두고 잰다 —
# 여기서 `frozenset()` 인 것을 "아무도 안 본다"로 읽지 마라.
#
# 다섯 번째 칸은 **저장 컬럼이 아닌 파생 필드**다. 오늘 유일한 점유자는 `Hub.node_count`
# — `hubs` 에 그런 컬럼은 없고, 조회가 상관 서브쿼리(`select count(*) from nodes …`)로
# 채워 응답에 싣는 계산값이다. 이걸 선언 없이 두면 1:1 이 영영 안 맞아 Hub 를 등록부에서
# 빼게 되고(= 래칫 밖으로 도망), 반대로 아무 이름이나 여기 적으면 진짜 드리프트를 숨길 수
# 있다. 그래서 아래 1:1 테스트가 이 칸 자체도 검사한다 — 엔티티에 없는 이름이거나
# **실제로 컬럼이 있는 이름**이면 그 자리에서 빨개진다. 파생 필드는 `.values()` 에 절대
# 오면 안 된다 — 아래 C 대조가 "컬럼 − db_owned" 와 정확히 맞대므로 자동으로 막힌다.
#
# 여섯 번째 칸은 **C 슬롯이 일부러 안 넣어 DB 가 정하는 컬럼**이다(2026-08-01 신설).
# 전에는 C 대조가 "`.values()` 키 == 컬럼 **전부**" 라 뺄 자리가 없었고, 그래서 시각
# 하나를 일부러 빼는 생성 슬롯(`ComfortFeedback`)은 이름이 `create` 가 아닌 동안만
# 별도 등록부(`_ENTITY_INSERT_SLOTS`)에 얹혀 있었다. 배치표 §8 이 그 슬롯을 `create` 로
# 개명하면서 두 규칙이 정면으로 부딪혔다 — 개명하면 C 대조에 걸리고, C 대조는 컬럼
# 전부를 요구하는데 `created_at` 은 DB 시계(clock 규약 §6)라 넣으면 안 된다.
# 그래서 "무엇을 왜 뺐는지"를 이름으로 선언하게 하고 **그 선언 자체도 스키마에 맞댄다**
# (`_ATOMIC_CREATE_SLOTS` 의 db_owned 칸과 같은 두 방향 검사).
# NOTE `frozenset()` 이 기본이다 — 빼는 자리가 없으면 C 는 여전히 컬럼 전부를 요구한다.
_CANON_CRUD_ADAPTERS: list[tuple[str, Table, type, frozenset[str], frozenset[str], frozenset[str]]] = [
    (
        "postgres_aircon_repository",
        AirconRow.__table__,
        Aircon,
        frozenset({"create", "update"}),
        frozenset(),
        frozenset(),
    ),
    # 2026-08-02: RefreshToken 이 C 를 열었다. 전에는 생성 경로가 원자 `issue`/`rotate`
    # 뿐이라 그 INSERT 를 아래 `_ATOMIC_CREATE_SLOTS` 가 헬퍼 이름(`_insert_refresh_token`)
    # 으로 쟀는데, 두 원자가 정본 슬롯으로 접히면서 그 INSERT 가 `create` 가 됐고 검사도
    # 여기로 옮겨왔다(같은 대조를 두 곳에서 하지 않는다 — feedback 이 같은 길을 갔다).
    # 여섯째 칸이 빈 이유: `refresh_tokens` 의 컬럼을 C 가 **전부** 적는다. `created_at` 에
    # `server_default now()` 가 있지만 엔티티의 발급 시각(앱 시계)을 명시하므로 DB 가 정하는
    # 자리가 아니다(clock 규약 §4, `_TIMESTAMP_WRITERS["refresh_tokens"]`).
    (
        "postgres_refresh_token_repository",
        RefreshTokenRow.__table__,
        RefreshToken,
        frozenset({"create", "update"}),
        frozenset(),
        frozenset(),
    ),
    (
        "postgres_hub_repository",
        HubRow.__table__,
        Hub,
        frozenset({"update"}),
        frozenset({"node_count"}),
        frozenset(),
    ),
    ("postgres_node_repository", NodeRow.__table__, Node, frozenset({"update"}), frozenset(), frozenset()),
    # 2026-08-13: 기기 대장(`devices`)이 정본 6슬롯을 전부 열고 들어왔다. `find_by` 를
    # 구현하는 순간 이 등록부가 **필수**가 된다 — 그 슬롯의 키를 어느 테이블의 UNIQUE 와
    # 맞댈지 여기서만 알 수 있다(`_find_by_def_violations`).
    # 다섯째 칸이 빈 이유: `Device` 에 파생 필드가 없다(컬럼 9 == 필드 9).
    # 여섯째 칸이 빈 이유: C 가 컬럼을 **전부** 적는다. 시각 둘에 `server_default now()` 가
    # 있지만 이 슬롯은 엔티티 값(앱 시계)을 명시하므로 DB 가 정하는 자리가 아니다
    # (clock 규약 §4 판정 셋의 통과 근거는 어댑터 `create` 의 `.values()` 주석).
    # NOTE 이 테이블만 **PK 가 `id` 가 아니다**(자연키 `mac_address`). 그래서 아래
    # `test_whole_row_update_names_every_column_but_the_identifier` 가 식별자를 `"id"`
    # 리터럴이 아니라 PK 컬럼으로 읽는다 — 그 자리 주석에 근거가 있다.
    (
        "postgres_device_repository",
        DeviceRow.__table__,
        Device,
        frozenset({"create", "update"}),
        frozenset(),
        frozenset(),
    ),
    # 2026-08-02: 구 원자 `provision` 이 `create` 로 개명되면서 C 대조의 사정거리 **안**으로
    # 들어왔다(전에는 이름이 달라 `_ATOMIC_CREATE_SLOTS` 가 대신 쟀다 — 그 줄은 여기로
    # 흡수됐다. 같은 대조를 두 곳에서 하지 않는다). 슬롯이 두 테이블을 쓰는 것은 그대로고,
    # 두 번째 INSERT(기본 control_policies)는 여전히 `_insert_default_control_policy` 로
    # 떼어져 `_ATOMIC_CREATE_SLOTS` 가 잰다 — `.values()` 대조가 "한 메서드 안의 유일한
    # `.values()`" 를 전제하기 때문이다.
    # NOTE 운영 밖의 `stores` INSERT 는 이 래칫이 **안 본다**(범주와 세는 명령은
    # `domain/models/store/store.py` 의 `register` docstring):
    #   dev 전용 `dev_seed.ensure_dev_membership_context` 의 `pg_insert(StoreRow)` ·
    #   비-Python `scripts/seed-live.sh`. 둘 다 엔티티를 안 거치므로 컬럼↔필드 1:1 대조
    #   대상도 아니다. `stores` 에 `server_default` 없는 NOT NULL 컬럼을 더하면
    #   `create` 만 고쳐서는 그 두 경로가 실 DB 에서 터진다 — 그 자리를 건드리는
    #   `test_ensure_dev_membership_context_upserts_seed_rows_then_selects_context` 는
    #   `FakeSession` 이라 DB 에 안 닿아 초록이다. 같은 유보를 아래 Member·Membership
    #   행도 적는다(합류 때 Store 행만 안 적고 있었다).
    (
        "postgres_store_repository",
        StoreRow.__table__,
        Store,
        frozenset({"create", "update"}),
        frozenset(),
        # `created_at`/`updated_at` — `server_default now()`(DB 시계). clock 규약 §6
        # 판정 (b): `postgres_store_queries.list_store_summaries` 가
        # `order_by(stores.created_at desc)` 로 정렬한다. `Store.register`
        # 가 두 값을 세우지만 이 슬롯은 **저장을 지시하지 않는다** — 그 비대칭을 재는
        # 것이 이 칸이다.
        frozenset({"created_at", "updated_at"}),
    ),
    # 2026-08-02: 초대 저장소가 정본 C/U 를 열면서 들어왔다(구 원자 `issue`·`revoke`·`redeem`).
    # U 의 통짜 UPDATE 가 컬럼↔필드 1:1 을 전제하므로 그 대조가 여기서 처음 걸린다.
    # `find_by(code_hash=)` 도 이 등록부를 통해 `uq_store_invitations_code_hash` 와 맞대진다.
    (
        "postgres_store_invitation_repository",
        StoreInvitationRow.__table__,
        StoreInvitation,
        frozenset({"create", "update"}),
        frozenset(),
        # `created_at` — DB 시계 유지. 30초 재발급 쿨다운이 `created_at > now() - 30s` 로
        # **DB 시계끼리** 비교한다(clock 규약 §6). `StoreInvitation.issue()` 가 앱 시계 값을
        # 채워 오지만 이 슬롯은 저장을 지시하지 않는다.
        frozenset({"created_at"}),
    ),
    (
        "postgres_work_order_repository",
        WorkOrderRow.__table__,
        WorkOrder,
        frozenset({"update"}),
        frozenset(),
        frozenset(),
    ),
    # 2026-08-01: 구 `mark_failed`·`mark_sent` 를 정본 U 가 받았다. 그 둘은 `WHERE id` 하나로
    # 상태를 덮어써 엔티티가 지는 종착 방어를 안 걸었고, 통짜 UPDATE 가 아니라 컬럼 드리프트도
    # 아무도 안 쟀다. C 는 안 연다 — 생성 경로가 원자 `issue_manual_control` 뿐이고 그
    # `.values()` 는 `_ENTITY_INSERT_SLOTS` 가 잰다. 여섯째 칸이 빈 이유가 그것이다.
    # 다섯째 칸 `decision_id` — **엔티티에만 있고 `device_commands` 에 컬럼이 없다.**
    # 자동 제어가 만든 명령을 판단 이력에 잇는 필드인데 저장되지 않는다(오늘 그 경로가
    # 이 슬롯을 안 탄다). 선언 안 하면 컬럼↔필드 1:1 이 영영 안 맞아 이 저장소가 등록부
    # 밖으로 도망간다.
    (
        "postgres_device_command_repository",
        DeviceCommandRow.__table__,
        DeviceCommand,
        frozenset({"create", "update"}),
        frozenset({"decision_id"}),
        # `created_at` 만 DB 가 정한다(`server_default now()`). `expires_at` 은 어댑터가
        # `now() + TTL` 로 **명시**하므로 여기 없다 — 값을 안 넣는 것과 DB 시계로 넣는
        # 것은 다르고, 이 칸이 재는 것은 앞엣것이다.
        frozenset({"created_at"}),
    ),
    (
        "postgres_feedback_repository",
        ComfortFeedbackRow.__table__,
        ComfortFeedback,
        # 2026-08-01 배치표 §8 개명(`create_comfort_feedback` → `create`)으로 C 대조의
        # 사정거리 **안**으로 들어왔다. 전에는 이름이 달라 `_ENTITY_INSERT_SLOTS` 가
        # 대신 쟀다 — 그 줄은 이제 여기로 흡수됐다(같은 대조를 두 곳에서 하지 않는다).
        frozenset({"create"}),
        frozenset(),
        # `created_at` — DB 시계 유지(clock 규약 §6). 엔티티가 값을 들고 와도 안 쓴다:
        # 30분 중지 창이 `>= now() - make_interval(…)` 로 DB 시계와 직접 비교되고,
        # `device_commands` 와의 union_all 커서에 섞인다.
        frozenset({"created_at"}),
    ),
    (
        "postgres_telemetry_repository",
        SensorReadingRow.__table__,
        SensorReading,
        # 2026-08-01 배치표 §8 — `save_sensor_reading`(스칼라 5개, `-> None`)이 C 슬롯
        # `create(reading) -> SensorReading` 이 됐다.
        frozenset({"create"}),
        frozenset(),
        # 빼는 컬럼이 **없다.** `sensor_readings.created_at` 은 위 feedback 과 반대로
        # 앱 시계다 — 이 컬럼을 읽는 코드가 없고(질의는 전부 `measured_at` 로 정렬),
        # `func.now()` 와 비교하는 SQL 도 없다(clock 규약 §4 (a)(b)(c) 전부 통과).
        # 판정 근거는 포트 `create` docstring 에 있다.
        frozenset(),
    ),
    # Member 는 C 를 안 연다 — 회원이 생기는 **운영** 경로가 원자 `claim`(oauth 자연키
    # get-or-create) 뿐이고, 그 `.values()` 는 아래 `_ATOMIC_CREATE_SLOTS` 가 잰다.
    # NOTE 운영 밖의 `members` INSERT 는 이 래칫이 **안 본다**(범주와 세는 명령은
    # `ports/repositories/member_repository.py` 모듈 docstring 의 C 항목):
    #   dev 전용 `dev_seed.ensure_dev_membership_context` · 비-Python `scripts/seed-live.sh`.
    #   둘 다 엔티티를 안 거치므로 컬럼↔필드 1:1 대조 대상이 아니다.
    # 여섯째 칸은 C 를 안 여니 비어 있다.
    (
        "postgres_member_repository",
        MemberRow.__table__,
        Member,
        frozenset({"update"}),
        frozenset(),
        frozenset(),
    ),
    # 2026-08-02: Membership 이 C 를 열었다. 구 원자 둘(`grant`·`transfer_owner`)이
    # `Membership.grant` 팩토리를 어댑터에서 부르고 있었고, 그 조립이 `UnitOfWork` 를 타고
    # 위로 올라가면서 저장만 남았다(2026-08-06 이후의 자리는
    # `domain/services/membership/membership_grant_service.py`).
    # NOTE **`memberships` INSERT 를 이 등록부가 다 보지는 않는다.** dev 전용 `dev_seed` 의
    # `pg_insert(memberships_t)` 는 아무도 안 본다(Member·Store 행과 같은 유보). 범주별
    # 목록과 세는 명령은 `postgres_membership_repository.create` docstring 에 있다.
    # (2026-08-02 전에는 `membership_helpers.insert_membership` 도 있었고 아래
    #  `_ATOMIC_CREATE_SLOTS` 가 그것을 쟀다 — 호출부가 0이 돼 함수째 걷혔다.)
    # 여섯째 칸 — 시각 둘은 `server_default now()`(DB 시계) 유지. `fetch_memberships` 의
    # 정렬이 `created_at` 을 쓰고 같은 컬럼을 U 가 `func.now()` 로 찍는다(clock 규약 §6 (c)).
    (
        "postgres_membership_repository",
        MembershipRow.__table__,
        Membership,
        frozenset({"create", "update"}),
        frozenset(),
        frozenset({"created_at", "updated_at"}),
    ),
    # 2026-08-14: 존(매장 안의 한 공간)이 정본 C/U 를 열고 들어왔다. U 가 통짜 UPDATE 라
    # 컬럼↔필드 1:1 이 그 안전 조건이고, 그 대조가 여기서 처음 걸린다.
    # 다섯째 칸이 빈 이유: `Zone` 에 파생 필드가 없다(컬럼 6 == 필드 6). **소속 에어컨을
    # 엔티티가 안 품는 것이 그 이유다** — 방향이 반대라 `aircons.zone_id` 가 존을 가리키고,
    # 존+에어컨 조합은 조회 투영(`ZoneWithAirconsView`)이 진다.
    # 여섯째 칸이 빈 이유: C 가 컬럼을 **전부** 적는다. `status`(`server_default 'ACTIVE'`)와
    # 시각 둘(`server_default now()`)에 기본값이 있지만 이 슬롯은 엔티티 값(앱 시계·도메인
    # 초기 상태)을 명시하므로 DB 가 정하는 자리가 아니다 — 근거는 어댑터 `create` 의
    # `.values()` 주석.
    # `find_by` 는 안 연다: 자연키로 보이는 `(store_id, lower(name))` 이 **부분** UNIQUE 라
    # 단건 보장이 없다(아래 `_CONDITIONAL_UNIQUE_INDEXES` 의 `uq_zones_store_id_name`).
    (
        "postgres_zone_repository",
        ZoneRow.__table__,
        Zone,
        frozenset({"create", "update"}),
        frozenset(),
        frozenset(),
    ),
]

_CANON_CRUD_IDS = [module for module, _t, _e, _slots, _derived, _db in _CANON_CRUD_ADAPTERS]


def _adapters_with_slot(slot: str) -> list[tuple[str, Table, type, frozenset[str]]]:
    """그 `.values()` 슬롯을 연 어댑터만. 안 연 어댑터는 잴 문장 자체가 없다."""
    return [
        (module, table, entity, db_owned)
        for module, table, entity, slots, _derived, db_owned in _CANON_CRUD_ADAPTERS
        if slot in slots
    ]


_CANON_CREATE_ADAPTERS = _adapters_with_slot("create")
_CANON_CREATE_IDS = [module for module, _t, _e, _db in _CANON_CREATE_ADAPTERS]
_CANON_UPDATE_ADAPTERS = [(m, t, e) for m, t, e, _db in _adapters_with_slot("update")]
_CANON_UPDATE_IDS = [module for module, _table, _entity in _CANON_UPDATE_ADAPTERS]
_CANON_1TO1_ADAPTERS = [
    (module, table, entity, derived) for module, table, entity, _slots, derived, _db in _CANON_CRUD_ADAPTERS
]


def _db_can_decide(table: Table, name: str) -> bool:
    """그 컬럼을 `.values()` 에서 빼도 DB 가 값을 정해 주는가.

    "일부러 뺐다"는 선언이 성립하려면 뺀 자리를 DB 가 메울 수 있어야 한다. 셋 중 하나다:
      · NULL 을 받는다(태어날 때 없는 값 — `acked_at`·`completed_at` 류)
      · `server_default` 가 있다(`now()`·`'pending'` 류)
      · IDENTITY/serial 이다 — SQLAlchemy 가 그 테이블에서 autoincrement 로 해석한 컬럼.
        (`runtime.command_logs.id` 가 이 경우다. ORM 은 `Identity()` 를 명시하지 않고
        정수 단일 PK 로 두는데, DDL 을 만드는 그 해석을 여기서 그대로 읽는다.)
    셋 다 아니면 그 컬럼을 빼는 순간 INSERT 가 NOT NULL 위반으로 터진다 — 즉 선언이
    거짓이고, 진짜 드리프트를 "일부러"로 위장한 것이다.
    """
    column = table.columns[name]
    return (
        column.nullable
        or column.server_default is not None
        or column.identity is not None
        or table.autoincrement_column is column
    )


# 같은 문장을 부르는 **메서드 철자** — `t.insert().values(...)` · `t.update().where(...)`.
# `insert(t)` 처럼 함수로 부르면 체인 맨 앞이 `ast.Name` 이라 이름이 그대로 남지만,
# 메서드로 부르면 맨 앞은 **테이블 이름**(`control_policies`)이라 문장 종류가 사라진다.
# 2026-08-01 합류 전까지 `_statement_head` 가 Name 만 봐서, 그 철자를 쓰는
# `postgres_store_repository._insert_default_control_policy` 는 `statement="insert"` 필터에
# 걸리지도 않았다 — "위반 0" 이 아니라 **검사기가 안 봄**이었다. 같은 사각지대를 같은 판이
# `test_clock_injection_convention.py` 의 `_WRITE_METHODS` 로 이미 한 번 닫았는데 이쪽만
# 남아 있었다.
_STATEMENT_METHODS = frozenset({"insert", "update", "delete"})


def _statement_head(call: ast.Call) -> str | None:
    """`insert(t).values(...)` · `t.insert().values(...)` 의 **문장 종류** 이름.

    체인을 거꾸로 타 내려가며 두 철자를 함께 본다:
      · 함수 호출 — 맨 앞 `ast.Name` 의 이름(`insert` · `pg_insert` · `update`).
      · 메서드 호출 — 호출된 `ast.Attribute` 의 attr 이 문장 동사면 그것(`t.insert()`).
    못 찾으면 `None` — 호출자가 그 경우를 "못 읽었다"로 다뤄야 한다(조용히 접으면 래칫이
    죽는다).
    """
    node: ast.expr = call.func
    while True:
        if isinstance(node, ast.Attribute):
            node = node.value
        elif isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Attribute) and func.attr in _STATEMENT_METHODS:
                return func.attr
            node = func
        elif isinstance(node, ast.Name):
            return node.id
        else:
            return None


def _sole_values_call_keys(module_stem: str, method: str, *, statement: str | None = None) -> set[str]:
    """`persistence/<module_stem>.py` 의 `method` 안에 있는 **유일한** `.values(...)` 키 집합.

    손으로 나열한 목록(어댑터의 `.values(...)`, 짝 테스트의 assert 줄)은 "지금 있는 것"만
    말하고 "빠진 것"은 말하지 못한다 — 그래서 컬럼이 하나 더 생겨도 아무도 안 빨개진다.
    이 헬퍼는 그 목록을 사람이 아니라 AST 에서 읽어와 테이블 컬럼 집합과 맞대게 한다.

    래칫을 무력화하는 두 형태는 여기서 **먼저** 실패시킨다(조용히 통과시키면 안 된다):
    - `.values({...})`(positional dict) · `.values(**payload)` — 키가 AST 에 안 남아
      집합을 못 만든다. 못 읽는 것을 "0개"로 접으면 그 순간 래칫이 죽는다.
    - `.values(...)` 가 0개거나 2개 이상 — 어느 것을 계약으로 볼지 이 파일이 정할 수
      없다. 슬롯이 두 문장으로 갈렸다는 뜻이므로 그 자체가 검토 대상이다.

    `statement=` 를 주면 그 문장 종류(`"insert"` 등)로 **먼저 좁힌 뒤** 위 "유일" 규칙을
    적용한다. 원자 슬롯은 태생적으로 문장이 여럿이라(`issue` 는 스윕 UPDATE + INSERT 가
    한 트랜잭션이고, 그 원자성이 2026-07-04 발행 전멸을 막는 것 자체다) 좁히지 않으면
    잴 수 없다. 좁힌 뒤에도 그 종류가 2개 이상이면 여전히 빨개진다 —
    "어느 INSERT 가 계약인가"를 이 파일이 정하지 않는다는 규칙은 그대로다.
    """
    path = _persistence_module_path(module_stem)
    tree = ast.parse(path.read_text(), filename=str(path))
    defs = [node for node in ast.walk(tree) if isinstance(node, _INIT_DEF_TYPES) and node.name == method]
    assert len(defs) == 1, f"{module_stem}.{method} 정의가 {len(defs)}개다 — 래칫이 어느 것을 볼지 모른다"

    calls = [
        node
        for node in ast.walk(defs[0])
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "values"
    ]
    if statement is not None:
        heads = [_statement_head(call) for call in calls]
        assert all(head is not None for head in heads), (
            f"{module_stem}.{method} 의 `.values(...)` 체인 앞머리를 AST 로 못 읽었다 — "
            "못 읽는 것을 '아님'으로 접으면 래칫이 죽는다"
        )
        # `pg_insert` 는 postgres 방언 INSERT 다 — `on_conflict_do_*` 를 쓰는 원자
        # (`claim` · `announce` 등)가 그 철자를 쓴다. 같은 문장 종류를 다른 이름으로
        # 부른다는 이유로 필터에서 떨어뜨리면 그 슬롯은 "위반 0" 이 아니라 **검사기가
        # 안 봄**이 된다(2026-08-01 Member 합류 때 `claim` 이 실제로 그렇게 떨어졌다).
        aliases = {"insert": {"insert", "pg_insert"}}.get(statement, {statement})
        calls = [call for call, head in zip(calls, heads) if head in aliases]
    expected_kind = f"`{statement}(...)...values(...)`" if statement else "`.values(...)`"
    assert len(calls) == 1, (
        f"{module_stem}.{method} 안의 {expected_kind} 호출이 {len(calls)}개다(기대 1개) — "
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


@pytest.mark.parametrize(
    ("module_stem", "table", "entity", "derived"), _CANON_1TO1_ADAPTERS, ids=_CANON_CRUD_IDS
)
def test_stored_columns_and_entity_fields_are_one_to_one(module_stem, table, entity, derived) -> None:
    """저장 테이블 컬럼 집합 == (엔티티 필드 집합 − 선언된 파생 필드).

    U 슬롯이 "잠근 행 → 엔티티 복원 → mutate → 통짜 UPDATE" 라서, 이 1:1 이 U 의 안전
    조건이다. 엔티티에 없는 컬럼이 생기면 그 컬럼은 복원에도 저장에도 못 들어간다 —
    (`.values()` 에서 빠진 컬럼은 지워지진 않지만) 그 컬럼을 아는 코드가 도메인 쪽에 0이
    되어, 갱신이 필요해지는 순간 어디서 해야 할지가 사라진다.

    이 등식은 U 를 열기 전에 사람이 세어보고 산문으로 적어둔 것이었다(어댑터 (4) 주석).
    산문은 마이그레이션이 컬럼을 더할 때 같이 안 바뀐다 — 그래서 여기로 옮긴다.

    **파생 필드는 등록부 다섯 번째 칸에 이름으로 적어야 뺀다**(`Hub.node_count`). 그 칸
    자체도 두 방향으로 검사한다: 엔티티에 없는 이름을 적으면(낡은 선언) 빨개지고,
    **실제로 컬럼이 있는 이름**을 적으면(진짜 드리프트를 파생으로 위장) 빨개진다.
    """
    columns = set(table.columns.keys())
    fields = set(entity.model_fields)

    stale = sorted(derived - fields)
    assert stale == [], f"{module_stem}: 파생 필드로 선언됐는데 엔티티에 없는 이름이다(낡은 선언): {stale}"
    disguised = sorted(derived & columns)
    assert disguised == [], (
        f"{module_stem}: 파생이라고 선언된 이름이 실제 저장 컬럼이다 — 그 이름은 통짜 "
        f"UPDATE 대상이라 여기서 빼면 드리프트가 숨는다: {disguised}"
    )

    assert columns == fields - derived, (
        f"{module_stem}: 저장 컬럼과 엔티티 필드가 어긋난다 — U 슬롯의 통짜 UPDATE 전제가 깨졌다\n"
        f"컬럼에만 있음(엔티티에 없음): {sorted(columns - fields)}\n"
        f"엔티티에만 있음(컬럼 없음, 파생 선언도 없음): {sorted(fields - derived - columns)}"
    )


def _accepts_none(annotation) -> bool:
    """이 타입이 None을 값으로 받아들이는가(`Optional[X]` 여부)."""
    return type(None) in typing.get_args(annotation)


@pytest.mark.parametrize(
    ("module_stem", "table", "entity", "derived"),
    [
        pytest.param(
            *row,
            marks=pytest.mark.xfail(
                strict=True,
                reason="Hub.firmware_version 은 Optional 인데 컬럼은 NOT NULL — 계약 결정 대기(docstring NOTE)",
            ),
        )
        if row[0] == "postgres_hub_repository"
        else pytest.param(*row)
        for row in _CANON_1TO1_ADAPTERS
    ],
    ids=_CANON_CRUD_IDS,
)
def test_optional_fields_match_nullable_columns(module_stem, table, entity, derived) -> None:
    """엔티티가 None을 허용하는 필드와 DB가 null을 허용하는 컬럼이 정확히 같아야 한다.

    위 `test_stored_columns_and_entity_fields_are_one_to_one` 이 "필드 집합과 컬럼 집합이
    같은가"를 재는 것과 짝이다 — 이쪽은 그 교집합 위에서 "각 필드의 None 허용이 그 컬럼의
    NULL 허용과 같은가"를 잰다. 둘 다 정적으로는 안 보이고 데이터를 만나야 런타임에
    터진다:

        엔티티 Optional · DB NOT NULL  →  저장할 때 IntegrityError
        엔티티 필수     · DB nullable  →  옛 행에 null이 있으면 복원 시 ValidationError

    CHECK 제약은 도메인 enum에서 만들어 정의를 하나로 모을 수 있지만, null 허용은 그렇게
    못 한다 — 도메인이 "이 값은 없을 수 있다"를 정하고 스키마는 그걸 따르는 별개의 두
    선언이기 때문이다. 그래서 합치는 대신 어긋나면 실패하게 한다.

    파생 필드(등록부 네 번째 칸)는 저장 컬럼이 없으니 여기서도 뺀다 — 위 1:1 테스트가
    이미 "파생 필드는 컬럼이 없다"를 검증하므로, 여기서 또 없는 컬럼을 찾는 건 같은
    사실의 재확인일 뿐이다.

    이 테스트가 깨졌다면 둘 중 하나만 고쳐선 안 된다. 어느 쪽이 옳은지 먼저 정하고
    양쪽을 맞춘다.

    NOTE **`postgres_hub_repository` 는 실제로 어긋나 있어 `xfail(strict)` 로 표시했다.**
        `Hub.firmware_version` 이 `Optional[str] = None` 인데 `hubs.firmware_version` 은
        NOT NULL 이고 default 도 server_default 도 없다. 형제 `Node` 는 같은 필드를
        `str`(필수)로 두고 컬럼도 NOT NULL 이라 **둘이 비대칭**이고, 두 엔티티 다
        `provision()` 이 항상 `"unknown"` 을 채운다. 오늘 실행 경로에서는 None 이 되는
        자리가 없어 보이지만, 타입이 열려 있는 한 `Hub(...)` 를 직접 세워 이 필드를
        생략하면 저장 시 `IntegrityError` 로 **런타임에만** 터진다.

        어느 쪽으로 맞출지는 계약 결정이라 은수 몫이다. 고친 뒤에는 이 `xfail` 을
        **떼야 한다** — `strict=True` 라 고쳐지면 이 테스트가 XPASS 로 빨개져 알려준다.
    """
    entity_optionality = {
        name: _accepts_none(field.annotation)
        for name, field in entity.model_fields.items()
        if name not in derived
    }
    column_nullability = {column.name: column.nullable for column in table.columns}

    mismatched = {
        name: {"엔티티_None허용": entity_optionality[name], "DB_nullable": column_nullability[name]}
        for name in entity_optionality.keys() & column_nullability.keys()
        if entity_optionality[name] != column_nullability[name]
    }

    assert mismatched == {}, f"{module_stem}: null 허용이 어긋난 필드: {mismatched}"


@pytest.mark.parametrize(("module_stem", "table", "entity"), _CANON_UPDATE_ADAPTERS, ids=_CANON_UPDATE_IDS)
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

    식별자만 빼는 이유: 식별자는 WHERE 술어라 SET 대상이 아니다. 그것을 `.values()` 에
    넣는 순간 그건 갱신이 아니라 재식별이다.

    NOTE **식별자를 `"id"` 리터럴로 읽지 않는다(2026-08-13).** 그 철자는 "PK 는 언제나
    서버가 채번한 uuid 컬럼 `id` 다" 라는 전제 위에 서 있었는데, `devices` 가 그 전제를
    깼다 — PK 가 하드웨어의 자연키(`mac_address`)다. 리터럴을 그대로 두면 그 테이블의 U 가
    **PK 를 SET 에 적어야만** 통과하게 되어, 이 래칫이 금지하는 재식별을 이 래칫이
    강요하는 상태가 된다. PK 컬럼으로 읽으면 기존 테이블에서는 결과가 그대로다(전부
    `id` 단일 PK).
    """
    expected = set(table.columns.keys()) - set(table.primary_key.columns.keys())
    actual = _sole_values_call_keys(module_stem, "update")
    assert actual == expected, (
        f"{module_stem}.update 의 `.values(...)` 가 저장 컬럼과 어긋난다\n"
        f"저장은 하는데 `.values()` 에 없음(갱신이 조용히 유실된다): {sorted(expected - actual)}\n"
        f"`.values()` 에만 있음(그런 컬럼이 없다): {sorted(actual - expected)}"
    )


@pytest.mark.parametrize(
    ("module_stem", "table", "entity", "db_owned"), _CANON_CREATE_ADAPTERS, ids=_CANON_CREATE_IDS
)
def test_insert_names_every_column(module_stem, table, entity, db_owned) -> None:
    """C 슬롯 `.values(...)` 키 집합 == 저장 컬럼 집합(`id` 포함) − 선언된 DB 소유 컬럼.

    같은 드리프트의 C 쪽 얼굴이다. 여기서 빠진 컬럼은 DB 기본값(또는 NULL)으로 태어나
    엔티티가 들고 온 값이 버려진다 — 기본은 `id`·시각까지 엔티티가 들고 오므로
    (어댑터 `create` 주석 참조) **빼는 자리가 하나도 없다**(`db_owned` 가 빈 집합).

    빼는 자리가 있는 슬롯은 그 이유를 등록부 여섯 번째 칸에 이름으로 적는다
    (`comfort_feedback.created_at` — DB 시계, clock 규약 §6). 그 선언 자체도 두 방향으로
    검사한다 — 아무 이름이나 적어 진짜 드리프트를 "일부러 뺐다"로 위장할 수 없어야 한다:
    ① 그 테이블에 없는 컬럼 이름이면(낡은 선언) 빨개진다.
    ② **DB 가 실제로 정할 수 있는 컬럼이 아니면**(NULL 도 못 되고 `server_default` 도
       IDENTITY 도 아니다) 빨개진다. 그런 컬럼을 빼면 INSERT 자체가 터지므로
       "일부러 뺐다"가 성립하지 않는다.
    """
    columns = set(table.columns.keys())

    stale = sorted(db_owned - columns)
    assert stale == [], f"{module_stem}.create: DB 소유로 선언됐는데 그런 컬럼이 없다(낡은 선언): {stale}"

    ungrounded = sorted(name for name in db_owned if not _db_can_decide(table, name))
    assert ungrounded == [], (
        f"{module_stem}.create: DB 소유로 선언됐지만 NOT NULL 이고 `server_default`·IDENTITY 도 "
        f"없다 — 빼면 INSERT 가 터진다. 일부러 뺀 것이 아니라 진짜 드리프트다: {ungrounded}"
    )

    expected = columns - db_owned
    actual = _sole_values_call_keys(module_stem, "create")
    assert actual == expected, (
        f"{module_stem}.create 의 `.values(...)` 가 저장 컬럼과 어긋난다\n"
        f"컬럼인데 `.values()` 에 없음(엔티티 값이 버려진다 — 제외라면 등록부에 이유와 함께 적어라): "
        f"{sorted(expected - actual)}\n"
        f"`.values()` 에만 있음(그런 컬럼이 없거나, 제외로 선언해 둔 것을 다시 넣었다): "
        f"{sorted(actual - expected)}"
    )


def test_canon_crud_slot_declarations_match_the_adapter() -> None:
    """등록부 네 번째 칸(연 슬롯)이 어댑터 실물과 같은지.

    **왜 이 검사가 있나.** 슬롯 선언은 위 두 `.values()` 래칫의 **검사 범위**다. 선언이
    실물과 어긋나는 두 방향 모두 조용하다:
    - 선언에 없는데 어댑터엔 `create`/`update` 가 있다 → 그 슬롯이 검사에서 통째로 빠진다.
      빈 집합이 "안 열었다"가 아니라 "래칫 끄기"로 쓰이는 순간이 이것이다.
    - 선언에 있는데 어댑터엔 없다 → `_sole_values_call_keys` 가 정의 0개로 터지므로
      이쪽은 이미 빨개진다. 그래도 메시지가 여기서 더 정확하다.

    즉 "그 어댑터가 무슨 슬롯을 여는가"를 사람 기억이 아니라 AST 에서 읽어 맞댄다.
    """
    mismatches: list[str] = []
    for module_stem, _table, _entity, slots, _derived, _db in _CANON_CRUD_ADAPTERS:
        path = _persistence_module_path(module_stem)
        tree = ast.parse(path.read_text(), filename=str(path))
        defined = {
            node.name
            for node in ast.walk(tree)
            if isinstance(node, _INIT_DEF_TYPES) and node.name in {"create", "update"}
        }
        if defined != set(slots):
            mismatches.append(f"{module_stem}: 등록 {sorted(slots)} ≠ 실제 정의 {sorted(defined)}")
    assert mismatches == [], (
        "_CANON_CRUD_ADAPTERS 의 슬롯 선언이 어댑터 실물과 어긋난다 — 선언은 `.values()` "
        "래칫의 검사 범위라, 어긋나면 그 슬롯이 조용히 안 재진다:\n" + "\n".join(mismatches)
    )


# ----------------------------------------------------------------------------
# `find_by` 슬롯은 실제 UNIQUE 제약에 뒷받침돼야 한다 (래칫)
# ----------------------------------------------------------------------------
#
# **왜 이 래칫이 있나.** 정본 CRUD 6슬롯 중 `find_by(**unique_key) -> E | None` 은
# 조회 편의 메서드가 아니라 **"이 키 조합엔 DB UNIQUE 제약이 있다"는 주장 자체**다.
# 유니크가 아닌 키로 부르면 실패가 아니라 **아무 일도 안 일어난 것처럼 보인다** —
# `LIMIT 1` 이든 `.first()` 든 두 행 중 하나가 조용히 돌아오고, 반환형의 `| None` 이
# "0개 아니면 1개"라는 거짓말이 된다.
#
#     find_by(store_id=s)  # uq 는 (store_id, name) 인데 store_id 만 걸었다
#     → 그 매장 에어컨이 한 대뿐인 테스트 데이터에서는 **통과한다**
#     → 프로덕션에서 두 번째 에어컨이 등록되는 날부터 둘 중 아무거나 돌아온다
#     → 예외 0, 로그 0. 응답은 200 이고 값만 틀리다
#
# 테스트는 "한 일"을 재고 래칫은 "빠뜨린 것"을 잰다 — 이 실패 모드는 한 건짜리
# 테스트 데이터로는 원리상 절대 안 걸리고 리뷰가 놓치면 그대로 나간다. 그래서
# 사람 눈이 아니라 여기서 스키마와 맞대게 한다.

_FIND_BY = "find_by"

# 키가 아니라 **읽는 방식**을 정하는 인자. 키 집합에서 빼고 센다.
#
# 2026-08-06 에 생겼다 — R 정본이 `for_update` 로 락 여부를 받는다는 결정이 레포 전체로
# 퍼지면서, 이 래칫이 그것을 **키 컬럼으로 오해**했다(`['for_update', 'member_id',
# 'store_id']` 에 대응하는 UNIQUE 가 없다며 빨개졌다). 오해를 그대로 두면 규약을 따르는
# 슬롯마다 빨개지고, 그러면 사람이 래칫을 끄게 된다.
#
# **명부를 닫아 두는 것이 이 완화의 안전장치다.** 아무 이름이나 빼 주면 진짜 키를
# `for_update` 처럼 생긴 이름으로 감출 수 있다. 여기 적힌 이름만 빠지고, 그것도
# `_modifier_violations` 가 **기본값 있는 bool** 인지 확인한 것만 빠진다 — 기본값이 없으면
# 호출자가 반드시 넘겨야 하는 값이라 사실상 키 자리에 들어갈 수 있고, bool 이 아니면
# 애초에 "읽는 방식"이 아니다.
_FIND_BY_MODIFIERS = frozenset({"for_update"})


def _orm_metadata() -> MetaData:
    """`orm/` 의 모든 모듈을 실제로 import 해 채운 `Base.metadata`.

    Row 클래스를 손으로 나열해 import 하면 새 `orm/` 파일이 생겼을 때 이 래칫만
    그 테이블을 못 본다 — 검사 범위에서 조용히 빠지는 것이 이 파일이 막으려는
    바로 그 실패 모드다. 디렉터리를 훑어 import 하면 파일이 생기는 즉시 대상이 된다.
    """
    for path in sorted(ORM_ROOT.glob("*.py")):
        if path.stem == "__init__":
            continue
        importlib.import_module(f"app.core.adapters.outbound.persistence.orm.{path.stem}")
    return Base.metadata


def _is_conditional(obj: Index | UniqueConstraint) -> bool:
    """부분(조건부) 유니크인가 — `postgresql_where` 가 붙었는가.

    `bool(TextClause)` 는 SQLAlchemy 가 TypeError 를 던지므로 `is not None` 으로만 본다.
    """
    return obj.dialect_kwargs.get("postgresql_where") is not None


def _conditional_unique_names(metadata: MetaData) -> set[str]:
    """`postgresql_where` 가 붙은 유니크 제약/인덱스의 이름들(= 후보에서 빠지는 것들)."""
    names: set[str] = set()
    for table in metadata.tables.values():
        for constraint in table.constraints:
            if isinstance(constraint, UniqueConstraint) and _is_conditional(constraint):
                names.add(constraint.name or f"<unnamed on {table.fullname}>")
        for index in table.indexes:
            if index.unique and _is_conditional(index):
                names.add(index.name or f"<unnamed on {table.fullname}>")
    return names


def _unique_key_sets(table: Table) -> set[frozenset[str]]:
    """이 테이블에서 **단건을 보장하는** 키 컬럼 집합들.

    후보에 넣는 것:
    - PK(판정규칙 ③ — PK 도 유니크다. `find(id, ...)` 슬롯은 이 래칫 대상이 아니지만
      `find_by(id=...)` 처럼 PK 를 자연키로 쓰는 호출이 있으면 그건 정당하다).
    - 조건 없는 `UniqueConstraint`.
    - 조건 없는 `unique=True` 인덱스.

    후보에서 빼는 것:
    - **조건부(부분) 유니크**(판정규칙 ② — `_is_conditional`). `WHERE status='ACTIVE'`
      같은 술어가 붙으면 그 조건 **밖** 행은 몇 개든 있을 수 있다. `find_by` 는 그 술어를
      키에 담지 못하므로(담으면 그건 이미 자연키가 아니다) 단건 보장이 깨진다 —
      예: `uq_control_policies_active_aircon` 이 있어도 같은 aircon_id 의 ARCHIVED
      정책은 여러 건이라 `find_by(aircon_id=...)` 는 그중 아무거나 돌려준다.
    - 표현식(expression)을 포함한 인덱스. `lower(name)` 같은 식은 컬럼 이름 집합으로
      환원되지 않으므로 "키 집합이 정확히 일치"를 판정할 수 없다 — 못 읽는 것을
      후보로 접으면 그 순간 래칫이 거짓 초록을 낸다.

    이 래칫이 **못 잡는 것**(정직하게 남긴다):
    - NULL 허용 컬럼 위의 유니크. PG 는 기본(NULLS DISTINCT)에서 NULL 을 서로 다르게
      보므로 키 값이 NULL 이면 행이 여럿일 수 있다. 다만 `= NULL` 은 애초에 아무 행도
      매치하지 않아 "조용한 오답"이 되지 않고, 오늘 이 레포의 무조건 유니크 6개는 전부
      NOT NULL 컬럼 위에 있다(실측) — 그래서 규칙으로 넣지 않고 여기 적어만 둔다.
    - `store_id: UUID | AnyStore` 처럼 경계 술어를 지울 수 있는 파라미터. 키 집합은
      맞는데 호출자가 `ANY_STORE` 를 넣으면 WHERE 에서 그 컬럼이 사라진다 — 아래
      `_find_by_def_violations` 가 어노테이션으로 잡는다(정적으로 볼 수 있는 범위까지만).
    """
    key_sets: set[frozenset[str]] = set()
    if table.primary_key.columns:
        key_sets.add(frozenset(column.name for column in table.primary_key.columns))
    for constraint in table.constraints:
        if isinstance(constraint, UniqueConstraint) and not _is_conditional(constraint):
            key_sets.add(frozenset(column.name for column in constraint.columns))
    for index in table.indexes:
        if not index.unique or _is_conditional(index):
            continue
        if len(index.expressions) != len(index.columns):
            continue  # 표현식 인덱스 — 컬럼 이름 집합으로 환원 불가(위 docstring 참조)
        key_sets.add(frozenset(column.name for column in index.columns))
    return key_sets


def _all_unique_key_sets(metadata: MetaData) -> set[frozenset[str]]:
    """레포 전체 테이블의 단건 보장 키 집합 합집합(호출부 검사용 — 아래 참조)."""
    return {keys for table in metadata.tables.values() for keys in _unique_key_sets(table)}


def _annotation_names(node: ast.expr | None) -> set[str]:
    """타입 힌트에 등장하는 식별자 이름 전부(`Optional[UUID] | AnyStore` → {Optional, UUID, AnyStore})."""
    if node is None:
        return set()
    names: set[str] = set()
    for child in ast.walk(node):
        if isinstance(child, ast.Name):
            names.add(child.id)
        elif isinstance(child, ast.Attribute):
            names.add(child.attr)
        elif isinstance(child, ast.Constant) and isinstance(child.value, str):
            try:
                names |= _annotation_names(ast.parse(child.value, mode="eval").body)
            except SyntaxError:  # pragma: no cover - 문자열 annotation 이 파싱 불가한 경우
                names.add(child.value)
    return names


def _find_by_defs(path: Path) -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
    tree = ast.parse(path.read_text(), filename=str(path))
    return [node for node in ast.walk(tree) if isinstance(node, _INIT_DEF_TYPES) and node.name == _FIND_BY]


def _params_with_defaults(node: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    """기본값이 있는 파라미터 이름들.

    위치 기본값(`defaults`)은 `posonlyargs + args` 의 **꼬리**에 붙고, 키워드 전용
    기본값(`kw_defaults`)은 `kwonlyargs` 와 같은 길이로 정렬되며 없으면 `None` 이다.
    """
    positional = [*node.args.posonlyargs, *node.args.args]
    names = {arg.arg for arg in positional[len(positional) - len(node.args.defaults) :]}
    names |= {
        arg.arg for arg, default in zip(node.args.kwonlyargs, node.args.kw_defaults) if default is not None
    }
    return names


def _modifier_violations(
    node: ast.FunctionDef | ast.AsyncFunctionDef, params: list[ast.arg], where: str
) -> list[str]:
    """키 집합에서 빼 주는 인자가 **정말로 읽는 방식 인자인지** 확인한다.

    빼 주는 순간 그 이름은 유니크 검사를 통과하지 않는다 — 그래서 아무 이름이나 빼 주면
    래칫에 구멍이 난다. 명부(`_FIND_BY_MODIFIERS`)로 이름을 닫고, 여기서 모양을 닫는다.
    """
    defaulted = _params_with_defaults(node)
    violations: list[str] = []
    for arg in params:
        if arg.arg not in _FIND_BY_MODIFIERS:
            continue
        if arg.arg not in defaulted:
            violations.append(
                f"{where}: find_by 의 `{arg.arg}` 에 기본값이 없다 — 호출자가 반드시 넘겨야 하는 "
                "인자는 읽는 방식이 아니라 사실상 키 자리다. 키 집합에서 빼 주지 않는다"
            )
        if "bool" not in _annotation_names(arg.annotation):
            violations.append(
                f"{where}: find_by 의 `{arg.arg}` 가 bool 이 아니다 — 읽는 방식은 켜고 끄는 "
                "것이라 그 밖의 타입이면 키나 필터로 자란 것이다"
            )
    return violations


def _find_by_def_violations(paths: list[Path]) -> tuple[list[str], int]:
    """`find_by` 정의를 훑어 위반 목록과 **발견한 정의 수**를 함께 돌려준다.

    수를 같이 돌려주는 이유: 위반 0 은 "다 맞다"와 "볼 게 없다" 두 가지 뜻이고,
    이 래칫이 사는 동안 대부분은 후자다(오늘 `find_by` 구현은 0개다). 그 둘을 구별하지
    못하면 스캐너가 깨져 아무것도 못 찾게 된 날에도 초록이 나온다.
    """
    violations: list[str] = []
    seen = 0
    for path in paths:
        for node in _find_by_defs(path):
            seen += 1
            where = f"{path}:{node.lineno}"
            module_stem = path.stem

            table = next(
                (t for stem, t, _e, _slots, _derived, _db in _CANON_CRUD_ADAPTERS if stem == module_stem),
                None,
            )
            if table is None:
                violations.append(
                    f"{where}: {module_stem} 이 find_by 를 구현하는데 _CANON_CRUD_ADAPTERS 에 없다 "
                    "— 어느 테이블의 UNIQUE 제약과 맞댈지 알 수 없다. 등록부에 한 줄 추가하라"
                )
                continue

            if node.args.vararg is not None or node.args.kwarg is not None:
                violations.append(
                    f"{where}: find_by 가 *args/**kwargs 를 받는다 — 키 집합이 AST 에 안 남아 "
                    "이 래칫이 무력해진다. 유니크 키를 이름으로 나열하라"
                )
                continue

            params = [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]
            keys = frozenset(
                arg.arg
                for arg in params
                if arg.arg not in {"self", "cls"} and arg.arg not in _FIND_BY_MODIFIERS
            )
            violations.extend(_modifier_violations(node, params, where))

            scope_escapes = sorted(
                arg.arg for arg in params if "AnyStore" in _annotation_names(arg.annotation)
            )
            if scope_escapes:
                violations.append(
                    f"{where}: find_by 파라미터 {scope_escapes} 가 AnyStore 를 허용한다 — "
                    "ANY_STORE 를 넣으면 그 컬럼이 WHERE 에서 사라져 키 집합이 줄어든다"
                )

            candidates = _unique_key_sets(table)
            if keys not in candidates:
                violations.append(
                    f"{where}: find_by 키 집합 {sorted(keys)} 에 대응하는 UNIQUE 제약이 "
                    f"{table.fullname} 에 없다 — 단건 보장이 없으니 두 행 중 아무거나 조용히 "
                    f"돌아온다. 이 테이블의 단건 보장 키 집합: "
                    f"{sorted(sorted(c) for c in candidates)}"
                )
    return violations, seen


def _find_by_call_violations(paths: list[Path], metadata: MetaData) -> tuple[list[str], int]:
    """`*.find_by(...)` **호출부**의 키 집합을 훑는다(정의 검사의 보조 그물).

    정의(시그니처) 검사가 본체다 — 호출부 키는 어차피 시그니처에 바인딩되므로
    보통 같은 것을 본다. 이 검사가 따로 있는 이유는 구현이 `persistence/` 밖
    (포트 stub·인메모리 어댑터·쿼리 모듈)에 생겨 정의 스캔에 안 잡히는 경우다.
    그때는 어느 테이블인지 알 수 없으므로 **레포 전체 유니크 키 집합의 합집합**과
    맞댄다 — 느슨하지만 "어떤 테이블에서도 단건이 아닌 키 조합"은 확실히 잡는다.
    """
    all_keys = _all_unique_key_sets(metadata)
    violations: list[str] = []
    seen = 0
    for path in paths:
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            is_find_by = (isinstance(func, ast.Attribute) and func.attr == _FIND_BY) or (
                isinstance(func, ast.Name) and func.id == _FIND_BY
            )
            if not is_find_by:
                continue
            seen += 1
            where = f"{path}:{node.lineno}"
            if node.args or any(kw.arg is None for kw in node.keywords):
                violations.append(
                    f"{where}: find_by 호출이 위치인자 또는 `**` 언패킹을 쓴다 — 키 집합이 "
                    "AST 에 안 남아 유니크 검사가 무력해진다. 키워드로 나열하라"
                )
                continue
            # 읽는 방식 인자는 키가 아니다(`_FIND_BY_MODIFIERS`) — 정의 쪽과 같은 잣대다.
            keys = frozenset(
                kw.arg for kw in node.keywords if kw.arg is not None and kw.arg not in _FIND_BY_MODIFIERS
            )
            if keys not in all_keys:
                violations.append(
                    f"{where}: find_by({', '.join(sorted(keys))}) 의 키 집합과 정확히 같은 "
                    "UNIQUE 제약이 레포 어느 테이블에도 없다 — 단건이 아니면 `| None` 이 거짓말이 된다"
                )
    return violations, seen


# 이 레포의 `find_by` 슬롯 재고 — 아래 두 상수가 그 수를 못박는다. 어느 파일이 점유자인지는
# 이 주석이 아니라 스캐너가 안다(주석 명부는 낡아도 아무도 안 잡는다). 세는 명령(레포 루트에서):
#     grep -rn "def find_by" app/ --include=*.py     # 정의 — 스캐너는 persistence/(orm 제외)만 본다
#     grep -rn "find_by(" app/ --include=*.py        # 호출 — 스캐너는 AST 라 docstring 언급을 안 센다
#
# **이 수를 올리는 행위가 "유니크 근거를 확인했다"는 서명이다.** 근거:
# `uq_hubs_mac_address` · `uq_nodes_mac_address` 는 둘 다 `postgresql_where` 가 없는
# **전면 유니크**이고 `mac_address` 컬럼도 둘 다 NOT NULL 이라(orm/device.py)
# `where mac_address = :mac` 이 최대 1행을 보장한다. 조건부 유니크 8개(아래
# `_CONDITIONAL_UNIQUE_INDEXES`)는 애초에 후보에서 빠져 있어 이 자리에 못 온다 —
# 특히 노드의 `(aircon_id, node_type)`(`uq_nodes_active_aircon_type`)은 술어
# `status in ('ONLINE','PROVISIONING')` 밖 행이 여럿이라 후보가 아니고, 그래서 구
# `find_node_by_aircon_and_type` 은 슬롯이 아니라 원자 `claim_slot` 안으로 들어갔다.
#
# **2026-08-02 로 초대가 들어왔다** — `postgres_store_invitation_repository.find_by(*, code_hash)`
# 와 그 호출부(`JoinStoreUsecase.execute` (2)). 근거:
# `uq_store_invitations_code_hash`
# 는 `postgresql_where` 가 없는 **전면 유니크**이고 `code_hash` 컬럼도 NOT NULL 이다
# (orm/invitation.py). 같은 테이블의 `uq_store_invitations_open_per_store_role` 은 부분
# 유니크라 아래 `_CONDITIONAL_UNIQUE_INDEXES` 에 있고 후보가 아니다 — 그래서 "열린 초대
# 찾기" 는 `find_by` 가 아니라 `find_all` 의 필터 조합이 진다.
#
# NOTE 노드 쪽 정의는 **호출부가 아직 0이다**(그래서 호출 수는 2 그대로다). mac 이 이
# 테이블의 유일한 자연키이고 `announce` 의 충돌 대상(`index_elements=[mac_address]`)이
# 바로 그 키라 슬롯을 열었다 — 근거는 위 문단이 그 서명이다.
#
# 파일럿(Aircon)은 `find_by` 를 열지 않았다 — `uq_aircons_store_id_name` 이 진짜
# 자연키지만 호출자가 0이라서다(`ports/repositories/aircon_repository.py` docstring).
#
# 이 상수가 없으면 스캐너가 깨져 아무것도 못 찾게 된 날에도 위반 0으로 초록이 나온다
# (검사 대상 0을 통과로 위장하지 않기 위한 장치).
# **2026-08-02 로 Membership 도 들어왔다** — 정의 1 · 호출부 2 가 늘었다
# (`postgres_membership_repository.find_by(*, member_id, store_id)` 와 그 호출부 둘. 어디인지는
# 이 주석이 아니라 위 세는 명령이 안다 — 969c7f2 가 `membership_grants.grant` 의 알맹이를
# `grant_in_transaction` 으로 갈라내면서 여기 적혀 있던 명부가 그날로 낡았다).
# 근거(그 수를 올리는 행위가 이 서명이다): `uq_memberships_member_id_store_id` 는
# `postgresql_where` 가 없는 **전면 UNIQUE CONSTRAINT** 이고 `member_id`·`store_id` 둘 다
# NOT NULL 이다(orm/member.py `MembershipRow.__table_args__`, 실 DB `\d memberships` 로도
# 재확인). 그래서 `where member_id = :m and store_id = :s` 가 최대 1행을 보장하고
# `| None` 이 참이 된다. 조건부 유니크였다면 아래 `_CONDITIONAL_UNIQUE_INDEXES` 에 올라
# 후보에서 빠졌을 것이다 — `memberships` 에는 조건부 유니크가 없다(그 목록이 증명한다).
# **2026-08-04 — 호출부만 둘 늘었다(정의는 그대로).** `NodeService.resolve_node_on_hub` 이
# 명령을 보내기 전에 대상을 확인하면서 `NodeRepository.find_by(mac_address=…)` 와
# `HubRepository.find_by(mac_address=…)` 를 부른다. 새 슬롯을 연 것이 아니라 **이미 있던
# 슬롯의 첫(그리고 둘째) 호출자가 생긴 것**이다 — `NodeRepository.find_by` docstring 이
# *"오늘 `app/` 안에 호출자가 0"* 이라고 적어 두고 있었고, 그 문장이 이제 낡았다.
# 근거는 그 두 docstring 이 이미 대는 것과 같다: `uq_nodes_mac_address`·`uq_hubs_mac_address`
# 둘 다 `postgresql_where` 없는 전면 유니크이고 `mac_address` 가 NOT NULL 이라 `= :mac` 이
# 최대 1행을 보장한다.
# **2026-08-13 — 정의만 하나 늘었다(호출부는 그대로).** 기기 대장이
# `postgres_device_repository.find_by(*, serial_no)` 를 열었다. 근거(그 수를 올리는 행위가
# 이 서명이다): `uq_devices_serial_no` 는 `postgresql_where` 가 없는 **전면 UNIQUE
# CONSTRAINT** 라 `where serial_no = :serial_no` 가 최대 1행을 보장한다(실 DB `\d devices`
# 로도 재확인). 단서 하나 — 그 컬럼은 **nullable** 이라 위 `_unique_key_sets` docstring 의
# "이 래칫이 못 잡는 것" 첫 항목에 걸리는 첫 점유자다: 미기재 행은 여럿 공존한다. 다만
# `= NULL` 은 그중 아무것도 매치하지 않아 "둘 중 아무거나"가 아니라 **항상 0행**이고,
# 그래서 `| None` 이 거짓말이 되지는 않는다(포트 docstring 이 그 단서를 진다).
# 대장의 PK(`mac_address`)는 이 슬롯이 아니라 `find` 가 진다 — 허브·노드에서 MAC 이
# `find_by` 자리인 것은 거기 PK 가 uuid 라서고, 여기서는 MAC 이 곧 PK 다.
#
# **대장 갈래가 부르는 자리 둘.** 근거:
#   · `device_repository.find_by(serial_no=)` — 바로 위 문단의 `uq_devices_serial_no`.
#     소비자는 `DeviceRegistrationService.ensure_serial_no_free` **한 자리**다 — 등록도
#     수정도 그 슬롯을 지나므로 같은 값에 두 창구가 같은 코드·같은 안내를 낸다. 미기재
#     (`None`)는 아예 안 넘긴다(그 문단의 단서) — 안 그러면 NULL 을 서로 다르게 보는
#     UNIQUE 를 상대로 "안 적은 것끼리 충돌한다" 는 답이 나온다.
#   · `node_repository.find_by(mac_address=)` — `uq_nodes_mac_address`(조건 없는 전면
#     UNIQUE). 용도 전환이 대장 줄의 짝인 배치 줄 **한 개**를 찾는 자리라 단건 보장이
#     그대로 필요하다.
# `container.py` 의 `_record_hub_whitelist_report`(MQTT 구독자 `on_hub_whitelist_report`
# 배선)가 `hub_repo.find_by(mac_address=hub_mac)` 를 부른다 — 허브 보고는 MAC 으로
# 오는데 `record_whitelist_report` 는 `hub_id` 로 찾으므로, 저장 전에 MAC→Hub 를 이
# 슬롯으로 한 번 해석한다. 근거는 위 문단과 같다:
# `uq_hubs_mac_address` 가 `postgresql_where` 없는 전면 UNIQUE 라 최대 1행을 보장한다.
# 저장 워커 `store_report_batch_usecase.py` 의 whitelist 갈래도 같은 까닭으로 같은 메서드를 부른다.
#
# `device_assignment_service._log_hub_mismatch` 가 `node_repository.find_by(mac_address=)`
# 를 부른다 — 보고가 소속을 못 채운 원인(다른 허브 소유 vs 무소속)을 가르려고 현재
# `hub_id` 를 다시 읽는다. 근거는 `uq_nodes_mac_address`(조건 없는 전면 UNIQUE).
_EXPECTED_FIND_BY_DEFS = 5
_EXPECTED_FIND_BY_CALLS = 11


def test_find_by_slot_keys_match_a_full_unique_constraint() -> None:
    """`find_by` 정의의 키 집합 == 그 테이블의 어떤 UNIQUE 제약 컬럼 집합(정확히 일치).

    **왜 이 래칫이 있나.** `find_by` 는 조회 헬퍼가 아니라 "이 키 조합엔 UNIQUE 제약이
    있다"는 주장이다. 유니크가 아닌 키로 부르면 예외도 로그도 없이 두 행 중 아무거나
    돌아오고 반환형 `| None` 이 거짓말이 된다 — 한 건짜리 테스트 데이터로는 원리상 절대
    안 걸리고, 프로덕션에서 두 번째 행이 생기는 날 조용한 오답이 된다(섹션 머리 주석 참조).

    판정 규칙:
    ① **컬럼 전부 일치.** 부분 조합은 단건이 아니다 —
       `uq_aircons_store_id_name` 이 (store_id, name) 이면 `find_by(store_id=...)` 만으로는
       그 매장 에어컨이 여러 대라 실패해야 한다.
    ② **조건부(부분) 유니크는 후보에서 뺀다.** `postgresql_where` 가 붙은 제약/인덱스는
       그 조건 밖 행이 여럿이라 단건 보장이 깨진다(`_unique_key_sets` 참조).
    ③ **PK 도 유니크다.** `find(id, ...)` 슬롯은 이 래칫 대상이 아니지만 `find_by(id=...)`
       처럼 PK 를 자연키로 쓰는 호출은 정당하다.

    스캔 대상은 `_persistence_files_excluding_orm()`(orm/ 제외 persistence/ 전체) 의 정의와
    `app/` 전체의 호출부다. 어느 테이블과 맞댈지는 `_CANON_CRUD_ADAPTERS` 등록부가 정한다 —
    등록되지 않은 모듈이 `find_by` 를 구현하면 그 자체가 위반이다(맞댈 대상이 없으니
    조용히 통과시킬 수 없다).
    """
    metadata = _orm_metadata()
    def_violations, _ = _find_by_def_violations(_persistence_files_excluding_orm())
    call_violations, _ = _find_by_call_violations(_iter_py_files(APP_ROOT), metadata)
    violations = def_violations + call_violations
    assert violations == [], (
        "find_by 슬롯이 UNIQUE 제약에 뒷받침되지 않는다 — 단건 보장이 없으면 `| None` 이 "
        "거짓말이 되고, 두 번째 행이 생기는 날 조용한 오답이 된다:\n" + "\n".join(violations)
    )


def test_find_by_slot_inventory_is_registered() -> None:
    """지금 검사 대상이 몇 개인지를 **명시적으로** 못박는다(0 을 통과로 위장하지 않기).

    점유자 명부를 여기 산문으로 적지 않는다 — 낡는다(2026-08-02 합류 전까지 "정의 1개·
    호출부 2개(Hub)" 라고 적혀 있었고, 그 사이 Node·Membership·StoreInvitation 이 들어와
    거짓이 됐다). 지금 몇인지는 아래 `_EXPECTED_FIND_BY_*` 가 말하고, 어디인지는 세는
    명령이 말한다(레포 루트에서 `grep -rn "def find_by" app/ --include=*.py`).
    위 테스트만 있으면 그
    초록이 "전부 유니크 근거가 있다"인지 "볼 게 아예 없다"인지 구별되지 않고, 스캐너가
    깨져 아무것도 못 찾게 된 날에도 똑같이 초록이 나온다. 그래서 skip 이 아니라 **수를
    단언**한다 — 새 `find_by` 가 생기면 여기서 빨개지고, 그 수를 올리는 행위가 "유니크
    근거를 확인했다"는 서명이 된다.
    """
    metadata = _orm_metadata()
    _, def_count = _find_by_def_violations(_persistence_files_excluding_orm())
    _, call_count = _find_by_call_violations(_iter_py_files(APP_ROOT), metadata)
    assert (def_count, call_count) == (_EXPECTED_FIND_BY_DEFS, _EXPECTED_FIND_BY_CALLS), (
        f"find_by 슬롯 재고가 달라졌다 — 정의 {def_count}개(등록 {_EXPECTED_FIND_BY_DEFS}), "
        f"호출부 {call_count}개(등록 {_EXPECTED_FIND_BY_CALLS}).\n"
        "새로 열었다면 test_find_by_slot_keys_match_a_full_unique_constraint 가 초록인지 "
        "확인한 뒤 _EXPECTED_FIND_BY_* 를 올려라. 줄었다면 슬롯을 지운 것이 맞는지 확인하라."
    )


# 조건부(부분) 유니크 — `find_by` 후보에서 **빠지는** 것들. ORM 정의(`postgresql_where`)에서
# 실제로 읽어낸 것이며, 이름으로 넘겨짚은 목록이 아니다. 여기 있는 키 조합으로 `find_by` 를
# 열면 그 술어 밖 행이 여럿이라 단건 보장이 깨진다.
_CONDITIONAL_UNIQUE_INDEXES: frozenset[str] = frozenset(
    {
        # WHERE aircon_id is not null and status in ('ONLINE','PROVISIONING')
        # → OFFLINE 노드는 같은 (aircon_id, node_type) 로 여러 개일 수 있다.
        "uq_nodes_active_aircon_type",
        # WHERE revoked_at is null → 폐기된 토큰은 member 당 여러 개다.
        "uq_refresh_tokens_active_member",
        # WHERE aircon_id is null and status = 'ACTIVE' → INACTIVE/ARCHIVED 정책이 여럿.
        "uq_control_policies_active_store_default",
        # WHERE aircon_id is not null and status = 'ACTIVE' → 같은 위.
        "uq_control_policies_active_aircon",
        # WHERE used_at is null and revoked_at is null → 이미 쓴/철회한 초대가 여럿.
        "uq_store_invitations_open_per_store_role",
        # WHERE status = 'pending' → success/fail/timeout 로그가 여럿.
        "uq_runtime_command_logs_pending_ack_key",
        # WHERE hub_id IS NOT NULL / node_id IS NOT NULL → 반대편 종류의 행이 여럿.
        "uq_work_order_devices_hub",
        "uq_work_order_devices_node",
        # WHERE status = 'ACTIVE' → 접힌(INACTIVE) 존은 같은 (store_id, lower(name)) 로
        # 여럿이다. 이름 재사용을 열어 둔 대가이며, 그래서 이 키로 `find_by` 를 열면
        # "그 매장의 그 이름 존" 이 단건이라는 주장이 거짓이 된다.
        "uq_zones_store_id_name",
    }
)


def test_conditional_unique_constraints_are_not_find_by_candidates() -> None:
    """조건부 유니크가 후보에서 실제로 빠지는지 — 판정기 자체를 스키마에 직접 먹여 증명한다.

    위 두 테스트는 "조건부를 걸러내는가"를 **보여주지 못한다** — 실재하는 `find_by` 점유자가
    전부 무조건 유니크에 걸려 있어 걸러낼 대상이 애초에 그 표본에 없다(그러니 판정기에서
    `postgresql_where` 검사를 빼도 저 둘은 초록이다). 이 테스트가 그 자리를 메운다 —
    판정기(`_unique_key_sets`)를 실제 스키마에 직접 먹여
    ① 진짜 자연키는 후보에 있고 ② 조건부 유니크는 후보에 없다는 것을 확인한다. 판정기가
    조건부를 걸러내지 못하게 되면 (예: `postgresql_where` 검사를 빼면) 여기서 즉시 빨개진다.

    `_CONDITIONAL_UNIQUE_INDEXES` 목록 자체도 래칫이다 — 부분 인덱스에서 `WHERE` 를 떼거나
    새 부분 유니크를 더하면 목록이 어긋나 빨개지고, 그때 "이 키로 `find_by` 를 열어도 되나"를
    다시 판단하게 만든다.
    """
    metadata = _orm_metadata()

    observed = _conditional_unique_names(metadata)
    assert observed == _CONDITIONAL_UNIQUE_INDEXES, (
        "조건부(부분) 유니크 목록이 ORM 정의와 어긋난다 — find_by 후보 판정이 바뀌었다는 뜻이다\n"
        f"ORM 에만 있음(등록 필요): {sorted(observed - _CONDITIONAL_UNIQUE_INDEXES)}\n"
        f"등록부에만 있음(WHERE 가 사라졌거나 제약이 없어졌다): "
        f"{sorted(_CONDITIONAL_UNIQUE_INDEXES - observed)}"
    )

    # ① 진짜 자연키·PK 는 후보다(판정규칙 ①·③).
    aircons = _unique_key_sets(AirconRow.__table__)
    assert frozenset({"store_id", "name"}) in aircons, (
        f"uq_aircons_store_id_name 이 find_by 후보에서 사라졌다 — 판정기가 깨졌다: {aircons}"
    )
    assert frozenset({"id"}) in aircons, f"PK 가 find_by 후보에서 빠졌다(판정규칙 ③): {aircons}"
    # 부분 조합은 후보가 아니다(판정규칙 ① — 그 매장 에어컨은 여러 대다).
    assert frozenset({"store_id"}) not in aircons, (
        f"(store_id) 만으로 단건이라고 판정했다 — 컬럼 전부 일치 규칙이 깨졌다: {aircons}"
    )

    # ② 조건부 유니크의 컬럼 조합은 어느 것도 후보에 없다(판정규칙 ②).
    leaked: list[str] = []
    for table in metadata.tables.values():
        candidates = _unique_key_sets(table)
        for index in table.indexes:
            if not (index.unique and _is_conditional(index)):
                continue
            columns = frozenset(column.name for column in index.columns)
            if columns in candidates:
                leaked.append(f"{table.fullname}.{index.name} {sorted(columns)}")
    assert leaked == [], (
        "조건부 유니크의 컬럼 조합이 find_by 후보로 새어 들어갔다 — 그 술어 밖 행은 "
        "여럿이라 단건 보장이 없다:\n" + "\n".join(leaked)
    )


# ----------------------------------------------------------------------------
# find_all 슬롯 — 선택 필터의 기본값은 UNSET, 경계는 기본값 없음 (2026-08-01)
# ----------------------------------------------------------------------------
#
# 이 래칫이 재는 것은 셋이고 전부 **조용히 틀리는** 실패다:
#
#   ① `**kwargs` 를 받지 않는다.  `find_all(store_id=s, hub=x)` 오타가 kwargs 에서는
#      술어 없이 통과해 **경계 안 전체**를 돌려준다. 명시 인자면 TypeError 로 즉사한다.
#      (설계문서 R 슬롯의 `**filters` 는 *모양* 의 표기지 리터럴 kwargs 지시가 아니다.)
#   ② `store_id` 에 기본값이 없다. 경계라 생략이 곧 fail-open 이다(설계문서 규칙 1).
#   ③ 선택 필터의 기본값은 `UNSET` 이다. `None` 을 기본값으로 쓰면 그 자리가 SQL NULL
#      (`IS NULL`)과 "술어 없음" 두 뜻을 겸하게 된다 — 2026-08-01 이전 Node 의
#      `aircon_id=None` 기본값이 정확히 그 상태였고, 필터를 하나 더 여는 순간
#      `hub_id=None` 이 "허브 없는 노드"인지 "허브로 안 거름"인지 갈렸다.
#
# 정적 타입체커가 없으므로(dev 의존성은 pytest·import-linter·ruff 뿐) 이 셋을 지키는
# 것은 시그니처를 AST 로 읽는 이 래칫뿐이다.
_FIND_ALL = "find_all"
_SCOPE_PARAM = "store_id"

# NOTE 매장에 **안 매달린** 엔티티의 `find_all` — 여기서는 위 ② 가 **뒤집힌다.**
#
# 위 ②("경계 `store_id` 는 반드시 있고 기본값은 없다")는 *모든* `find_all` 이 매장에
# 매달린다는 전제 위에 서 있는데, 03 설계문서 규칙 4 가 그 전제를 깨는 부류를 이미 이름으로
# 열거해 뒀다(Store·Member·Membership·RefreshToken·WorkOrder — 매장 자신이거나 매장에 안
# 매달린다). 그중 `find_all` 을 연 것이 여기 있다.
# (`store_repository.py` 의 `find_all` docstring 이 "구현 전환 때 고쳐야 한다"고 적어 둔
#  자리이고, 2026-08-02 Store·RefreshToken 전환이 점유자를 만들면서 그때가 왔다.)
#
# 그래서 이 파일들에서는 검사가 두 방향으로 간다:
#   · `store_id` 가 **있으면** 빨개진다. 죽은 경계 인자를 "계약 통일" 로 두면 *이 엔티티에
#     매장 경계가 있다* 는 거짓 신호가 되고, 다음 사람이 그 인자에 값을 채워 넣으려다 없는
#     컬럼을 찾는다.
#   · **끄는 스위치가 아니다.** 값이 그 슬롯의 **진짜 경계 인자 이름**이고, ② 검사(경계는
#     반드시 있고 기본값이 없다)는 그 이름에 그대로 걸린다. 경계가 아예 없는 전역 목록만
#     `None` 이다 — 그 등록은 "이 목록은 fail-open 이 아니라 원래 전역이다"라는 서명이다.
#
# 키는 **모듈의 레포 상대경로**다(파일 하나 = 저장소 하나 · 포트 하나). 여기 한 줄을 더하는
# 행위가 "이 엔티티가 매장에 안 매달린다는 것을 03 규칙 4 로 확인했다"는 서명이다.
# NOTE 좁게 유지하라. 여기 파일을 더하는 것은 "이 테이블에 매장 컬럼이 없다"는 주장이고,
#    틀리면 매장 경계 없는 목록 조회가 조용히 열린다.
# NOTE 아무 파일이나 적어 ② 를 끄는 것을 막기 위해, 아래 `test_find_all_slot_inventory_is_registered`
#    가 **등록된 파일이 실제로 `find_all` 을 정의하는지**까지 함께 잰다 — 낡은 등록은 그
#    자리에서 빨개진다.
_STORE_UNBOUND_FIND_ALL: dict[str, str | None] = {
    # 매장 자신은 매장 경계에 안 매달린다(포트 docstring 의 NOTE ) — 목록이 전역이다
    # (관리자 매장 목록). 경계 인자가 없다.
    "app/core/ports/repositories/store_repository.py": None,
    "app/core/adapters/outbound/persistence/repositories/postgres_store_repository.py": None,
    # `refresh_tokens` 에 매장 컬럼이 없다(실측 2026-08-02: `\d refresh_tokens` 의 컬럼은
    # id·member_id·expires_at·revoked_at·created_at). 경계는 회원이다.
    "app/core/ports/repositories/refresh_token_repository.py": "member_id",
    "app/core/adapters/outbound/persistence/repositories/postgres_refresh_token_repository.py": "member_id",
    # `devices` 에 매장 컬럼이 없다(실측 2026-08-13: `\d devices` 의 컬럼은 mac_address·
    # device_type·serial_no·model·firmware_version·note·retired_at·created_at·updated_at).
    # **창고 기기가 그 이유다** — 물건은 배치보다 오래 살고, 어느 매장에 있는지는 배치 줄
    # (`hubs.store_id`)이 지는 사실이다. 그래서 경계 인자 자체가 없는 전역 목록이라 `None`
    # 이다(위 Store 와 같은 등급이고, RefreshToken 처럼 "다른 이름의 경계" 가 있는 것이
    # 아니다). 재고 목록은 원래 전역이라는 서명이다.
    "app/core/ports/repositories/device_repository.py": None,
    "app/core/adapters/outbound/persistence/repositories/postgres_device_repository.py": None,
}

# `app/` 안의 `find_all` 정의 재고. 지금 어느 파일이 점유자인지는 이 주석이 아니라
# 스캐너가 안다 — 세는 명령(레포 루트에서):
#     grep -rn "def find_all" app/ --include=*.py
#
# Aircon 은 `find_all` 을 열지 않았다 — 목록 조회가 `DeviceQueries` 로 갈려 점유자가
# 0이다(`ports/repositories/aircon_repository.py` docstring). 이 수가 늘면 새 슬롯이
# 열린 것이고, **그때 위 ①②③ 을 확인했다는 서명이 이 수를 올리는 행위다.**
# 상수가 없으면 스캐너가 깨져 아무것도 못 찾게 된 날에도 위반 0으로 초록이 나온다.
# 2026-08-02: `DeviceCommandRepository.list_command_logs` 가 `find_all` 로 접히면서
# 포트·어댑터 두 정의가 늘었다. 그 슬롯의 `store_id` 는 한 컬럼 술어가 아니라 **조인 경계**다
# — `device_commands` 에 `store_id` 컬럼이 없어 에어컨·(노드→에어컨)·허브 셋 중 하나로 닿는다.
# 같은 날 Store·StoreInvitation 구현 전환이 어댑터 두 정의를 더 들여왔다(포트 쪽 둘은
# 그 전 커밋이 이미 열어 뒀다).
# 페이지네이션 인자 — **필터가 아니다.** 아래 ③ 규약(선택 필터 기본값은 `UNSET`)에서 뺀다.
# `UNSET` 이 뜻하는 것은 "술어를 안 건다"인데 `limit` 은 애초에 술어가 아니라 `LIMIT` 절이고,
# 생략하면 술어가 없어지는 게 아니라 **행 수 상한이 없어진다** — 뜻이 정반대다.
# NOTE 좁게 유지하라. 여기 이름을 더하는 것은 그 인자가 WHERE 에 안 들어간다는 주장이고,
#    틀리면 "생략 = 전체 반환"이 조용히 열린다. 지금 점유자는 `DeviceCommandRepository.find_all`
#    하나이고, 그중 `cursor` 는 본문이 아직 안 쓴다(포트 docstring 에 적혀 있다).
_PAGINATION_PARAMS = frozenset({"limit", "cursor"})

# `find_all` 의 인자 중 **선택 필터가 아니라 목록의 주어**인 이름. 파일별로 등록한다.
#
# ③ 규약(선택 필터 기본값은 `UNSET`)은 "생략이 정상인 축" 을 전제한다. 그 전제가 안 서는
# 자리가 있다 — `zone_schedules` 는 존에 매달린 목록 그 자체라 `zone_id` 없이는 무엇을
# 돌려줄지가 정의되지 않는다. 여기에 `UNSET` 기본값을 주면 *"존을 안 거른 전 존 시간표"*
# 라는, 그 포트가 열지 않은 조회가 문법적으로 가능해진다 — ③ 이 막으려는 것과 **같은
# 방향의 fail-open** 이다. 그래서 끄는 것이 아니라 **판정을 뒤집는다**: 등록된 이름은
# 기본값이 있으면 빨개진다(②-a 가 경계 인자에 쓰는 것과 같은 장치).
#
# NOTE 좁게 유지하라. 여기 이름을 더하는 것은 "그 축은 생략할 수 없다" 는 주장이고, 틀리면
#    호출부가 매번 전량을 넘겨야 하는 슬롯이 된다. 등록 전에 물을 것은 하나다 —
#    **그 인자를 빼고 부른 결과가 뜻을 갖는가.** 갖는다면 그것은 필터이고 `UNSET` 자리다.
_FIND_ALL_REQUIRED_KEYS: dict[str, frozenset[str]] = {
    "app/core/ports/repositories/zone_schedule_repository.py": frozenset({"zone_id"}),
    "app/core/adapters/outbound/persistence/repositories/postgres_zone_schedule_repository.py": (
        frozenset({"zone_id"})
    ),
}

# 2026-08-02: `StoreRepository`·`StoreInvitationRepository` 포트(fc67b84)와 그 구현 전환의
# 어댑터, 그리고 RefreshToken 전환의 포트·어댑터가 함께 들어와 재고가 늘었다. 그중 넷은
# 매장에 안 매달린 슬롯이라 위 `_STORE_UNBOUND_FIND_ALL` 에 경계 이름과 함께 등록돼 있다.
# 2026-08-13: 기기 대장이 포트·어댑터 두 정의를 들여왔다. 그 슬롯은 **인자가 하나도
# 없다** — 매장에 안 매달려 경계가 없고(위 `_STORE_UNBOUND_FIND_ALL` 의 `None` 등록),
# 선택 필터는 점유자가 0이라 안 열었다(포트 docstring). 목록 유즈케이스가 실제로 거르는
# 축을 들고 오면 그때 `UNSET` 기본값으로 연다.
# 2026-08-14: 존이 포트·어댑터 두 정의를 들여왔다. **`_STORE_UNBOUND_FIND_ALL` 에는 안
# 넣는다** — `zones.store_id` 가 실재하고(마이그레이션 `20260814_0001`) 그 슬롯이 매장
# 술어를 실제로 건다. 형제 `devices` 가 그 등록부에 있는 것은 그쪽에 매장 컬럼이 아예
# 없어서지 "새 테이블이라"가 아니다 — 여기 등록하면 존 목록의 경계 검사가 조용히 꺼진다.
# 선택 필터(`status`)는 점유자가 0이라 안 열었다(포트 `find_all` docstring).
# 2026-08-21: 존 시간표가 포트·어댑터 두 정의를 들여왔다. `_STORE_UNBOUND_FIND_ALL` 에는
# 안 넣는다 — 매장 경계가 실재하고(다만 `zone_schedules` 에 그 컬럼이 없어 `zones` 조인으로
# 걸린다) 그 슬롯이 술어를 실제로 건다. `zone_id` 는 필터가 아니라 목록의 주어라
# `_FIND_ALL_REQUIRED_KEYS` 에 등록했다.
# 2026-10-30: 에어컨이 포트·어댑터 두 정의를 들여왔다(18 → 20). 점유자는 저장 워커의 존
# 풀이다. `_STORE_UNBOUND_FIND_ALL` 에는 안 넣는다 — `aircons.store_id` 가 실재하고 경계
# 인자 `store_id` 를 기본값 없이 받는다. 같은 날 기기 대장 `find_all` 이 선택 필터
# `mac_addresses`(기본값 `UNSET`)를 열었다 — 정의 수는 그대로다.
_EXPECTED_FIND_ALL_DEFS = 20


def _find_all_def_violations(paths: list[Path]) -> tuple[list[str], int]:
    """`find_all` 정의를 훑어 위반 목록과 **발견한 정의 수**를 함께 돌려준다.

    수를 같이 돌려주는 이유는 `find_by` 래칫과 같다 — 위반 0 은 "다 맞다"와 "볼 게
    없다" 두 가지 뜻이고, 그 둘을 구별하지 못하면 스캐너가 깨진 날에도 초록이 나온다.
    """
    violations: list[str] = []
    seen = 0
    for path in paths:
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if not (isinstance(node, _INIT_DEF_TYPES) and node.name == _FIND_ALL):
                continue
            seen += 1
            rel = str(path.relative_to(APP_ROOT.parent))
            where = f"{rel}:{node.lineno}"
            store_unbound = rel in _STORE_UNBOUND_FIND_ALL
            args = node.args

            # ① `**kwargs` 금지. 오타가 조용히 "전체 반환"이 된다.
            if args.kwarg is not None:
                violations.append(
                    f"{where}: find_all 이 `**{args.kwarg.arg}` 를 받는다 — 필터 이름 오타가 "
                    "TypeError 없이 통과해 경계 안 전체를 돌려준다. 명시 키워드 인자로 나열하라"
                )
            if args.vararg is not None:
                violations.append(f"{where}: find_all 이 `*{args.vararg.arg}` 를 받는다")

            # `self` 를 뺀 나머지는 전부 키워드 전용이어야 한다 — 위치로 받으면 호출부에서
            # 어느 축인지 안 보이고, 필터를 하나 더 열 때 인자 순서가 뒤집힌다.
            positional = [a.arg for a in args.posonlyargs + args.args if a.arg != "self"]
            if positional:
                violations.append(f"{where}: find_all 의 위치인자 {positional} — 키워드 전용이어야 한다")

            defaults = dict(zip((a.arg for a in args.kwonlyargs), args.kw_defaults or [], strict=True))
            # ② 경계 인자. **어느 이름이 경계인지는 등록부가 정한다** —
            #    `_STORE_UNBOUND_FIND_ALL` 에 없으면 `store_id`, 있으면 거기 적힌 이름
            #    (전역 목록은 `None` = 경계 인자 없음)이다.
            scope_param = _STORE_UNBOUND_FIND_ALL.get(rel, _SCOPE_PARAM)

            # ②-a 등록된 파일에서는 판정이 **뒤집힌다** — `store_id` 가 있으면 빨감.
            #      죽은 경계 인자는 "이 엔티티에 매장 경계가 있다"는 거짓 신호다.
            #      (등록값이 `store_id` 라면 애초에 등록할 이유가 없는 자기모순이라,
            #       그 파일은 여기서든 ②-b 에서든 반드시 빨개진다.)
            if store_unbound and _SCOPE_PARAM in defaults:
                violations.append(
                    f"{where}: find_all 에 `{_SCOPE_PARAM}` 이 있다 — 이 엔티티는 매장 경계에 "
                    "안 매달린다(03 규칙 4). 죽은 경계 인자는 거짓 신호이고, 다음 사람이 그 "
                    "인자에 값을 채우려다 없는 컬럼을 찾는다. 매달리게 됐다면 "
                    "`_STORE_UNBOUND_FIND_ALL` 에서 이 파일을 빼라"
                )

            # ②-b 경계 인자는 반드시 있다(전역 목록만 예외). 등록부에 없는 파일이
            #      `store_id` 를 빼면 여기서 잡힌다.
            if scope_param is not None and scope_param not in defaults:
                violations.append(
                    f"{where}: find_all 에 `{scope_param}` 이 없다 — 경계 인자다. 이 엔티티가 "
                    "정말 매장에 안 매달리면 `_STORE_UNBOUND_FIND_ALL` 에 **진짜 경계 이름**과 "
                    "함께 등록하고 서명하라(전역 목록이면 `None`)"
                )
                continue

            # ②-c 경계는 생략 불가. 기본값을 주면 fail-closed 가 fail-open 으로 뒤집힌다.
            if scope_param is not None and defaults[scope_param] is not None:
                violations.append(
                    f"{where}: find_all 의 `{scope_param}` 에 기본값이 있다 — 경계라서 생략이 "
                    "곧 fail-open 이다(설계문서 규칙 1). 전역은 ANY_STORE 로 **말해야** 한다"
                )

            # ③ 선택 필터의 기본값은 UNSET 하나뿐이다.
            required_keys = _FIND_ALL_REQUIRED_KEYS.get(rel, frozenset())
            for name, default in defaults.items():
                if name == scope_param or name in _PAGINATION_PARAMS:
                    continue
                if name in required_keys:
                    # ③-a 판정이 뒤집힌 자리 — 목록의 주어라 기본값이 있으면 빨감.
                    if default is not None:
                        violations.append(
                            f"{where}: find_all 의 `{name}` 에 기본값이 생겼다 — 이 축은 필터가 "
                            "아니라 목록의 주어다(생략하면 무엇을 돌려줄지가 정의되지 않는다). "
                            "정말 생략 가능해졌다면 `_FIND_ALL_REQUIRED_KEYS` 에서 빼라"
                        )
                    continue
                if default is None:
                    violations.append(
                        f"{where}: find_all 의 선택 필터 `{name}` 에 기본값이 없다 — "
                        "생략이 정상인 필터는 `UNSET` 을 기본값으로 둔다"
                    )
                elif not (isinstance(default, ast.Name) and default.id == "UNSET"):
                    rendered = ast.unparse(default)
                    violations.append(
                        f"{where}: find_all 의 선택 필터 `{name}` 기본값이 `{rendered}` 다 — "
                        "`UNSET`(술어 없음)이어야 한다. 특히 `None` 은 SQL NULL(`IS NULL`)이라 "
                        "뜻이 다르고, 둘을 겸하면 조용히 틀린 결과가 나온다(store_scope.py)"
                    )
    return violations, seen


def test_find_all_filters_default_to_unset_and_the_scope_does_not() -> None:
    """`find_all` 시그니처가 UNSET/None/ANY_STORE 3어휘 규약을 지키는지 (섹션 머리 ①②③)."""
    violations, _ = _find_all_def_violations(_iter_py_files(APP_ROOT))
    assert violations == [], (
        "find_all 슬롯이 필터 어휘 규약을 어긴다 — 셋 다 예외 없이 조용히 틀린 결과를 낸다:\n"
        + "\n".join(violations)
    )


def test_find_all_slot_inventory_is_registered() -> None:
    """검사 대상이 몇 개인지 못박는다 — 0 을 통과로 위장하지 않기 위한 장치.

    ②(경계 인자) 의 판정을 **뒤집고 다른 이름으로 돌리는** 등록부
    (`_STORE_UNBOUND_FIND_ALL`)가 살아 있는지도 여기서 함께 잰다. 그 등록부는 검사 방향과
    검사 대상 이름을 바꾸는 장치라, 실물과 어긋나면 그만큼 ② 가 조용히 꺼진다: 등록된
    파일이 `find_all` 을 안 갖고 있으면(옮겼거나 지웠다) 그 줄은 **다음에 그 파일에 생길
    슬롯의 ② 를 미리 꺼 두는 함정**이 된다.
    """
    paths = _iter_py_files(APP_ROOT)
    _, def_count = _find_all_def_violations(paths)
    assert def_count == _EXPECTED_FIND_ALL_DEFS, (
        f"find_all 슬롯 재고가 달라졌다 — 정의 {def_count}개(등록 {_EXPECTED_FIND_ALL_DEFS}).\n"
        "새로 열었다면 test_find_all_filters_default_to_unset_and_the_scope_does_not 가 "
        "초록인지 확인한 뒤 _EXPECTED_FIND_ALL_DEFS 를 올려라."
    )

    defining = {
        str(path.relative_to(APP_ROOT.parent))
        for path in paths
        if any(
            isinstance(node, _INIT_DEF_TYPES) and node.name == _FIND_ALL
            for node in ast.walk(ast.parse(path.read_text(), filename=str(path)))
        )
    }
    stale = sorted(_STORE_UNBOUND_FIND_ALL.keys() - defining)
    assert stale == [], (
        "`_STORE_UNBOUND_FIND_ALL` 에 죽은 등록이 있다 — 그 파일엔 find_all 정의가 없다. "
        f"등록을 지워라(안 지우면 그 파일에 생길 다음 슬롯의 경계 검사가 미리 꺼진다): {stale}"
    )


# ----------------------------------------------------------------------------
# 경계 인자는 맨 앞이다 — 슬롯 이름을 안 가리고 전수로 잰다
# ----------------------------------------------------------------------------
#
# 2026-08-02 은수 결정으로 경계를 맨 앞 키워드 전용으로 옮겼다(`store_scope.py` 의 "인자
# 순서" 절). 그 순서를 재는 자리가 처음엔 저장소별 계약 파일 셋
# (`test_{aircon,hub,node}_repository_contract.py`)뿐이었는데, **계약 파일이 없는 저장소의
# 슬롯은 그 그물 밖이었다** — `MembershipRepository.update` 가 그랬고, 하필 그 슬롯이 이
# 판의 질문("엔티티에 `member_id` 가 있는데 왜 또 받나")이 나온 자리다.
#
# 그래서 여기서는 **슬롯 이름을 안 가리고** 판정한다: 어떤 슬롯이든 아래 이름을 **기본값
# 없는 키워드 전용**으로 받으면 그것이 경계이고, 경계는 `self` 다음 첫 인자여야 한다.
# 저장소별 계약 파일의 같은 검사는 지우지 않는다 — 그쪽은 타입(`AnyStore` arm 유무)까지
# 재고 여기는 순서만 잰다.
#
# NOTE **기본값이 있으면 경계가 아니다.** `find_all(*, store_id, hub_id=UNSET, …)` 의
#    `hub_id`·`aircon_id` 는 필터라 여기 안 걸린다. 그 구별이 곧 3어휘 규약이다.
# NOTE **위치 인자로 받으면 여기 안 걸린다.** 이 레포에서 "경계" 의 정의가 *키워드 전용 +
#    기본값 없음* 이고(`test_scope_is_keyword_only_and_has_no_default`), 위치 인자인
#    `store_id` 는 그 정의상 경계가 아니다(오늘은 `TelemetryRepository` 의 조회 슬롯 하나).
#    그 자리를 경계로 삼고 싶으면 먼저 키워드 전용으로 옮겨라 — 그러면 여기 걸린다.
# NOTE **저장소 슬롯만 본다.** 경계는 *저장 계층이 무엇을 좁히나* 라는 개념이라, 같은 이름이
#    나와도 도메인 쪽은 뜻이 다르다 — `Membership.grant(*, member_id, store_id, …)` 의 둘은
#    좁히는 술어가 아니라 **그 엔티티를 세우는 데 필요한 값**이고, 순서를 강제할 근거가 없다.
#    사정거리를 넓히려면 그 자리의 "경계" 가 무슨 뜻인지부터 정해야 한다.
_BOUNDARY_PARAMS = ("store_id", "member_id", "aircon_id", "hub_id")
# 저장소 포트와 그 Postgres 어댑터. 조회 포트(`ports/queries/`)는 안 본다 — 그쪽은 아직
# 경계를 키워드 전용으로 옮기지 않았고(위 NOTE ), 옮기는 것은 별건이다.
_BOUNDARY_SCAN_ROOTS = (
    APP_ROOT / "core" / "ports" / "repositories",
    APP_ROOT / "core" / "adapters" / "outbound" / "persistence",
)


def _boundary_scan_files() -> list[Path]:
    ports = _iter_py_files(_BOUNDARY_SCAN_ROOTS[0])
    adapters = [p for p in _iter_py_files(_BOUNDARY_SCAN_ROOTS[1]) if p.name.startswith("postgres_")]
    return sorted(ports + adapters)


def _boundary_first_violations(paths: list[Path]) -> tuple[list[str], int]:
    """경계를 받는 슬롯을 훑어 위반과 **발견 수**를 함께 돌려준다(0 을 통과로 위장하지 않기)."""
    violations: list[str] = []
    seen = 0
    for path in paths:
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, _INIT_DEF_TYPES) or node.name.startswith("_"):
                continue
            args = node.args
            defaults = dict(zip((a.arg for a in args.kwonlyargs), args.kw_defaults or [], strict=True))
            boundaries = [n for n in _BOUNDARY_PARAMS if defaults.get(n, "missing") is None]
            if not boundaries:
                continue
            seen += 1
            where = f"{str(path.relative_to(APP_ROOT.parent))}:{node.lineno}"
            names = [a.arg for a in args.posonlyargs + args.args if a.arg not in ("self", "cls")]
            names += [a.arg for a in args.kwonlyargs]
            if names[0] not in boundaries:
                violations.append(
                    f"{where}: {node.name} 의 경계 {boundaries} 가 맨 앞이 아니다 — {names}. "
                    "경계는 무엇을 좁히는지를 말하므로 먼저 읽혀야 하고, 뒤로 밀리면 그 앞에 "
                    "위치 인자를 둘 수 있게 되어 '전부 키워드 전용' 이 조용히 깨진다"
                )
    return violations, seen


# 오늘 경계를 받는 슬롯 수. 이 수를 고치는 행위가 "새 경계 슬롯을 보고 순서를 확인했다"는
# 서명이다. 어디인지는 이 주석이 아니라 위 스캐너가 안다 — 이름을 여기 나열하면 낡는다.
#
# NOTE **"포트와 어댑터가 짝이라 짝수여야 한다" 는 옛 주장이고, 틀렸다 — 2026-08-03 에 걷었다.**
# 그 근거가 이 스캐너에서 성립하지 않는다: 뿌리 둘이 비대칭이다(위 `_BOUNDARY_SCAN_ROOTS`).
# 포트 쪽은 `ports/repositories/` 만 보는데 어댑터 쪽은 `persistence/postgres_*.py` 를 전부
# 본다. 그래서 **조회 포트(`ports/queries/`)를 구현한 어댑터 슬롯은 짝 없이 혼자 잡힌다** —
# 포트 선언이 스캔 밖이라 짝이 안 들어온다. 오늘 그 자리가
# `PostgresFeedbackQueries.list_recent_event_sources` 이고, 그래서 이 수가 홀수다.
#
# 즉 홀짝은 더 이상 아무것도 안 말해 준다. 홀짝으로 포트↔구현 어긋남(이 판에서 실제로 났던
# `HubRepository.release` 가 포트에서만 걷힌 사고)을 잡고 싶으면, 조회 포트를 스캔 뿌리에
# 넣어 **양쪽을 대칭으로** 만들어야 한다. 그때는 `ports/queries/` 의 경계도 키워드 전용이라야
# 하므로(위 NOTE ) 이 수만 고치는 일이 아니고, 별건이다.
#
# 2026-08-14: 존이 열 자리를 들여왔다 — 포트 다섯(`find`·`find_all`·`update`·`delete`·
# `replace_aircons`)과 그 어댑터 다섯. `create` 는 엔티티를 받아 경계 인자가 없다.
# 조회 갈래(`postgres_zone_queries`)는 경계를 **위치 인자**로 받아 여기 안 걸린다 —
# 위 NOTE 의 "위치 인자로 받으면 여기 안 걸린다" 가 그 자리이고, 조회 포트 전체를 함께
# 옮기는 것은 별건이다(`ports/queries/zone_queries.py` 모듈 docstring).
# 2026-08-17: 43 → 41. 존의 전량 교체 슬롯(`replace_aircons`)이 포트·어댑터 양쪽에서
# 철거됐다 — 경계를 걷은 것이 아니라 슬롯째 사라졌다. 존↔에어컨이 1:N 이라 배정은
# `aircons` 정본(`AirconRepository.update`, 이미 이 재고에 있다)의 UPDATE 한 문장으로 간다.
# 2026-08-21: 41 → 45. 존 시간표가 네 자리를 들여왔다 — 포트 둘(`find_all`·`replace_all`)과
# 그 어댑터 둘. 넷 다 `store_id` 가 맨 앞이다.
# 2026-08-21: 45 → 46. 존 모드 조회 구현(`postgres_zone_mode_queries.find_modes_by_store`)이
# 한 자리를 들여왔다 — **짝 없이 혼자다.** 그 포트는 `ports/queries/` 라 스캔 밖이기
# 때문이고, 위 NOTE 가 말하는 비대칭의 두 번째 점유자다(첫째는
# `PostgresFeedbackQueries.list_recent_event_sources`). 모드 갈래의 정본 포트·어댑터
# (`ZoneOperationModeRepository`·그 구현)는 경계 인자가 없어 여기 안 걸린다 — 존 소유
# 확인을 창구가 지는 형태이고(`FeedbackRepository` 선례), 그 근거는 그 포트 docstring 에 있다.
# 2026-08-21: 46 → 49. 시간표 변경 이력이 세 자리를 들여왔다 — 정본의 `find_by_group`
# (포트·어댑터 둘)과 조회 구현(`postgres_zone_schedule_change_queries.list_changes`) 하나다.
# 같은 포트의 `record`·`find_latest_group` 은 **경계 인자가 없어 여기 안 걸린다.** 셋을 한
# 잣대로 안 맞춘 것이 그 포트의 결정이고 근거는 그 docstring 에 있다 — `find_by_group` 은
# 클라이언트가 준 묶음 id 하나가 유일한 손잡이라 경계가 빠지면 남의 매장 이력을 되돌리는
# 길이 열리고, `find_latest_group` 의 손잡이는 `zone_id` 라 존 소유 확인을 창구가 진다
# (형제 포트 `ZoneOperationModeRepository` 와 같은 자리). 조회 구현은 짝 없이 혼자다 —
# 그 포트가 `ports/queries/` 라 스캔 밖이기 때문이고, 위 NOTE 가 말하는 비대칭의 세 번째
# 점유자다.
# 2026-08-21: 49 → 51. 쾌적도 피드백 정본에 R 슬롯(`find`)이 섰다 — 포트와 어댑터 둘이다.
# 확장 창구가 *"이 승인의 주어인 피드백이 이 매장 것인가"* 를 묻는 자리이고, 그 손잡이가
# 클라이언트가 준 `feedback_id` 하나라 경계가 맨 앞이다. 같은 포트의 `create` 는 저장하는
# 슬롯이라 술어가 없어 여기 안 걸린다.
# 2026-08-24: 51 → 55. 시간표 저장 단위가 존 전량 통짜 교체에서 **전환점 하나**로 바뀌면서
# `replace_all` 이 포트·어댑터 양쪽에서 사라지고 `create`·`update`·`delete` 셋이 섰다 —
# 둘이 빠지고 여섯이 들어와 넷이 늘었다. 여섯 다 `store_id` 가 맨 앞이다. 시간표 표에는
# 그 컬럼이 없어 경계가 `zones` 조인으로 걸리는데, **그 조인이 곧 경계 술어라** 인자가
# 빠지면 남의 매장 존의 전환점을 세우고 고치고 지운다. 어댑터의 `_lock_zone` 은 그 조인을
# 실제로 내는 사설 헬퍼인데 이름이 밑줄로 시작해 스캔 밖이다 — 그 자리를 재는 것은
# `tests/unit/test_zone_schedule_repository_contract.py` 다.
# 2026-09-15: 55 → 56. 매장 단위 시간표 조회 어댑터
# (`PostgresZoneScheduleQueries.find_runs_by_store`)가 섰다. 포트 쪽은 스캔 밖이다 —
# 이 스캐너가 `ports/queries/` 를 아직 안 본다(`ZoneQueries` 모듈 docstring 의 같은 이유).
# 경계가 맨 앞인 것이 여기서도 실해다: 시간표 표에 `store_id` 가 없어(D3) 경계가 `zones`
# 조인으로만 걸리고, 인자가 빠지면 남의 매장 존의 설정값이 화면에 딸려 나간다.
# 2026-09-15: 56 → 57. 구역 실측 시계열 조회 어댑터
# (`PostgresReadingSeriesQueries.find_zone_reading_buckets`)가 섰다. 포트 쪽은 스캔 밖이다 —
# 이 스캐너가 `ports/queries/` 를 아직 안 본다(바로 위 항목과 같은 자리).
# 경계가 맨 앞인 것이 여기서도 실해다: 리딩 표에 매장 컬럼이 없어 경계가 `aircons` 조인으로만
# 걸리고, 인자가 빠지면 남의 매장 구역의 실측이 그래프로 딸려 나간다.
# 2026-09-21: 57 → 65. 허브 화이트리스트 슬롯 넷의 포트·어댑터 짝(+8) —
# `NodeRepository.attach`·`detach`, `HubRepository.record_whitelist_report`
# ·`get_whitelist_report`. 넷 다 `hub_id` 를 첫 키워드 전용 인자로 받는다: `attach` 는
# 그 허브 밑에 배치하는 원자라 `hub_id` 가 무엇을 잠글지 정하고, `detach` 는 그 허브
# 소속인지가 뗄 대상의 전제이며, 관측 칸은 그 허브 것만 쓰고 읽어야 한다 —
# 인자가 빠지면 남의 허브를 잠그거나 떼거나 덮어쓰거나 읽는다. `list_member_macs` 는
# `hub_id` 가 **위치 인자**라 이 스캐너 밖이다(위 NOTE "위치 인자로 받으면 여기 안
# 걸린다").
# 2026-09-22: 65 → 67. 허브 화이트리스트 채번 슬롯 하나의 포트·어댑터 짝(+2) —
# `HubRepository.next_whitelist_revision`. `hub_id` 를 첫 키워드 전용 인자로 받는다 —
# 그 허브의 채번기만 원자적으로 갱신해야 하므로, 인자가 빠지면 남의 허브의 발행 번호를
# 대신 올릴 길이 열린다.
# 2026-10-30: 67 → 69. 에어컨 `find_all` 의 포트·어댑터 짝(+2) — 저장 워커가 묶음 하나의
# 에어컨을 한 번에 읽는다. 묶음이 여러 매장에 걸쳐 `ANY_STORE` 로 부르고, 매장 경계는
# 부르는 쪽이 허브의 매장과 맞대어 건다(포트 docstring).
_EXPECTED_BOUNDARY_SLOTS = 69


def test_the_boundary_argument_comes_first() -> None:
    """경계는 `self` 다음 첫 인자다 — 포트든 어댑터든, 슬롯 이름을 안 가린다.

    근거는 `ports/repositories/store_scope.py` 의 "인자 순서" 절이다. 읽는 순서가 좁히는
    순서와 같아지고, `SELECT … WHERE <경계> AND id = … FOR UPDATE` 의 술어 순서와도 같다.
    """
    violations, seen = _boundary_first_violations(_boundary_scan_files())
    assert violations == [], "\n".join(violations)
    assert seen == _EXPECTED_BOUNDARY_SLOTS, (
        f"경계를 받는 슬롯 재고가 달라졌다 — 발견 {seen}개(등록 {_EXPECTED_BOUNDARY_SLOTS}).\n"
        "늘었다면 그 슬롯의 경계가 맨 앞인지 확인한 뒤 이 수를 올려라. 줄었다면 경계를 "
        "정말 걷은 것이 맞는지 확인하라 — 기본값이 생겨도 여기서 조용히 줄어든다."
    )


# ----------------------------------------------------------------------------
# 엔티티를 받는 생성 슬롯의 `.values()` 키 집합 (래칫)
# ----------------------------------------------------------------------------
#
# 위 `test_insert_names_every_column` 은 슬롯 **이름**이 `create` 인 어댑터만 본다.
# 이름이 `create` 가 아닌 생성 슬롯은 그 사정거리 밖이라, 같은 대조를 **이름을 받아서**
# 한 번 더 한다 — 사정거리 밖을 "위반 0" 으로 접지 않기 위해서다.
#
# NOTE **2026-08-01 로 점유자가 하나 줄었다.** `postgres_feedback_repository` 의 생성 슬롯이
# 배치표 §8 개명으로 `create` 가 되면서 위 C 대조의 사정거리 **안**으로 들어갔고, 그쪽
# 등록부에 `db_owned` 칸이 생겨 같은 "빼는 컬럼" 선언을 그 자리에서 한다. 같은 대조를 두
# 곳에서 하면 한쪽만 고쳐지는 자리가 되므로 여기서 뺐다 — 검사 범위가 준 것이 아니다.
#
# 남은 한 줄은 `issue_manual_control` 이다. 이건 개명 대기가 아니라 **영구 거주자**다 —
# 정본 C 가 아니라 **원자**라 앞으로도 `create` 가 되지 않는다(2026-08-01 에
# `create_dashboard_manual_control_records` 에서 개명했고, 그때 `dashboard` 채널 이름과
# 이미 걷힌 테이블을 가리키던 `records` 를 함께 걷었다).
#
# NOTE 아래 등록부의 슬롯 이름은 **문자열**이라 개명이 자동으로 따라오지 않는다. 개명할 때
# 여기부터 고쳐라. (이름이 어긋나면 `_sole_values_call_keys` 의 `len(defs) == 1` 이 그
# 자리에서 빨개진다 — 조용히 0건이 되지는 않는다. 그 assert 가 이 등록부를 낡은 채로 두지
# 못하게 하는 장치다. 2026-08-01 뮤테이션으로 실증.)
#
# `create` 와 달리 빼는 컬럼이 있다. 그래서 등록부가 "무엇을 왜 뺐는지"를 이름으로 적게
# 한다 — 빼는 이유가 사라지면(예: 그 컬럼을 앱 시계로 옮기면) 이 목록이 먼저 어긋난다.

# 2026-08-02: **비었다.** 마지막 점유자 `issue_manual_control` 이 `create` 로 접히면서
# `_CANON_CRUD_ADAPTERS` 의 C 칸이 그 자리를 받았다(이름 규약 create/update 에 걸리므로
# 그쪽 대조가 먼저 잡는다). 등록부를 지우지 않고 남기는 이유는, 이름 규약 밖에서 엔티티를
# 받아 INSERT 하는 슬롯이 다시 생길 때 갈 곳이 있어야 해서다.
# NOTE **비어 있으면 아래 parametrize 가 0건이라 이 파일이 그만큼 덜 잰다.** "위반 0" 이
#    아니라 "볼 게 없다" 다 — 그 둘을 헷갈리지 마라.
_ENTITY_INSERT_SLOTS: list[tuple[str, str, Table, frozenset[str]]] = []

_ENTITY_INSERT_IDS = [f"{module}.{method}" for module, method, _table, _omitted in _ENTITY_INSERT_SLOTS]


@pytest.mark.parametrize(
    ("module_stem", "method", "table", "omitted"), _ENTITY_INSERT_SLOTS, ids=_ENTITY_INSERT_IDS
)
def test_entity_insert_names_every_column_but_the_declared_omissions(
    module_stem, method, table, omitted
) -> None:
    """생성 슬롯 `.values(...)` 키 집합 == 저장 컬럼 집합 − 선언된 제외 목록.

    네 방향으로 빨개진다:
    - 마이그레이션이 컬럼을 더했는데 `.values()` 가 안 늘었다 → 엔티티 값이 조용히 버려진다.
    - `.values()` 에 제외 선언된 키를 더했다 → DB 시계 자리를 앱 시계로 덮는 변경이다.
      (그 두 컬럼은 실 DB 테스트도 함께 잰다 — `test_seam_repositories_db` ·
      `test_dashboard_command_expiry_db` 의 clock 그물.)
    - 제외 선언에 실제 컬럼이 아닌 이름을 적었다 → 낡은 선언.
    - **DB 가 정할 수 없는 컬럼을 제외로 선언했다** → 빼면 INSERT 가 NOT NULL 로 터진다.
      2026-08-01 합류 검수까지 이 방향만 없었다. 그래서 `server_default` 를 걷는
      마이그레이션 드리프트를 "일부러 뺐다"로 위장하는 편집이 전건 초록으로 통과했고,
      같은 판이 `_ATOMIC_CREATE_SLOTS`·`_CANON_CRUD_ADAPTERS` 여섯째 칸에는 넣어 둔
      가드가 여기만 빠져 있었다. `_db_can_decide` 로 같은 검사를 건다.
    """
    columns = set(table.columns.keys())
    stale = sorted(omitted - columns)
    assert stale == [], f"{module_stem}.{method}: 제외 선언에 그런 컬럼이 없다(낡은 선언): {stale}"

    ungrounded = sorted(name for name in omitted if not _db_can_decide(table, name))
    assert ungrounded == [], (
        f"{module_stem}.{method}: 제외로 선언됐지만 NOT NULL 이고 `server_default`·IDENTITY 도 "
        f"없다 — 빼면 INSERT 가 터진다. 일부러 뺀 것이 아니라 진짜 드리프트다: {ungrounded}"
    )

    expected = columns - omitted
    actual = _sole_values_call_keys(module_stem, method)
    assert actual == expected, (
        f"{module_stem}.{method} 의 `.values(...)` 가 저장 컬럼과 어긋난다\n"
        f"컬럼인데 `.values()` 에 없음(엔티티 값이 버려진다 — 제외라면 등록부에 이유와 함께 적어라): "
        f"{sorted(expected - actual)}\n"
        f"`.values()` 에만 있음(그런 컬럼이 없거나, 제외로 선언해 둔 것을 다시 넣었다): "
        f"{sorted(actual - expected)}"
    )


# ----------------------------------------------------------------------------
# 원자 생성 슬롯의 `.values(...)` 대조 (정본 C 슬롯이 **아닌** 자리)
# ----------------------------------------------------------------------------
#
# **왜 등록부를 하나 더 두나.** 위 `_CANON_CRUD_ADAPTERS` 의 슬롯 칸(넷째)에 안 적힌
# 이름은 그쪽 `.values()` 대조 두 테스트의 **검사 범위 밖**이다 — 예컨대
# `postgres_work_order_repository` 의 칸은 `frozenset({"update"})` 라 U 만 재고, 그 파일의
# 생성 경로인 원자 `schedule`(구 `create_work_order`)은 안 본다.
# 2026-08-01 에 그 `schedule` 이 엔티티를 받게 되면서 그 안의
# `insert(WorkOrderRow).values(...)` 가 "엔티티의 어느 필드가 실제로 저장되는가"라는 계약을
# 지게 됐는데, 그 계약을 재는 것이 아무것도 없었다. 그러면 초록의 뜻이 둘로 갈린다 —
# **"위반 0"과 "검사기가 안 봄"은 다르다.** 여기가 후자를 전자로 바꾸는 자리다.
# (2026-08-02: 그 칸이 `frozenset()` 에서 `{"update"}` 로 바뀌었다 — ops 갈래가 원자 `close`
#  를 해체해 정본 U 로 내렸다. C 는 여전히 안 열려 있어 이 등록부가 필요하다.)
#
# 정본 C 래칫(`test_insert_names_every_column`)을 그대로 재사용할 수 없다. 그쪽 등식은
# `.values()` 키 == **컬럼 전부**인데(엔티티가 `id`·시각까지 들고 오는 어댑터 기준),
# 이 자리는 네 컬럼을 **일부러** 안 넣는다:
#   · `created_at`/`updated_at` — `server_default now()`(DB 시계). clock 규약 §6 판정 (b):
#     목록이 `order_by(scheduled_date asc, created_at asc)` 로 정렬한다. 엔티티가 값을
#     들고 오지만 **저장을 지시하지 않는** 자리다(어댑터 주석 · `WorkOrder` docstring).
#   · `completed_at`/`canceled_at` — 닫는 시각. 태어날 때 NULL 이고, 정본 U(`update`)의
#     `_stamp` 가 "엔티티가 채웠나" 만 읽어 `func.now()` 로 옮긴다(§6 판정 (c)).
#     2026-08-02 전에는 그 일을 원자 `close` 가 했다 — 그 원자는 지금 없다.
# 그래서 "일부러 뺀 컬럼"을 이름으로 선언하게 하고, 선언 자체도 스키마에 맞대 검사한다
# (등록부 다섯 번째 칸의 파생 필드 검사와 같은 형태).
#
# 이 래칫이 잡는 것: 마이그레이션이 컬럼을 더했는데 `.values()` 가 안 따라와 **엔티티가
# 들고 온 값이 조용히 버려지는** 드리프트. 그리고 반대 방향 — 시각 컬럼을 `.values()` 에
# 이어 앱 시계와 DB 시계가 한 정렬 키에 섞이는 것(그쪽은 실 DB 쪽
# `test_w16_entity_supplies_the_row_but_not_the_timestamps` 도 함께 잡는다).
#
# **2026-08-01 로 `postgres_telemetry_repository.issue` 가 들어왔다**(배치표 §8 원자,
# 구 `save_command_log`). 그 슬롯은 스윕 UPDATE + INSERT **두 문장**이라 위
# `_sole_values_call_keys` 의 "유일한 `.values()`" 전제를 그대로 못 쓴다 — 그래서
# `statement="insert"` 로 좁혀 읽는다. 문장을 나누는 것이 금지된 자리라(2026-07-04 발행
# 전멸) 슬롯을 한 문장으로 만들어 맞추는 것은 답이 아니고, 읽는 쪽이 좁히는 것이 맞다.
#
# NOTE **같은 판의 원자 `settle` 은 여기 없다 — 올릴 등록부가 없어서다.** 그 슬롯은
# 조건부 UPDATE 로 두 컬럼(`status`·`acked_at`)만 찍는 CAS 라, "전 컬럼을 쓴다"는 주장을
# 애초에 하지 않는다(정본 U 의 통짜 UPDATE 와 다르다). 컬럼이 하나 늘어도 `settle` 이
# 값을 버리는 일이 없으므로 이 래칫이 잴 대상이 아니다. 그 슬롯의 계약(0행 무음 ·
# `acked_at` 앱 시계)은 실 DB 쪽 `test_report_pipeline_db` 가 잰다 —
# **"검사기가 안 봄"이 아니라 "다른 검사기가 본다"** 이고, 둘을 구별해 적는다.
#
#   (모듈 stem, 메서드 이름, 저장 테이블, **일부러 안 넣어 DB 가 정하는 컬럼**)
_ATOMIC_CREATE_SLOTS: list[tuple[str, str, Table, frozenset[str]]] = [
    (
        "postgres_work_order_repository",
        "schedule",
        WorkOrderRow.__table__,
        frozenset({"created_at", "updated_at", "completed_at", "canceled_at"}),
    ),
    # NOTE 2026-08-02 로 `postgres_refresh_token_repository._insert_refresh_token` 줄이 여기서
    # 빠졌다 — **검사가 사라진 게 아니라 옮겨갔다.** 그 헬퍼는 원자 `issue`/`rotate` 가
    # 각각 "선행 행 폐기 UPDATE" 의 `.values()` 를 갖고 있어 `_sole_values_call_keys` 의
    # 전제("슬롯 하나 = `.values()` 하나")가 깨지는 것을 피하려고 INSERT 만 떼어 둔
    # 자리였다. 그 두 원자가 정본 슬롯으로 접히면서 폐기가 엔티티 전이(U 슬롯)로 가고
    # INSERT 문장 하나만 남아 `create` 가 됐다 — 이제 위 `_CANON_CRUD_ADAPTERS` 의
    # `postgres_refresh_token_repository` 줄이 `{"create", "update"}` 로 잰다.
    (
        "postgres_telemetry_repository",
        "issue",
        CommandLogRow.__table__,
        # `id` — `runtime.command_logs.id` 는 **IDENTITY** 다(마이그레이션
        #   20260606_0002 의 `sa.Identity()`, 실측 `information_schema.columns
        #   .is_identity = 'YES'`). 엔티티(`CommandLog.id`)가 `Optional[int] = None`
        #   인 것도 같은 이유다 — 채번 전에도 같은 타입으로 명령을 표현한다.
        # `acked_at` — 갓 발급된 pending 엔 없는 값이다. `settle` 이 ACK 를 받아 찍는다.
        frozenset({"id", "acked_at"}),
    ),
    (
        # 정본 C `create` 의 **두 번째** INSERT — 신규 매장의 기본 제어정책.
        # 같은 메서드·같은 트랜잭션이고, 잴 수 있게 메서드로 떼어 놓은 자리다
        # (`.values()` 대조가 "한 메서드 안의 유일한 `.values()`" 를 전제한다).
        # 이 줄이 2026-08-01 합류 뒤에야 생긴 이유: 이 문장이 `control_policies.insert()`
        # (**메서드 철자**)라 `_statement_head` 가 문장 종류를 못 읽어 `statement="insert"`
        # 필터에서 통째로 떨어졌다. `_STATEMENT_METHODS` 가 그 철자를 보게 되면서
        # 등록 가능해졌다.
        "postgres_store_repository",
        "_insert_default_control_policy",
        ControlPolicyRow.__table__,
        # `created_at`/`updated_at` — `server_default now()`(DB 시계). 이 자리가 DB 시계로
        # 남은 근거와 그 대가(`control_policies.updated_at` 이 한 컬럼에 두 시계를 담는다)는
        # clock 규약 §6 의 `control_policies.updated_at` 문단에 있다. 쓰기 목록은
        # `test_clock_injection_convention.py` 의 `_TIMESTAMP_WRITERS["control_policies"]`.
        frozenset({"created_at", "updated_at"}),
    ),
    (
        # 회원이 생기는 **운영** 경로("유일한"이 아니다 — dev_seed·seed-live.sh 가 반증한다,
        # 세는 명령은 `member_repository.py` C 항목). `id`·시각 둘까지 엔티티가 들고 오므로
        # 빼는 컬럼이 없다 — `members.created_at/updated_at` 은 이미 앱 시계다(clock 규약 §5).
        "postgres_member_repository",
        "claim",
        MemberRow.__table__,
        frozenset(),
    ),
    # NOTE 2026-08-02 로 `membership_helpers.insert_membership` 줄이 여기서 빠졌다 —
    # **검사가 사라진 게 아니라 잴 대상이 사라졌다.** 그 헬퍼를 부르던 원자 셋
    # (`MembershipRepository.grant`·`transfer_owner` · `StoreInvitationRepository.redeem`)이
    # 같은 판에서 정본 슬롯으로 접히며 호출부가 0이 됐고, 함수도 함께 지웠다(`_TIMESTAMP_WRITERS`
    # 의 `dead` 범주로 옮기지 않은 이유는 이 레포의 선례가 삭제이기 때문이다 —
    # `PostgresAdminMemberRepository._insert` 가 2026-08-01 에 같은 방식으로 사라졌고,
    # `ports/repositories/aircon_repository.py` 가 "점유자 없는 슬롯을 선언하지 않는다" 로
    # 그 규율을 적고 있다). `memberships` INSERT 는 이제 위 `_CANON_CRUD_ADAPTERS` 의
    # `postgres_membership_repository` C 칸이 잰다.
]

# ─────────────────────────────────────────────────────────────────────────────
# 등록 못 한 슬롯과 그 이유 — "위반 0" 과 "검사기가 안 봄" 은 다르다
# ─────────────────────────────────────────────────────────────────────────────
# 이 파일의 등록부 셋(`_CANON_CRUD_ADAPTERS` · `_ENTITY_INSERT_SLOTS` ·
# `_ATOMIC_CREATE_SLOTS`)은 전부 같은 등식을 잰다: **`.values()` 키 집합 == 컬럼 전부
# − 선언한 예외.** 그래서 "전 컬럼을 쓰는 문장"만 들어올 수 있다.
#
# **`postgres_control_policy_repository.retune` 은 셋 어디에도 없다.** 못 올린다:
#   · `_CANON_CRUD_ADAPTERS` — 정본 6슬롯(create/update)이 아니라 **원자**다. 이름도
#     `retune` 이고, 무엇보다 그 등록부의 `.values()` 대조가 전 컬럼을 요구한다.
#   · `_ENTITY_INSERT_SLOTS` / `_ATOMIC_CREATE_SLOTS` — 둘 다 **INSERT** 용이다.
#     `retune` 은 UPDATE 다.
#   · 근본 이유: `retune` 은 **일부러 부분 UPDATE** 다. 온도 셋
#     (`min_target_temp`·`max_target_temp`·`default_target_temp`)과 `updated_at` 만 SET 하고
#     `mode`·`status`·`business_hours_only`·`parameters` 등은 **건드리면 안 된다.** U 의
#     통짜 UPDATE 는 "잠근 행을 저장값 그대로 복원했다"가 전제인데, 이 자리는 복원을
#     안 한다(락 없는 조건부 CAS — 그 이유는 포트 docstring 의 근거 ①). 전 컬럼 등식을
#     들이대면 **없는 위반을 만들어내는** 검사가 된다.
#
# 그래서 `retune` 의 `.values()` 는 등록부가 아니라 **행동 테스트가** 잰다:
#   · `tests/unit/test_postgres_repo_temperature_range.py::test_retune_updates_policy_with_default_clamp`
#     — SET 대상 컬럼 · 클램프 수식 · WHERE 안의 술어 셋 · `updated_at` 이 앱 시계라는 것.
#   · `tests/integration/test_postgres_repo_temperature_range_db.py` 의 클램프 3건 —
#     실 DB 에서 같은 등식.
# NOTE 이건 래칫이 아니다. 컬럼을 하나 **빼도** 위 테스트가 그 컬럼을 보고 있지 않으면
# 초록이다(래칫만이 "안 한 것"을 잡는다). `control_policies` 에 마이그레이션이 컬럼을
# 더할 때 `retune` 이 그것을 SET 해야 하는지는 **사람이 판단**해야 한다.
#
# NOTE **이 절이 비어 보이는 것을 "밖에 아무것도 없다"로 읽지 마라.** 이 절은 사람이 손으로
# 적는 목록이고, 여기 안 적힌 채 등록부에도 없는 슬롯이 실제로 있었다 —
# `postgres_store_repository._insert_default_control_policy` 는 `retune` 과 같은 판이
# 만들었는데 이 절도 등록부도 언급하지 않았고, 원인은 판단이 아니라 **검출기 사각지대**
# (메서드 철자)였다. 지금은 `_ATOMIC_CREATE_SLOTS` 에 있다. 등록부 밖의 `.values()` 를
# 기계로 훑는 검사기는 이 파일에 없다.
#
# **`postgres_zone_schedule_repository.create` 도 셋 어디에도 없다.** 2026-08-24 에 저장
# 단위가 전환점 하나로 바뀌기 전까지 이 자리에 있던 것은 `replace_all` 이었고, 그때 못
# 올린 이유는 다건 INSERT(`.values([{...}, {...}])`)라 등록부의 독법이 키를 0개로 읽는다는
# 것이었다. 지금 `create` 는 키워드 `.values(...)` 라 그 이유는 사라졌지만, **남은 이유가
# 있다**: 이 슬롯은 자기 표에 INSERT 하기 **전에** `zones` 를 잠그는 SELECT 를 내고, 그
# 문장이 없으면 경계가 통째로 열린다 — 등록부는 `.values()` 키 집합만 보므로 그 앞 문장이
# 사라진 것을 못 본다. 등록해 두면 *"이 슬롯은 재고 있다"* 는 거짓 안심이 생긴다.
# 그리고 등식 자체도 여전히 안 맞는다 — `updated_at` 은 `server_default now()` 로 두고
# 엔티티에 그 필드가 없다.
# 그래서 그 `.values()` 는 등록부가 아니라 **계약 테스트가** 잰다:
#   · `tests/unit/test_zone_schedule_repository_contract.py` — 세 슬롯이 내는 문장의
#     순서·종류, 존 락이 먼저라는 것, 저장 좌표의 존 축이 엔티티가 아니라 인자에서 온다는
#     것, `updated_at` 이 INSERT 에 없다는 것.
#   · `tests/integration/test_postgres_zone_schedule_repository_db.py` — 실 DB 왕복.
# NOTE 이것도 래칫이 아니다. `zone_schedules` 에 컬럼이 하나 늘 때 `create` 가 그것을
# 적어야 하는지는 **사람이 판단**해야 한다.
#
# **`postgres_zone_schedule_change_repository.record` 도 셋 어디에도 없다.** 못 올리는
# 이유가 위 `replace_all` 과 같다 — 묶음 하나를 문장 하나로 내는 다건 INSERT 라
# `.values([{...}, {...}])` 이고, 세 등록부의 독법(`_sole_values_call_keys` 가 AST 의
# `keywords` 를 읽는다)으로는 키가 0개다. 그리고 등식 자체도 안 맞는다 — `created_at` 을
# 일부러 안 싣는다(`server_default now()` 로 한 묶음의 행이 같은 시각을 갖게 한다. 그
# 성질 위에 "마지막 묶음" 판정과 추적 목록의 정렬이 선다).
# 그래서 그 `.values()` 는 등록부가 아니라 **계약 테스트가** 잰다:
#   · `tests/unit/test_zone_schedule_change_repository_contract.py` — 묶음이 INSERT
#     하나로 나간다는 것, `created_at` 이 그 문장에 없다는 것, 빈 목록이 문장을 안 낸다는 것.
#   · `tests/integration/test_postgres_zone_schedule_change_repository_db.py` — 실 DB 왕복.
# NOTE 이것도 래칫이 아니다. `zone_schedule_changes` 에 컬럼이 하나 늘 때 `record` 가
# 그것을 적어야 하는지는 **사람이 판단**해야 한다.

_ATOMIC_CREATE_IDS = [f"{stem}.{method}" for stem, method, _table, _db_owned in _ATOMIC_CREATE_SLOTS]


@pytest.mark.parametrize(
    ("module_stem", "method", "table", "db_owned"), _ATOMIC_CREATE_SLOTS, ids=_ATOMIC_CREATE_IDS
)
def test_atomic_create_names_every_column_but_the_db_owned_ones(module_stem, method, table, db_owned) -> None:
    """원자 생성 슬롯 `insert(...).values(...)` 키 집합 == 저장 컬럼 집합 − 선언된 DB 소유 컬럼.

    `db_owned` 칸은 두 방향으로 함께 검사한다 — 아무 이름이나 적어 진짜 드리프트를
    "일부러 뺐다"로 위장할 수 없어야 한다:
    ① 그 테이블에 없는 컬럼 이름이면(낡은 선언) 빨개진다.
    ② **DB 가 실제로 정할 수 있는 컬럼이 아니면**(NULL 도 못 되고 `server_default` 도
       IDENTITY 도 아니다) 빨개진다. 그런 컬럼을 빼면 INSERT 자체가 터지므로
       "일부러 뺐다"가 성립하지 않는다.

    NOTE `statement="insert"` 로 좁혀 읽는다. 원자 슬롯은 태생적으로 문장이 여럿이라
    (`issue` 의 스윕 UPDATE + INSERT — 나누면 2026-07-04 발행 전멸이 재현된다)
    "유일한 `.values()`" 전제를 그대로 쓸 수 없다. 좁힌 뒤에도 INSERT 가 둘 이상이면
    여전히 빨개진다.
    """
    columns = set(table.columns.keys())

    stale = sorted(db_owned - columns)
    assert stale == [], f"{module_stem}.{method}: DB 소유로 선언됐는데 그런 컬럼이 없다(낡은 선언): {stale}"

    ungrounded = sorted(name for name in db_owned if not _db_can_decide(table, name))
    assert ungrounded == [], (
        f"{module_stem}.{method}: DB 소유로 선언됐지만 NOT NULL 이고 `server_default`·IDENTITY 도 "
        f"없다 — 빼면 INSERT 가 터진다. 일부러 뺀 것이 아니라 진짜 드리프트다: {ungrounded}"
    )

    expected = columns - db_owned
    actual = _sole_values_call_keys(module_stem, method, statement="insert")
    assert actual == expected, (
        f"{module_stem}.{method} 의 `.values(...)` 가 저장 컬럼과 어긋난다\n"
        f"컬럼인데 `.values()` 에 없음(엔티티 값이 조용히 버려진다 — DB 소유 선언도 없다): "
        f"{sorted(expected - actual)}\n"
        f"`.values()` 에만 있음(그런 컬럼이 없다): {sorted(actual - expected)}"
    )


# ----------------------------------------------------------------------------
# 컬럼 **값**의 정본 — 키 집합 래칫이 원리적으로 못 보는 자리
# ----------------------------------------------------------------------------
#
# 위 래칫 셋은 전부 `.values()` 의 **키 집합**을 스키마와 맞댄다. 그래서 "어떤 값을 쓰나"는
# 어느 것도 안 본다. 2026-08-01 합류가 그 사각지대에 두 자리를 새로 만들었다:
#
#   ① `stores.schedule` 의 기본값 — 구 `create_store` 는 이 칸을 `.values()` 에 안 넣어
#      DB `server_default` 를 받았는데, 정본 C `create`(구 `provision`)는 `StoreSchedule()` 을 직접 쓴다.
#      신규 매장 schedule 의 정본이 DB 리터럴에서 도메인 모델로 옮겨졌고, 앱을 안 거치는
#      생성 경로(dev 시드 · 라이브 시드 셸 · 백필)는 여전히 DB 리터럴을 받는다.
#      두 값이 갈리면 같은 테이블에 기본값이 둘 산다.
#   ② `stores.business_hours` 의 **NULL 표현** — 위와 같은 이유로 `create` 와 정본 U 가
#      이 칸을 `.values()` 에 적게 되면서, 파이썬 `None` 이 SQL NULL 이 아니라 JSONB
#      `null` 리터럴로 나가기 시작했다. 응답 계약은 그대로라(psycopg 가 JSON null 을
#      `None` 으로 돌려준다) wire 스냅샷도 조회 테스트도 안 움직인다 —
#      `where business_hours is null` 로 세는 사람만 틀린 답을 받는다.
#
# 둘 다 **값을 직접 맞대야** 잡힌다. 아래 둘이 그 자리다.


def _sql_string_literal_body(text_literal: str) -> str:
    """`'{...}'::jsonb` 형태의 SQL 리터럴에서 문자열 본문만 꺼낸다.

    캐스트 접미사와 바깥 홑따옴표만 벗긴다. 모양이 다르면 조용히 원문을 돌려주지 않고
    그 자리에서 터진다 — 못 읽은 것을 "값이 다르다"로도 "같다"로도 접으면 안 된다.
    """
    body = text_literal.strip()
    suffix = "::jsonb"
    assert body.endswith(suffix), f"`::jsonb` 캐스트로 끝나지 않는다: {body[:60]!r}"
    body = body[: -len(suffix)].strip()
    assert len(body) >= 2 and body[0] == "'" and body[-1] == "'", (
        f"홑따옴표로 감싼 SQL 문자열 리터럴이 아니다: {body[:60]!r}"
    )
    return body[1:-1]


def _migration_schedule_default() -> str:
    """손작성 마이그레이션 20260703_0001 의 `_SCHEDULE_DEFAULT` 문자열.

    import 하지 않고 AST 로 읽는다(alembic 런타임에 안 기댄다). 파일이나 심볼 이름이
    바뀌면 여기서 터진다 — 조용히 건너뛰지 않는다.
    """
    path = REPO_ROOT / "migrations" / "versions" / "20260703_0001_add_store_schedule_control_overrides.py"
    assert path.is_file(), f"마이그레이션 파일을 못 찾았다: {path}"
    tree = ast.parse(path.read_text(), filename=str(path))
    values = [
        node.value.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Assign)
        and len(node.targets) == 1
        and isinstance(node.targets[0], ast.Name)
        and node.targets[0].id == "_SCHEDULE_DEFAULT"
        and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
    ]
    assert len(values) == 1, f"{path.name} 의 `_SCHEDULE_DEFAULT` 선언이 {len(values)}개다"
    return values[0]


def test_store_schedule_default_is_one_value_in_three_places() -> None:
    """신규 매장 `stores.schedule` 기본값이 도메인 · ORM · 마이그레이션에서 **같은 값**이다.

    **정본은 도메인(`StoreSchedule()`)이다.** 정본 C `create` 가 그 값을 `.values()` 로
    직접 쓰므로, 대시보드로 태어나는 매장의 schedule 을 정하는 것은 도메인 모델의 필드
    기본값이다(`TemperatureSchedule.default_c` 등). ORM `_STORE_SCHEDULE_SERVER_DEFAULT`
    와 마이그레이션 DDL 리터럴은 그 값을 **미러링**하는 백스톱이고, 앱을 안 거치는
    쓰기(dev 시드 · `scripts/seed-live.sh` · 백필)가 그쪽을 받는다.

    **왜 값을 맞대는가.** 컬럼 드리프트 래칫 셋은 `.values()` 의 키 집합만 잰다 — 도메인
    기본값을 24.0 → 25.0 으로 바꾸면 키는 그대로라 전건이 초록이다. 그러면 대시보드로
    태어난 매장만 새 값을 받고 다른 생성 경로는 옛 값을 받아, 같은 컬럼에 기본값이 둘
    산다. 이 등식이 그 갈림을 그 자리에서 빨갛게 만든다(2026-08-01 뮤테이션으로 실증).

    NOTE 재는 것은 **세 리터럴의 값이 같은가**이지, 그 값이 옳은가가 아니다. 셋을 함께
    바꾸면 초록이고, 그때 바꿔도 되는지는 사람이 판단한다.
    """
    domain_default = json.loads(StoreSchedule().model_dump_json())
    orm_default = json.loads(_sql_string_literal_body(_STORE_SCHEDULE_SERVER_DEFAULT))
    migration_default = json.loads(_migration_schedule_default())

    assert orm_default == domain_default, (
        "ORM `_STORE_SCHEDULE_SERVER_DEFAULT` 가 도메인 기본값과 다르다 — 앱을 거친 생성"
        "(`create`)과 안 거친 생성(dev 시드·seed-live.sh·백필)이 서로 다른 schedule 을"
        f" 받는다.\n  도메인: {domain_default}\n  ORM   : {orm_default}"
    )
    assert migration_default == domain_default, (
        "마이그레이션 20260703_0001 의 DDL 기본값이 도메인 기본값과 다르다 — 실 DB 의 "
        "`server_default` 는 이 리터럴로 만들어졌으므로, ORM 만 고치면 스키마는 안 따라온다."
        f"\n  도메인      : {domain_default}\n  마이그레이션: {migration_default}"
    )


# JSONB 컬럼의 파이썬 `None` 표현 선언. `True` = SQL NULL, `False` = JSONB `null` 리터럴.
# `.values()` 에 그 칸을 적는 슬롯이 하나라도 있으면 이 선택이 곧 저장되는 표현이 되고,
# `where <col> is null` 로 세는 SQL 이 그 행을 보는지가 여기서 갈린다.
# NOT NULL 컬럼에는 `None` 이 안 들어오므로 선택이 동작에 안 닿는다 — 그래도 적는다.
# 등록을 강제하는 것이 목적이라(새 JSONB 컬럼이 선언 없이 들어오면 아래 테스트가
# 빨개진다) 빈칸을 남기지 않는다.
_NULLABLE_JSONB_NULL_SPELLING: dict[str, bool] = {
    # 2026-08-01: `create`(구 `provision`)와 `update`(정본 U)가 이 칸을 `.values()` 에 적기
    # 시작하면서 필요해졌다. 포트 계약(`ports/contracts/store.py`)이 "None 은 영업시간
    # 미설정" 을 값으로 못박고, 로드맵의 `business_hours ↔ stores.schedule.operating`
    # 통일 마이그레이션이 그 술어(`is null`)로 대상을 고른다.
    "stores.business_hours": True,
    # NOT NULL — `Store.schedule` 이 항상 값을 들고 온다.
    "stores.schedule": False,
    # NOT NULL — 명령 payload 는 항상 dict 다.
    "device_commands.payload": False,
    # nullable 이지만 `None` 을 쓰는 슬롯이 오늘 없다 —
    # `_insert_default_control_policy` 는 dict 리터럴을 넣고 `retune` 은 이 칸을 안 SET 한다.
    "control_policies.parameters": False,
    # NOTE nullable 이고 `None` 이 실제로 들어온다(`SensorReading.record` 가 빈 dict → None).
    # 즉 이 컬럼에는 JSONB `null` 리터럴 행이 실재한다 — `where extra is null` 은 그 행을
    # 안 센다. **2026-08-01 합류가 만든 자리가 아니라 그 전부터 양쪽 트리에 있던 표현이라
    # 그대로 둔다**(바꾸면 기존 행과 새 행의 표현이 갈린다). 바꾸려면 백필이 함께 간다.
    "sensor_readings.extra": False,
    # S3 — `RULE` 이 아닌 행은 `rule` 이 없다(nullable). `CHECK(ck_zone_schedules_kind_value)`
    # 가 `rule IS NULL` 을 `SETPOINT`·`OFF` 짝 조건으로 재는데, `None` 이 `'null'::jsonb`
    # 로 나가면 `rule IS NULL` 이 **거짓**이 된다(칼럼에 SQL NULL 이 아니라 JSON null 값이
    # 들었으므로) — 그러면 `SETPOINT`·`OFF` 행이 그 CHECK 자체를 통과하지 못해 저장이
    # 거절된다(무번역 500). `kind='RULE'` 행이 `rule` 없이 저장되는 것이 아니라, `RULE`
    # 이 아닌 정상 행이 막히는 쪽이 1차 피해다.
    "zone_schedules.rule": True,
}


def test_jsonb_null_spelling_is_declared_for_every_jsonb_column() -> None:
    """JSONB 컬럼마다 파이썬 `None` 의 저장 표현이 **선언돼 있고 실물과 같다**.

    **왜 래칫이 필요한가.** 이 선택은 `.values()` 키 집합에도, wire 응답에도, 조회
    테스트에도 안 나타난다 — psycopg 가 JSONB `null` 을 파이썬 `None` 으로 돌려주므로
    라우터 가드도 스냅샷도 그대로다. 갈림이 드러나는 곳은 SQL 술어(`is null`) 쪽이고,
    그래서 `none_as_null` 을 양방향으로 뒤집어도 전건이 초록이었다(2026-08-01 실측).

    두 방향으로 빨개진다:
    - JSONB 컬럼이 새로 생겼는데 선언이 없다 → 표현을 **고르는 행위**를 강제한다.
    - 선언과 실물 `none_as_null` 이 다르다 → 한쪽만 고친 편집.

    NOTE 재는 것은 선언과 ORM 실물의 일치뿐이다. **이미 저장된 행의 표현은 안 본다** —
    선언을 뒤집으면 그 뒤에 쓰인 행만 바뀌고 옛 행은 남는다(백필은 사람 몫이다).
    """
    actual = {
        f"{table.name}.{column.name}": bool(column.type.none_as_null)
        for table in _orm_metadata().sorted_tables
        for column in table.columns
        if isinstance(column.type, JSONB)
    }
    assert actual == _NULLABLE_JSONB_NULL_SPELLING, (
        "JSONB 컬럼의 NULL 표현 선언이 실물과 어긋난다 — `None` 이 SQL NULL 로 나가는지 "
        "JSONB `null` 리터럴로 나가는지가 `is null` 술어의 답을 가른다.\n"
        f"  선언: {dict(sorted(_NULLABLE_JSONB_NULL_SPELLING.items()))}\n"
        f"  실물: {dict(sorted(actual.items()))}"
    )
