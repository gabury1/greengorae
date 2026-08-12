"""저장소·도메인은 채널 카탈로그를 모른다 — import 경계 래칫 (D-소유이전).

목적: `app.core.domain`·`app.core.adapters.outbound.persistence`가 채널 전용 에러코드
카탈로그(`DashboardErrorCode`·`MobileErrorCode`)를 import하지 못하게 막는다. 저장소·
도메인이 채널 이름이 붙은 카탈로그를 던지면 안쪽이 바깥 채널(HTTP 라우팅)의 어휘를 아는
셈이 되어, 구조적 결합이 이름만 회수하고 실제로는 그대로 남는다 — 이 래칫이 그 결합을
계약으로 강제한다.

왜 `lint-imports`(import-linter)가 아니라 AST 테스트인가: `app.common.error`가 모든
카탈로그(`AuthErrorCode`~`StoreErrorCode`)를 배럴로 재-export하므로, import-linter의
`forbidden` 계약은 모듈 그래프 단위로만 판단한다 — 기본(간접 import 포함) 모드로 걸면
`MemberErrorCode` 하나만 쓰는 파일도 배럴을 거쳐 `dashboard_error_code`에 닿는다는 이유로
전부 위반(실측: 8 kept 0 broken이 아니라 광범위 위반)이 나고, `allow_indirect_imports`
직접-import 전용 모드로 걸면 실제 코드가 쓰는 `from app.common.error import
DashboardErrorCode` 형태(배럴 경유)를 못 잡아 계약이 통과된 채로 방치된다(실측: 도메인
서비스에 `DashboardErrorCode`를 배럴로 import시켜도 8 kept 0 broken — 막는 척만 하는
계약이 됐을 것이다). import-linter는 "이 모듈이 저 모듈을 아는가"만 보고 "배럴에서 어느
이름을 꺼내 쓰는가"는 못 보므로, 이름 단위로 봐야 하는 이 규칙에는 구조적으로 안 맞는다.
AST로 실제 import된 심볼 이름을 직접 보면 배럴 경유 여부와 무관하게 잡을 수 있다.
"""

from __future__ import annotations

import ast
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[2] / "app"
SOURCE_ROOTS = [
    APP_ROOT / "core" / "domain",
    APP_ROOT / "core" / "adapters" / "outbound" / "persistence",
]
FORBIDDEN_NAMES = frozenset({"DashboardErrorCode", "MobileErrorCode"})
FORBIDDEN_MODULE_SUFFIXES = ("dashboard_error_code", "mobile_error_code")


def _iter_py_files(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*.py") if "__pycache__" not in p.parts)


def _offending_imports(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(), filename=str(path))
    offenders: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            # 모듈 경로 자체가 금지 서브모듈이면(J: `from ...dashboard_error_code import *`처럼
            # node.module이 곧 카탈로그 모듈인 경우) alias.name과 무관하게 잡는다.
            module_is_forbidden = (node.module or "").split(".")[-1] in FORBIDDEN_MODULE_SUFFIXES
            for alias in node.names:
                # alias.name은 항상 원본(별칭 이전) 이름이므로 `as`로 심볼 별칭을 줘도
                # 그대로 잡힌다(B 실측) — FORBIDDEN_NAMES(클래스 이름) 또는
                # FORBIDDEN_MODULE_SUFFIXES(서브모듈 자체를 이름으로 끌어오는 D 형태)에
                # 걸리면 offender.
                if (
                    module_is_forbidden
                    or alias.name in FORBIDDEN_NAMES
                    or alias.name in FORBIDDEN_MODULE_SUFFIXES
                ):
                    offenders.append(f"{path}:{node.lineno}: from {node.module} import {alias.name}")
        elif isinstance(node, ast.Import):
            for alias in node.names:
                # alias.name은 dotted 전체 경로의 원본 이름이므로 `as`로 모듈 별칭을 줘도
                # 그대로 잡힌다(F 실측).
                if alias.name.split(".")[-1] in FORBIDDEN_MODULE_SUFFIXES:
                    offenders.append(f"{path}:{node.lineno}: import {alias.name}")
    return offenders


def test_domain_and_persistence_do_not_import_channel_error_codes() -> None:
    """`app.core.domain`·`app.core.adapters.outbound.persistence`는 `DashboardErrorCode`·
    `MobileErrorCode`를 (배럴 경유든 직접이든) import할 수 없다.

    감시 범위에 `application/`이 없는 이유: application usecase는 채널(대시보드) 전용
    업무(설치 작업 WORK_ORDER_* · 관리자 인증)를 오케스트레이션하는 계층이라 채널 어휘를
    아는 것 자체가 그 책임의 일부다 — 실측으로 11개 파일이 이미 `DashboardErrorCode`를
    합법적으로 쓰고 있어(`cancel_work_order_usecase.py`·`create_work_order_usecase.py`·
    `get_work_order_detail_usecase.py`·`complete_work_order_usecase.py`·
    `resolve_dashboard_session_usecase.py` 등) 범위에 넣으면 오탐이 쏟아진다. 이 래칫은 "채널 어휘를
    몰라야 하는 안쪽"(도메인·저장소)만 지킨다.

    잡는 것(실측 14형태 중 8):
    - A: `from app.common.error import DashboardErrorCode` (배럴 경유 심볼 import, 실제
      코드가 쓰는 형태)
    - B: A + `as DEC`(심볼 별칭) — `alias.name`은 항상 별칭 이전 원본 이름이므로 별칭을
      줘도 그대로 잡힌다
    - C: `from app.common.error.errorcode.dashboard_error_code import DashboardErrorCode`
      (서브모듈 경유 직접 import)
    - D: `from app.common.error.errorcode import dashboard_error_code`처럼 서브모듈 자체를
      이름으로 끌어오는 경우
    - E: `import app.common.error.errorcode.dashboard_error_code`
    - F: E + `as dec`(모듈 별칭) — dotted 경로의 원본 이름을 보므로 별칭을 줘도 그대로
      잡힌다
    - J: `from app.common.error.errorcode.dashboard_error_code import *` (star import) —
      `node.module`이 곧 금지 서브모듈이므로 `alias.name`이 `"*"`여도 잡힌다
    - K: 함수/메서드 본문 안 지역 import(`ast.walk`가 중첩 스코프까지 순회)

    못 잡는 것(한계, 정직하게 명시):
    - G: `from app.common.error import errorcode` · H: `from app.common import error` ·
      I: `import app.common.error` — 패키지/서브패키지 "핸들"만 가져오는 형태는 의도적으로
      막지 않는다. 그 패키지에는 `AppException`처럼 정당한 공용 심볼도 있어, 핸들 import
      자체를 막으면 오탐이 난다. 이후 `err.DashboardErrorCode`처럼 속성 접근으로 실제
      카탈로그를 꺼내 쓰는 것까지 잡으려면 `ast.Attribute`를 봐야 하는데, 이는 이번
      범위가 아니다(별도 판단 필요).
    - `getattr(module, "DashboardErrorCode")`·`importlib.import_module(...)`·문자열 조합
      등 런타임 동적 접근 — 정적 AST 스캔은 이런 이름을 볼 수 없다
      (`test_error_code_catalog.py`가 비슷한 한계를 이미 밝혔다).
    """
    offenders: list[str] = []
    for root in SOURCE_ROOTS:
        for path in _iter_py_files(root):
            offenders.extend(_offending_imports(path))

    assert offenders == [], (
        "app.core.domain / app.core.adapters.outbound.persistence가 채널 전용 카탈로그"
        "(DashboardErrorCode/MobileErrorCode)를 import했다 — 도메인이 소유하는 실패는 도메인"
        "카탈로그(StoreErrorCode/DeviceErrorCode/MemberErrorCode 등)로 던지고, 이 채널 카탈로그"
        "가 정말 필요하면 그 실패는 채널 전용인지(다른 채널이 같은 업무를 해도 같은 실패를"
        "내지 않는지) 먼저 재확인하라:\n" + "\n".join(offenders)
    )
