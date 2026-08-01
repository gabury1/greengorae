"""`UnitOfWork` 포트의 SQLAlchemy 어댑터.

포트 계약(`app/core/ports/unit_of_work.py`)이 말하는 "한 덩어리"를 `Session` 하나로 옮긴다.
블록 안에서 불린 저장소들은 `write_tx()` 를 거쳐 이 세션에 합류한다 — 그 연결은
`write_tx._ambient_session`(ContextVar) 하나로 이뤄지고, 그 변수를 세우고 지우는 곳은
**이 클래스뿐이다.**

세는 명령: `grep -rn "_ambient_session" app --include=*.py`
"""

from __future__ import annotations

from sqlalchemy.orm import Session, sessionmaker

from app.core.adapters.outbound.persistence.write_tx import _ambient_session


class SqlAlchemyUnitOfWork:
    """`with` 블록 하나 = 트랜잭션 하나.

    같은 인스턴스를 여러 요청이 나눠 쓴다(컨테이너가 하나만 만든다). 그래서 **이 객체는
    상태를 하나도 안 들고 있다** — 열린 세션이 어디 있는지는 `_ambient_session`
    (ContextVar) 만이 안다. 스레드·task 마다 값이 갈리므로 공유해도 안전하다.

    ⚠️ **2026-08-02 에 그 주장이 거짓인 채로 있었다.** 전 판본은 같은 문장을 적어 두고도
    `self._session` · `self._token` 을 인스턴스에 달았다. 두 요청이 겹치면 나중에 들어온
    쪽이 앞 요청의 `_session` 을 덮어써서, 앞 요청의 `__exit__` 가 **남의 세션을 커밋하고
    자기 것은 열린 채 버린다**(그 세션이 쥔 행 잠금은 커넥션이 풀에서 재활용될 때까지
    산다). 그 상태를 처음 실제로 밟은 것이 작업서 동시 완료/취소 통합 테스트다
    (`test_w11_…` · `test_w12_…`) — 그때까지 프로덕션 호출부가 0이었다.
    지금은 `__exit__` 가 인스턴스가 아니라 ContextVar 에서 세션을 되읽는다.
    """

    def __init__(self, session_factory: sessionmaker[Session]):
        self.session_factory = session_factory

    def __enter__(self) -> "SqlAlchemyUnitOfWork":
        if _ambient_session.get() is not None:
            raise RuntimeError(
                "UnitOfWork 가 이미 열려 있다. 중첩은 허용하지 않는다 — 안쪽이 조용히 "
                "no-op 이 되면 '여기서 커밋된다'는 기대가 깨지고, 바깥이 롤백될 때 안쪽이 "
                "쓴 것도 함께 사라지는 것이 안 보인다. 한 덩어리로 묶으려면 바깥 하나만 열어라."
            )
        _ambient_session.set(self.session_factory())
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        # 인스턴스가 아니라 ContextVar 에서 되읽는다 — 이 블록을 연 것이 **이 실행 흐름**
        # 이라는 보장이 거기에만 있다(위 ⚠️).
        session = _ambient_session.get()
        if session is None:
            raise RuntimeError("UnitOfWork 가 열려 있지 않다 — `__enter__` 없이 나갈 수 없다.")
        try:
            if exc_type is None:
                session.commit()
            else:
                # 명시적으로 되돌린다. `close()` 의 암묵적 rollback 에 기대지 않는 것은,
                # 이 자리에서 "예외 = 롤백"이 코드로 읽혀야 하기 때문이다.
                session.rollback()
        finally:
            session.close()
            # 세운 사람이 지운다. 예외로 빠져나가도 반드시 복원된다.
            # `reset(token)` 이 아니라 `set(None)` 인 이유: 위 `__enter__` 가 중첩을
            # 거절하므로 들어올 때의 값은 항상 `None` 이고, 토큰을 어딘가 보관하면 그
            # 보관처가 다시 인스턴스 상태가 된다(= 위 ⚠️ 의 병이 형태만 바꿔 돌아온다).
            _ambient_session.set(None)
        # 예외를 삼키지 않는다 — None 반환.
