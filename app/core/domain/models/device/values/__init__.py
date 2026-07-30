"""device 값객체 배럴.

지금은 비어 있다 — `CommandEnvelope` 가 `ports/contracts/command` 로 옮겨간 뒤
(`e25f62e`) 재수출만 남아 있었고, 그 이름이 실재하지 않아 `import *` 가 터졌다.
device 도메인에 값객체가 생기면 여기 재수출한다(`store/values` 가 그 모양이다).

⚠️ 오프라인 판정(`offline_policy`)은 여기 두지 않는다 — 모듈 함수라 Vo 가 아니다.
   도메인 폴더 아래 자기 파일로 뒀고, 그 이유는 그 파일 docstring 에 있다.
"""

__all__: list[str] = []
