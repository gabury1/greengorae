"""app.common.container 임포트 스모크.

WHY 이 파일이 있는가: 「사용처 0 경로 정리」(작업 R, 2026-07-27)가 control_override
관련 심볼(도메인·포트·저장소·ManageOverrideUsecase)을 container.py 배선에서 뽑아내며,
이 스모크(원래 tests/unit/test_control_overrides_contract.py 소속)도 파일째 함께
삭제됐다. tests/wire/conftest.py가 app.common.dependencies → app.common.container로
전이 임포트하므로 wire 스위트가 부분적으로 같은 것을 검증하지만, 이 파일 하나로
"container가 삭제된 심볼 없이 단독으로 임포트되는가"를 직접·값싸게 고정해 둔다.
"""

from __future__ import annotations


def test_container_module_imports_without_removed_control_override_symbols():
    """app.common.container 임포트가 ImportError 없이 성공해야 한다(smoke).

    control_override 계열 삭제(작업 R) 이후에도 이 임포트는 계속 성공해야 하며,
    삭제된 심볼(ManageOverrideUsecase 등)이 남아있지 않은지는 grep 검증이 별도로 커버한다.
    """
    import app.common.container  # noqa: F401
