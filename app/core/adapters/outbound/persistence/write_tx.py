"""세션 기반 저장소가 공유하는 쓰기 트랜잭션 경계.

`session_factory()`로 연 `Session`은 `with` 블록이 예외 없이 끝나도 자동으로 커밋하지
않는다 — `engine.begin()`(블록 종료 시 자동 COMMIT)과 정반대로 기본값이 롤백이다. 쓰기
메서드가 이 차이를 잊고 `session.commit()`을 빠뜨리면 쓴 값이 조용히 사라지고 에러도
나지 않는다. `write_tx()`는 그 커밋 시점을 `engine.begin()`과 같은 의미로 맞춘다.

읽기 메서드는 이 헬퍼를 쓰지 않고 `session_factory()`를 직접 연다 — 어떤 메서드가
`write_tx`를 쓰는지만 봐도 그 저장소의 쓰기 메서드 목록이 코드에서 바로 드러난다.
(읽기가 주변 트랜잭션에 합류해야 하는 자리는 `read_tx()`가 따로 받는다. 이름을 나눠
둔 것이 곧 위 성질을 지키는 방법이다 — 그쪽 docstring 에 근거가 있다.)

## 주변 트랜잭션에 합류한다

`UnitOfWork`(`app/core/ports/unit_of_work.py`) 블록 안에서, 또는 **다른 `write_tx` 블록
안에서** 불리면 자기 세션을 새로 열지 않고 그 세션을 그대로 빌려 쓰고, 커밋도 하지 않는다.
커밋은 가장 바깥 블록이 한다.

그래서 저장소를 한 줄도 안 고치고 여러 슬롯을 한 트랜잭션으로 묶을 수 있다 — 전환을
슬롯 하나씩 할 수 있다는 뜻이고, 그것이 이 방식을 고른 이유다.

**중첩은 거절하지 않는다.** 경계를 여는 함수를 다른 경계 안에서 재사용할 수 있어야 하기
때문이다 — 거절하면 그 함수는 영영 최상위에서만 쓸 수 있고, "누가 경계를 여는가"가
시그니처에 안 드러나는 공개 계약이 된다. 대신 합류의 대가(안쪽 블록이 끝나도 커밋되지
않는다)를 `_ROLLBACK_ONLY` 딱지가 갚는다: 안쪽이 실패하면 그 사실이 세션에 남고, 예외가
중간에서 삼켜져도 최상위가 커밋을 거부하고 `TransactionRolledBack` 을 던진다.

**`reset(token)` 이 아니라 `set(None)` 인 이유.** 세우는 것은 최상위뿐이고(합류하는 쪽은
읽기만 한다) 최상위는 정의상 들어올 때 값이 `None` 이다. 토큰을 보관하려면 그 보관처가
필요한데, `SqlAlchemyUnitOfWork` 는 요청들이 공유하는 단일 인스턴스라 거기 두면 요청끼리
덮어쓴다(그 클래스 NOTE).

**`read_tx` 는 세우지 않는다.** 읽기 경계는 커밋을 안 하므로, 거기 합류한 쓰기가 있으면
그 쓰기는 조용히 사라진다. 읽기는 남의 경계에 얹히기만 하고 자기 경계를 남에게 빌려주지
않는다.

**보관 자리가 `ContextVar` 인 이유.** 저장소는 자기가 어떤 호출 흐름 안에 있는지 모르고,
포트 시그니처에 `Session` 을 얹으면 그 타입이 코어로 새어 나온다(그걸 피하려고 UnitOfWork
포트를 만든 것이다). `ContextVar` 는 스레드·asyncio task 마다 값이 갈리므로 FastAPI 가
동기 라우트를 스레드풀로 돌려도 요청끼리 섞이지 않는다.

NOTE **암묵적이라는 대가가 있다.** 호출부만 봐서는 이 메서드가 자기 트랜잭션을 여는지 남의
것에 합류하는지 안 보인다. 그 대신 얻은 것이 "기존 저장소 무수정"이다. 합류 여부를 실제로
재려면 `current_session()` 이 `None` 인지 보면 된다.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Optional

from sqlalchemy.orm import Session, sessionmaker

# 지금 열려 있는 쓰기 경계의 세션. 없으면 None.
# 이 변수를 세우고 지우는 것은 **최상위 경계 둘**뿐이다 — `write_tx()` 와
# `SqlAlchemyUnitOfWork`. 합류하는 쪽(안쪽)은 읽기만 한다.
# 세는 명령: `grep -rn "_ambient_session" app --include=*.py`
_ambient_session: ContextVar[Optional[Session]] = ContextVar("_ambient_session", default=None)

# 지금 열린 경계의 중첩 깊이와 rollback-only 딱지. 최상위가 세우고 지운다.
#
# WHY `Session.info` 가 아니라 ContextVar 인가: `info` 에 두면 세션 대역을 쓰는 저장소
# 단위 테스트 19파일이 전부 그 속성을 갖춰야 한다 — 검사하려는 것과 무관한 대가다.
# 세 변수의 수명이 같아 최상위 한 곳에서 함께 복원되므로 청소 자리도 늘지 않는다.
#
# LIMIT 그 대신 **실행 컨텍스트를 넘으면 딱지가 안 돌아온다.** `asyncio.to_thread` 는
# 컨텍스트를 복사하므로 워커가 세운 값이 부모에 안 보인다(`Session` 객체에 달면 보인다).
# 오늘 그 자리는 없다 — 경계를 여는 자리가 전부 동기라 블록 안에서 await 하지 않는다.
# 그 자리는 `with self.unit_of_work` 를 여는 곳이고(usecase 들과 도메인 서비스
# `HubService.unassign`), `app/core` 에서 그 문장을 훑으면 목록이 그대로 나온다 —
# 포트 `unit_of_work.py` docstring 의 사용례 한 줄은 호출부가 아니라 빼고 읽어라. 그
# 목록에 `async def` 가 하나라도 서면 이 문단이 거짓이 된다. 경계 안에서 `to_thread` 를
# 쓰게 되는 날 이 선택을 다시 봐야 한다.
_tx_depth: ContextVar[int] = ContextVar("_tx_depth", default=0)
_tx_rollback_only: ContextVar[bool] = ContextVar("_tx_rollback_only", default=False)


class TransactionRolledBack(RuntimeError):
    """안쪽 경계가 실패했는데 그 예외가 삼켜져, 최상위가 커밋을 거부하고 되감았다.

    "안쪽 블록이 끝났으니 거기까지는 저장됐다"는 오해를 **조용히** 성립시키지 않으려고
    던진다 — 이 예외가 없으면 삼킨 쪽은 커밋된 줄 알고 다음 문장을 이어 쓴다.
    """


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

    **자기가 연 세션은 `_ambient_session` 에 올린다** — 그래야 이 블록 **안에서** 불린
    저장소 슬롯들도 합류한다. 올리지 않으면 `with write_tx(...)` 로 감싼 조립이 런타임에
    아무 효과가 없다: 안쪽 슬롯이 각자 세션을 열고 각자 커밋하므로, 두 번째 문장이
    실패해도 첫 번째는 이미 저장돼 있다.

    최상위 블록에서 예외가 나면 커밋 이전에 `with`가 끝나 `Session.close()`의 암묵적
    rollback으로 되돌아간다 — 그 방식은 이 헬퍼가 관여하지 않는다(`session_factory()`를
    직접 쓸 때와 동일).

    Raises:
        TransactionRolledBack: 안쪽 구간이 실패했는데 그 예외가 삼켜진 채 최상위가 정상
            종료했을 때. 커밋하지 않고 되감은 뒤 던진다.
    """
    ambient = _ambient_session.get()
    if ambient is not None:
        # 남의 트랜잭션 안이다. 세션을 닫지도 커밋하지도 않는다.
        try:
            yield ambient
        except BaseException:
            # 롤백을 여기서 실행하지 않는다 — 내 세션이 아니고, 바깥은 아직 쓸 것이
            # 남았을 수 있다. 대신 딱지만 남긴다. 예외가 위까지 올라가면 최상위가
            # 그것을 보고 롤백하고, 중간에서 삼켜지면 이 딱지가 대신 커밋을 막는다.
            _tx_rollback_only.set(True)
            raise
        return
    with session_factory() as session:
        _ambient_session.set(session)
        _tx_depth.set(1)
        _tx_rollback_only.set(False)
        try:
            yield session
            if _tx_rollback_only.get():
                session.rollback()
                raise TransactionRolledBack(
                    "안쪽 트랜잭션 구간이 실패했는데 그 예외가 삼켜졌다 — 커밋하지 않고 전부 되감았다."
                )
            session.commit()
        finally:
            # 세운 사람이 지운다. `reset(token)` 이 아니라 `set(...)` 인 근거는 모듈
            # docstring 에 있다(세우는 것은 최상위뿐이라 들어올 때 값이 항상 기본값이다).
            _ambient_session.set(None)
            _tx_depth.set(0)
            _tx_rollback_only.set(False)


@contextmanager
def read_tx(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    """읽기용 세션. **주변 트랜잭션이 있으면 그 세션을 빌린다** — 커밋은 어차피 없다.

    읽기 메서드는 원래 `session_factory()` 를 직접 열었고, 대부분은 지금도 그렇다.
    이 헬퍼가 필요해진 자리는 **`UnitOfWork` 블록 안에서 방금 쓴 것을 다시 읽어야 하는
    조회**다: 별도 세션을 열면 그 세션은 다른 트랜잭션이라 아직 커밋되지 않은 변경을
    못 본다. 예컨대 작업서 종료는 `WorkOrderRepository.update` 로 상태를 바꾼 뒤 같은
    덩어리 안에서 상세 투영을 읽어 응답에 싣는데, 커밋 뒤로 미루면 "상태는 바뀌었는데
    응답이 500" 경로가 열린다.

    NOTE **`write_tx` 와 이름을 나눠 둔 이유가 있다.** "어떤 메서드가 `write_tx` 를
    쓰는지만 봐도 그 저장소의 쓰기 목록이 코드에서 바로 드러난다" 는 성질을 지키려면
    읽기가 그 이름을 쓰면 안 된다. 이 헬퍼는 커밋하지 않는다.
    """
    ambient = _ambient_session.get()
    if ambient is not None:
        yield ambient
        return
    with session_factory() as session:
        yield session
