"""세션 기반 저장소가 공유하는 쓰기 트랜잭션 경계.

`session_factory()`로 연 `Session`은 `with` 블록이 예외 없이 끝나도 자동으로 커밋하지
않는다 — `engine.begin()`(블록 종료 시 자동 COMMIT)과 정반대로 기본값이 롤백이다. 쓰기
메서드가 이 차이를 잊고 `session.commit()`을 빠뜨리면 쓴 값이 조용히 사라지고 에러도
나지 않는다. `write_tx()`는 그 커밋 시점을 `engine.begin()`과 같은 의미로 맞춘다.

읽기 메서드는 이 헬퍼를 쓰지 않고 `session_factory()`를 직접 연다 — 어떤 메서드가
`write_tx`를 쓰는지만 봐도 그 저장소의 쓰기 메서드 목록이 코드에서 바로 드러난다.
(읽기가 주변 트랜잭션에 합류해야 하는 자리는 `read_tx()`가 따로 받는다. 이름을 나눠
둔 것이 곧 위 성질을 지키는 방법이다 — 그쪽 docstring 에 근거가 있다.)

## 주변 트랜잭션에 합류한다 (2026-08-01)

`UnitOfWork`(`app/core/ports/unit_of_work.py`) 블록 안에서 불리면 **자기 세션을 새로 열지
않고 그 세션을 그대로 빌려 쓰고, 커밋도 하지 않는다.** 커밋은 블록을 연 쪽이 한다.

그래서 저장소를 한 줄도 안 고치고 여러 슬롯을 한 트랜잭션으로 묶을 수 있다 — 전환을
슬롯 하나씩 할 수 있다는 뜻이고, 그것이 이 방식을 고른 이유다.

**보관 자리가 `ContextVar` 인 이유.** 저장소는 자기가 어떤 호출 흐름 안에 있는지 모르고,
포트 시그니처에 `Session` 을 얹으면 그 타입이 코어로 새어 나온다(그걸 피하려고 UnitOfWork
포트를 만든 것이다). `ContextVar` 는 스레드·asyncio task 마다 값이 갈리므로 FastAPI 가
동기 라우트를 스레드풀로 돌려도 요청끼리 섞이지 않는다.

⚠️ **암묵적이라는 대가가 있다.** 호출부만 봐서는 이 메서드가 자기 트랜잭션을 여는지 남의
것에 합류하는지 안 보인다. 그 대신 얻은 것이 "기존 저장소 무수정"이다. 합류 여부를 실제로
재려면 `current_session()` 이 `None` 인지 보면 된다.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Optional

from sqlalchemy.orm import Session, sessionmaker

# 지금 열려 있는 UnitOfWork 의 세션. 없으면 None.
# 이 변수를 세우고 지우는 것은 `SqlAlchemyUnitOfWork` 하나뿐이다 —
# 세는 명령: `grep -rn "_ambient_session" app --include=*.py`
_ambient_session: ContextVar[Optional[Session]] = ContextVar("_ambient_session", default=None)


def current_session() -> Optional[Session]:
    """지금 합류할 수 있는 주변 세션. 없으면 `None`.

    저장소가 직접 부를 일은 없다 — `write_tx()` 가 대신 본다. 테스트가 "합류했나"를
    재거나, `UnitOfWork` 구현체가 중첩을 거절할 때 쓴다.
    """
    return _ambient_session.get()


@contextmanager
def write_tx(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    """`session_factory`로 세션을 열고, 블록이 정상 종료하면 커밋한다.

    **주변 트랜잭션이 있으면 그 세션을 빌려 쓰고 커밋하지 않는다.** 그때 이 블록은
    트랜잭션 경계가 아니라 그 안의 한 구간일 뿐이다 — 여기서 예외가 나면 롤백도
    바깥이 한다(중간까지 쓴 것이 남지 않는다).

    블록 안에서 예외가 나면 커밋 이전에 `with`가 끝나 `Session.close()`의 암묵적
    rollback으로 되돌아간다 — 그 방식은 이 헬퍼가 관여하지 않는다(`session_factory()`를
    직접 쓸 때와 동일).
    """
    ambient = _ambient_session.get()
    if ambient is not None:
        # 남의 트랜잭션 안이다. 세션을 닫지도 커밋하지도 않는다.
        yield ambient
        return
    with session_factory() as session:
        yield session
        session.commit()


@contextmanager
def read_tx(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    """읽기용 세션. **주변 트랜잭션이 있으면 그 세션을 빌린다** — 커밋은 어차피 없다.

    읽기 메서드는 원래 `session_factory()` 를 직접 열었고, 대부분은 지금도 그렇다.
    이 헬퍼가 필요해진 자리는 **`UnitOfWork` 블록 안에서 방금 쓴 것을 다시 읽어야 하는
    조회**다: 별도 세션을 열면 그 세션은 다른 트랜잭션이라 아직 커밋되지 않은 변경을
    못 본다. 예컨대 작업서 종료는 `WorkOrderRepository.update` 로 상태를 바꾼 뒤 같은
    덩어리 안에서 상세 투영을 읽어 응답에 싣는데, 커밋 뒤로 미루면 "상태는 바뀌었는데
    응답이 500" 경로가 열린다.

    ⚠️ **`write_tx` 와 이름을 나눠 둔 이유가 있다.** "어떤 메서드가 `write_tx` 를
    쓰는지만 봐도 그 저장소의 쓰기 목록이 코드에서 바로 드러난다" 는 성질을 지키려면
    읽기가 그 이름을 쓰면 안 된다. 이 헬퍼는 커밋하지 않는다.
    """
    ambient = _ambient_session.get()
    if ambient is not None:
        yield ambient
        return
    with session_factory() as session:
        yield session
