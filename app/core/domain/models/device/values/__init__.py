"""device 값객체 배럴.

**재수출이 비어 있다.** 옆에 `node_pairing.NodePairing` 이 있지만 여기 실리지 않아,
소비자는 안쪽 경로를 직접 import 한다(`store/values` 가 채워진 모양이다).

재수출할 이름이 실재하는지 확인하고 올린다 — 없는 이름을 `__all__` 에 두면 `import *` 가
터진다.

오프라인 판정은 여기 없다 — Vo 가 아니라 엔티티 공통 부분이라
`device/reporting_device.py` 에 산다. 그 이유는 그 파일 docstring 에 있다.
"""

__all__: list[str] = []
