"""TG-156: 파일럿 제어 게이트 config 파싱 테스트.

control_store_allowlist(콤마구분 문자열, env TEMPIO_CONTROL_STORE_ALLOWLIST)를
control_store_allowlist_ids(list[str])로 파싱하는 로직을 검증한다.
"""

from app.common.config import Settings


def _settings(**over) -> Settings:
    # 다른 필드 기본값 사용, allowlist만 주입.
    return Settings(**over, _env_file=None)


def test_allowlist_empty_string_parses_to_empty_list():
    # 기본값(빈 문자열) → [] → 게이트 미적용(전매장).
    assert _settings(control_store_allowlist="").control_store_allowlist_ids == []


def test_allowlist_single_id():
    assert _settings(control_store_allowlist="store-1").control_store_allowlist_ids == ["store-1"]


def test_allowlist_comma_separated_ids():
    s = _settings(control_store_allowlist="a,b,c")
    assert s.control_store_allowlist_ids == ["a", "b", "c"]


def test_allowlist_strips_whitespace_and_drops_blanks():
    # 공백·빈 토큰(연속 콤마·뒤 콤마)은 제거.
    s = _settings(control_store_allowlist=" a , b ,, c, ")
    assert s.control_store_allowlist_ids == ["a", "b", "c"]


def test_allowlist_whitespace_only_is_empty():
    assert _settings(control_store_allowlist="   ").control_store_allowlist_ids == []
