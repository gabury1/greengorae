"""에러코드 카탈로그 중복 래칫 (D-통일).

목적: `app/common/error/errorcode/`의 각 Enum(BaseErrorCode 하위 카탈로그)이 서로
겹치는 멤버 이름이나 겹치는 (HTTPStatus, message) 값을 갖지 못하게 막는다.
`공통 규칙.md` ①이 명시하는 규율 — "새 상황이면 먼저 기존 코드로 표현되나를 본다.
비슷한 것을 하나 더 만들면 같은 실패가 두 이름으로 나가고, 클라이언트는 둘 다
처리해야 한다" — 를 자동화한 것이다.

배경: 예외 도메인화를 병렬로 진행했을 때, `DashboardErrorCode`가 들고 있던 코드를
도메인 카탈로그(StoreErrorCode·DeviceErrorCode·MemberErrorCode)로 옮기면서 원본을
지우지 않아 STORE_NOT_FOUND·AIRCON_NOT_FOUND·HUB_NOT_FOUND·NODE_NOT_FOUND·
STORE_NOT_CONNECTABLE·INVITATION_RATE_LIMITED 6종이 각각 2~4곳에 동시에 존재했다
(D-통일). 이 테스트는 그 재발을 — 단, 아래 "잡는 것/못 잡는 것"에 정직하게 적은
범위 안에서만 — 막는 래칫이다. 이름·값이 글자 그대로(literal) 겹치는 재발만 잡고,
"이름/메시지에 채널 접두만 붙은" 근사 중복(구멍 3, 아래 참고)은 이 래칫의 능력
밖이다 — "재발을 막는다"고만 말하면 그 사각지대를 숨기게 되므로 범위를 구체적으로
적는다.

`test_orm_conventions.py`와 같은 "레포 규약 가드" 성격이지만, 저 파일은 O0-4·C-1e가
정한 ORM/SQL 전환 규약(§4-1 select()-only, §4-3/§4-4 엔진 소유, raw SQL 금지) 전용
가드로 범위가 이미 명확히 좁혀져 있다. 에러코드 중복은 성격이 다른 관심사(코드 패턴이
아니라 Enum 멤버 정체성)라 같은 파일에 얹지 않고 별도 파일로 뒀다 — 파일명(``test_orm_conventions``)이
말하는 범위를 넘는 assertion을 그 파일에 추가하면, 다음에 "ORM 규약이 왜 여기 있지"로
묻는 사람이 헷갈린다.

판정 방식: AST가 아니라 실제 임포트로 각 카탈로그 모듈의 BaseErrorCode 하위 Enum을
가져와 멤버 이름 집합·값 집합을 비교한다 — 에러코드는 "코드가 (호출부 어디에도 등장하지
않아도) 카탈로그에 선언되어 있다"는 사실 자체가 중복이므로, grep(호출부 텍스트 스캔)이
아니라 선언부(Enum 정의)를 직접 봐야 "아무도 안 쓰지만 선언은 겹친" 경우도 잡는다. 다만 카탈로그 폴더 밖(D 항목)만은 예외적으로
AST 정적 스캔을 쓴다 — 폴더 밖 후보는 정의상 아직 이 배럴을 거치지 않고, app/ 전체를
무작정 import하면 부작용(설정 로딩 등)이 생길 수 있어 `test_orm_conventions.py`가 이미
쓰는 것과 같은 AST 방식을 그대로 따른다.

이 래칫이 잡는 것 / 못 잡는 것(정직하게 적어둠):
- 잡는다: 카탈로그 폴더 안에서 이름이 겹치는 경우(A), 값(HTTPStatus, message)이 글자
  그대로 겹치는 경우(B), 하위 패키지에 숨긴 카탈로그(C), `errorcode/__init__.py` 배럴
  파일 안에 직접 정의해 숨긴 카탈로그(구멍 1, `_catalog_classes()`가 이제 __init__.py도
  스캔해 잡는다), 카탈로그 폴더 밖에 BaseErrorCode를 상속한 Enum을 새로 만드는 경우 —
  `class Foo(BaseErrorCode):` 형태(D)와 `Foo = BaseErrorCode("Foo", [...])` Enum 함수형
  API 호출 형태(구멍 2) 둘 다, base/호출 대상이 리터럴 이름 `BaseErrorCode`로 참조된 경우.
- 못 잡는다: import 시 `as` 별칭을 준 뒤 그 별칭으로만 상속/호출하는 경우(정적 스캔은
  이름 텍스트만 봄), `app/` 트리 밖(scripts/·tests/ 등)에 만드는 경우, 가짜 BaseErrorCode를
  새로 정의해 상속하는 경우. **그리고 구멍 3: 이름·메시지에 채널 접두("Dashboard ")만
  붙어 실질적으로 같은 실패를 가리키는 근사 중복은 못 잡는다** — 값 비교가 메시지
  완전일치라, 지금도 다음 4종이 두 코드·두 프로덕션 경로에서 동시에 살아 있다:
  `StoreErrorCode.STORE_NOT_FOUND`(404 "매장을 찾을 수 없습니다") ↔
  `DashboardErrorCode.DASHBOARD_STORE_NOT_FOUND`(404 "Dashboard 매장을 찾을 수 없습니다"),
  `DeviceErrorCode.AIRCON_NOT_FOUND`(404 "에어컨을 찾을 수 없습니다") ↔
  `DashboardErrorCode.DASHBOARD_AIRCON_NOT_FOUND`(404 "Dashboard 에어컨 제어 대상을
  찾을 수 없습니다"). 응답 계약(코드 이름이 바뀌면 클라이언트가 보는 code가 바뀐다)
  때문에 이름을 못 바꾸니 값을 기계적으로 합칠 수도 없다 — **은수 판단 대기(접두 제거)
  목록**으로 여기 고정해둔다. 자세한 내용은 각 테스트 docstring 참고.
"""

from __future__ import annotations

import ast
import importlib
import inspect
from http import HTTPStatus
from pathlib import Path

from app.common.error.error_code import BaseErrorCode

ERRORCODE_ROOT = Path(__file__).resolve().parents[2] / "app" / "common" / "error" / "errorcode"
APP_ROOT = ERRORCODE_ROOT.parents[2]

# 의도적으로 이름이 같아야 하는 예외를 여기 등록한다. 카탈로그 이름 두 개를 튜플로 묶고,
# 왜 겹쳐도 되는지 주석을 남긴다. 지금은 없다 — 새 항목을 추가하기 전에 반드시
# "정말 같은 실패인가"(그럼 한 카탈로그로 합쳐야 한다)를 먼저 의심할 것.
_ALLOWED_DUPLICATE_MEMBER_NAMES: frozenset[str] = frozenset()

# 의도적으로 (HTTPStatus, message) 값이 같아야 하는 예외를 여기 등록한다. 이름을 못 바꾸는
# 이유(API 계약이라 응답 code가 바뀌면 안 됨)와 "왜 지금은 두 카탈로그로 합칠 수 없는지"를
# 항목마다 주석으로 남긴다. 지금은 없다 — 값이 겹치면 먼저 "이름만 다를 뿐 같은 실패 아닌가"
# 를 의심하고, 정말 다른 실패인데 우연히 문구가 같다면 메시지 자체를 갈라내는 것도 고려할 것.
_ALLOWED_DUPLICATE_VALUES: frozenset[tuple[HTTPStatus, str]] = frozenset()


def _catalog_classes() -> dict[str, type[BaseErrorCode]]:
    """`errorcode/` 디렉토리(하위 패키지 포함)의 각 모듈에서, 그 모듈 안에 정의된
    (재-export가 아닌) BaseErrorCode 하위 Enum 클래스를 찾아
    {카탈로그 클래스 이름: 클래스} 로 모은다.

    `glob("*.py")`가 아니라 `rglob("*.py")`를 써서 하위 패키지에 만든 카탈로그도 잡는다
    (구멍 C) — 그렇지 않으면 `errorcode/sub/foo_error_code.py` 같은 카탈로그는 영영
    스캔 대상에서 빠진다.

    Returns:
        카탈로그 클래스 이름 → 클래스. `__init__.py`도 스캔한다 — 재-export(다른
        모듈에서 가져와 `__all__`로만 다시 내보내는 것)는 `__module__` 비교로 걸러지고,
        배럴 파일 안에 직접 정의된 카탈로그가 있으면 그것만 잡는다(구멍 1 대응).

    Raises:
        AssertionError: 카탈로그를 하나도 못 찾았을 때(구멍 B) — 경로가 깨졌거나 폴더가
            이동/개명됐는데도 "위반이 0개라 통과"로 조용히 무장해제되는 것을 막는다.
    """
    catalogs: dict[str, type[BaseErrorCode]] = {}
    for path in sorted(ERRORCODE_ROOT.rglob("*.py")):
        # __init__.py는 건너뛰지 않는다(구멍 1) — 예전에는 여기서 continue해 배럴 파일
        # 안에 직접 정의된 카탈로그가 A/B 스캔 모두의 사각지대가 됐다(테스트 D도
        # ERRORCODE_ROOT 전체를 제외하므로 잡지 못한다). __init__.py의 실제 모듈 이름은
        # "....errorcode.__init__"이 아니라 그 패키지 자신("....errorcode" 또는
        # 하위 패키지면 "....errorcode.<sub>")이므로 경로를 그렇게 정규화해서 import한다 —
        # 그래야 배럴이 재-export한 클래스(__module__이 원본 모듈)는 여전히 걸러지고,
        # __init__.py 안에 직접 정의된 클래스(__module__이 이 패키지 자신)만 잡힌다.
        relative_parts = path.relative_to(ERRORCODE_ROOT).with_suffix("").parts
        if relative_parts[-1] == "__init__":
            relative_parts = relative_parts[:-1]
        module_name = ".".join(["app", "common", "error", "errorcode", *relative_parts])
        module = importlib.import_module(module_name)
        for _, obj in inspect.getmembers(module, inspect.isclass):
            if obj is BaseErrorCode:
                continue
            # __module__ 비교로 재-export(다른 곳에서 import만 해온 것)를 걸러낸다 —
            # 그렇지 않으면 배럴 파일을 거쳐 들어온 클래스가 여러 모듈에서 중복 카운트된다.
            if issubclass(obj, BaseErrorCode) and obj.__module__ == module.__name__:
                catalogs[obj.__name__] = obj

    assert catalogs, (
        f"{ERRORCODE_ROOT}에서 BaseErrorCode 카탈로그를 하나도 찾지 못했다 — 경로가 깨졌거나 "
        "폴더가 이동/개명된 것으로 의심된다. 카탈로그 0개인 채로 이 테스트가 통과하면 "
        "'중복 없음'이 아니라 '검사 대상이 없어서 통과'인 것이므로, 래칫이 사실상 해제된 것과 같다."
    )
    return catalogs


def test_no_duplicate_error_code_names_across_catalogs() -> None:
    """`app/common/error/errorcode/`의 모든 카탈로그를 통틀어 같은 Enum 멤버 이름이
    두 카탈로그 이상에 있으면 실패한다.

    같은 이름이 여러 카탈로그에 있으면 같은 실패가 서로 다른 클래스에서 나가면서도
    이름이 같아 응답(`code` 필드)은 우연히 같거나(사고), 실제로는 다른 (status, message)를
    가져 같은 이름인데 다른 응답이 나가는(더 나쁜 사고) 상황이 생긴다. 어느 쪽이든
    "기존 코드로 표현되나"를 안 보고 새로 만든 결과이므로 여기서 막는다.
    """
    catalogs = _catalog_classes()
    name_to_catalogs: dict[str, list[str]] = {}
    for catalog_name, catalog_cls in catalogs.items():
        for member_name in catalog_cls.__members__:
            name_to_catalogs.setdefault(member_name, []).append(catalog_name)

    offenders = {
        member_name: sorted(owners)
        for member_name, owners in name_to_catalogs.items()
        if len(owners) > 1 and member_name not in _ALLOWED_DUPLICATE_MEMBER_NAMES
    }

    assert offenders == {}, (
        "에러코드 이름이 둘 이상의 카탈로그에 중복 정의됐다(D-통일 재발) — 도메인이 소유하는 "
        "실패는 도메인 카탈로그 하나에만 두고, 채널 카탈로그(DashboardErrorCode/MobileErrorCode)는 "
        "그 채널 전용 실패만 가져야 한다:\n"
        + "\n".join(f"  {name}: {owners}" for name, owners in sorted(offenders.items()))
    )


def test_allowed_duplicate_member_names_are_actually_duplicated() -> None:
    """허용목록에 올린 이름은 실제로 둘 이상의 카탈로그에 존재해야 한다.

    허용목록에 이름을 올려놓고 정작 그 중복이 이미 해소돼 하나만 남았다면, 허용목록
    자체가 죽은 예외 처리로 남아 다음 사람이 "왜 허용됐지"를 오해하게 만든다.
    """
    if not _ALLOWED_DUPLICATE_MEMBER_NAMES:
        return
    catalogs = _catalog_classes()
    name_to_catalogs: dict[str, list[str]] = {}
    for catalog_name, catalog_cls in catalogs.items():
        for member_name in catalog_cls.__members__:
            name_to_catalogs.setdefault(member_name, []).append(catalog_name)

    stale = [name for name in _ALLOWED_DUPLICATE_MEMBER_NAMES if len(name_to_catalogs.get(name, [])) < 2]
    assert stale == [], f"허용목록에 있지만 실제로는 중복이 아닌(이미 해소된) 이름: {stale}"


def _value_to_owners(catalogs: dict[str, type[BaseErrorCode]]) -> dict[tuple[HTTPStatus, str], list[str]]:
    value_to_owners: dict[tuple[HTTPStatus, str], list[str]] = {}
    for catalog_name, catalog_cls in catalogs.items():
        for member_name, member in catalog_cls.__members__.items():
            key = (member.http_status, member.message)
            value_to_owners.setdefault(key, []).append(f"{catalog_name}.{member_name}")
    return value_to_owners


def test_no_duplicate_error_code_values_across_catalogs() -> None:
    """이름은 달라도 (HTTPStatus, message) 값이 같은 멤버가 둘 이상의 카탈로그(또는 한
    카탈로그 안에서도)에 있으면 실패한다 — 이름만 비교하는 것(구멍 A)으로는 잡히지 않는
    "같은 실패가 다른 이름으로 두 벌 존재"하는 경우를 잡는다.

    이름이 다르면 `error_handler.py`가 응답 `code` 필드에 싣는 값도 다르므로, 클라이언트는
    같은 실패를 두 가지 code로 나눠 처리해야 한다 — 이름 중복보다 이 값 중복이 실제
    클라이언트 부담으로는 더 직접적이다. 정말 다른 실패인데 문구만 우연히 같은 경우와
    구분하기 위해, 겹치는 항목은 반드시 `_ALLOWED_DUPLICATE_VALUES`에 이유를 남기고
    등록해야 한다(값이 겹친다고 이름을 바꾸거나 지우면 응답 계약이 깨지므로 절대 하지
    않는다).
    """
    catalogs = _catalog_classes()
    value_to_owners = _value_to_owners(catalogs)

    offenders = {
        value: sorted(owners)
        for value, owners in value_to_owners.items()
        if len(owners) > 1 and value not in _ALLOWED_DUPLICATE_VALUES
    }

    assert offenders == {}, (
        "같은 (HTTPStatus, message) 값이 서로 다른 에러코드 이름으로 중복 정의됐다 — 같은 실패가 "
        "두 개의 응답 code로 나가는 셈이라 클라이언트가 둘 다 처리해야 한다. 정말 같은 실패라면 "
        "하나로 합치고(이름 변경은 API 계약을 깨므로 별도 결정 필요), 우연히 문구만 같은 별개 "
        "실패라면 _ALLOWED_DUPLICATE_VALUES에 이유를 남기고 등록하라:\n"
        + "\n".join(
            f"  {value}: {owners}" for value, owners in sorted(offenders.items(), key=lambda kv: kv[1])
        )
    )


def test_allowed_duplicate_values_are_actually_duplicated() -> None:
    """값 허용목록에 올린 항목도 실제로 둘 이상의 카탈로그(또는 멤버)에 존재해야 한다.

    이름 허용목록의 죽은-예외-방지 테스트와 같은 이유 — 해소된 중복을 허용목록에
    방치하면 다음 사람이 "왜 이게 허용됐지"를 오해한다.
    """
    if not _ALLOWED_DUPLICATE_VALUES:
        return
    catalogs = _catalog_classes()
    value_to_owners = _value_to_owners(catalogs)

    stale = [value for value in _ALLOWED_DUPLICATE_VALUES if len(value_to_owners.get(value, [])) < 2]
    assert stale == [], f"값 허용목록에 있지만 실제로는 중복이 아닌(이미 해소된) 값: {stale}"


def _classes_defined_outside_errorcode_dir_extending_base_error_code() -> list[str]:
    """`app/` 트리 전체를 AST로 정적 스캔해, `errorcode/` 폴더 밖에서 `BaseErrorCode`의
    하위 Enum을 만드는 두 가지 방식을 모두 찾는다(구멍 D, 구멍 2 대응):

    1. `class Foo(BaseErrorCode): ...` — 클래스 정의(`ast.ClassDef`)의 base 목록에
       리터럴 이름 `BaseErrorCode`가 있는 경우.
    2. `Foo = BaseErrorCode("Foo", [("X", (404, "..."))])` — Enum 함수형 API 호출
       (`ast.Call`)로 `BaseErrorCode`를 직접 호출해 서브클래스를 만드는 경우. `Enum`은
       `enum.Enum(name, names)` 형태의 함수형 생성자를 지원하고 `BaseErrorCode`도 그
       하위이므로 이 형태로도 진짜 서브클래스가 만들어진다 — `ast.ClassDef`만 보면
       이 경로가 통째로 빠진다(예전 상태, 구멍 2로 실증됨).

    실제 import 대신 AST를 쓰는 이유: 폴더 밖 후보는 정의상 아직 알려진 배럴을 거치지
    않으므로, app/ 전체를 무작정 import하면 설정 로딩 등 부작용이 생길 수 있다 —
    `test_orm_conventions.py`가 레포 규약 가드에 쓰는 것과 같은 정적 스캔 방식을 따른다.

    한계(정직하게 명시): base/호출 대상이 `import ... as Alias` 뒤 별칭으로만
    참조되면(텍스트가 `BaseErrorCode`가 아니게 되므로) 못 잡는다. 스캔 범위가 `app/`
    트리로 한정돼 `scripts/`·`tests/`처럼 app 밖에 만든 카탈로그는 못 잡는다. 가짜
    `BaseErrorCode`를 직접 정의해 상속/호출해도(그 이름의 대상이 실제
    app.common.error.error_code.BaseErrorCode인지 확인하지 않으므로) 이름만 같으면
    걸린다 — 이건 과탐(false positive) 쪽 한계다. 함수형 API도 변수에 대입하지 않고
    바로 버리거나 `functools.reduce` 등으로 간접 호출하면 여전히 못 잡을 수 있다 —
    이 스캔은 "`BaseErrorCode`를 직접 상속/호출하는 가장 흔한 두 형태"까지만 커버한다.
    """
    offenders: list[str] = []
    for path in sorted(APP_ROOT.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        if path.is_relative_to(ERRORCODE_ROOT):
            continue
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                base_names = {
                    base.id if isinstance(base, ast.Name) else base.attr
                    for base in node.bases
                    if isinstance(base, (ast.Name, ast.Attribute))
                }
                if "BaseErrorCode" in base_names:
                    offenders.append(f"{path}:{node.lineno}: class {node.name}")
            elif isinstance(node, ast.Call):
                func = node.func
                func_name = (
                    func.id
                    if isinstance(func, ast.Name)
                    else func.attr
                    if isinstance(func, ast.Attribute)
                    else None
                )
                if func_name == "BaseErrorCode":
                    offenders.append(f"{path}:{node.lineno}: BaseErrorCode(...) functional call")
    return offenders


def test_no_error_code_catalogs_defined_outside_errorcode_dir() -> None:
    """`BaseErrorCode`를 상속(클래스 정의 또는 Enum 함수형 API 호출)한 클래스는 반드시
    `app/common/error/errorcode/` 안에서만 정의돼야 한다.

    도메인 서비스/저장소 옆에 "이 도메인 전용" 에러코드를 바로 두고 싶은 유혹이 실제로
    있다(이번 리팩터가 "도메인 옆에 두자" 방향으로 밀고 있다) — 그러나 그렇게 두면
    `_catalog_classes()`의 카탈로그 스캔(A/B 중복 검사)이 그 클래스를 아예 보지 못해
    중복 검사 자체가 무력화된다. 폴더 하나로 강제해 스캔 대상에서 빠지는 카탈로그가
    없게 한다.
    """
    offenders = _classes_defined_outside_errorcode_dir_extending_base_error_code()
    assert offenders == [], (
        "app/common/error/errorcode/ 밖에서 BaseErrorCode를 상속(또는 함수형 API로 호출)한 "
        "것이 발견됐다 — 에러코드 카탈로그는 전부 errorcode/ 안에 있어야 이름/값 중복 검사(A/B)의 "
        "스캔 대상이 된다:\n" + "\n".join(offenders)
    )
