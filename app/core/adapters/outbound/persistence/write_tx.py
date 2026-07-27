"""세션 기반 저장소가 공유하는 쓰기 트랜잭션 경계.

`session_factory()`로 연 `Session`은 `with` 블록이 예외 없이 끝나도 자동으로 커밋하지
않는다 — `engine.begin()`(블록 종료 시 자동 COMMIT)과 정반대로 기본값이 롤백이다. 쓰기
메서드가 이 차이를 잊고 `session.commit()`을 빠뜨리면 쓴 값이 조용히 사라지고 에러도
나지 않는다. `write_tx()`는 그 커밋 시점을 `engine.begin()`과 같은 의미로 맞춘다.

읽기 메서드는 이 헬퍼를 쓰지 않고 `session_factory()`를 직접 연다 — 어떤 메서드가
`write_tx`를 쓰는지만 봐도 그 저장소의 쓰기 메서드 목록이 코드에서 바로 드러난다.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy.orm import Session, sessionmaker


@contextmanager
def write_tx(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    """`session_factory`로 세션을 열고, 블록이 정상 종료하면 커밋한다.

    블록 안에서 예외가 나면 커밋 이전에 `with`가 끝나 `Session.close()`의 암묵적
    rollback으로 되돌아간다 — 그 방식은 이 헬퍼가 관여하지 않는다(`session_factory()`를
    직접 쓸 때와 동일).
    """
    with session_factory() as session:
        yield session
        session.commit()
