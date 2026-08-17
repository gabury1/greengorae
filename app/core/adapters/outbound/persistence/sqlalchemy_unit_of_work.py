"""`UnitOfWork` 포트의 SQLAlchemy 어댑터.

포트 계약(`app/core/ports/unit_of_work.py`)이 말하는 "한 덩어리"를 `Session` 하나로 옮긴다.
블록 안에서 불린 저장소들은 `write_tx()` 를 거쳐 이 세션에 합류한다 — 그 연결은
`write_tx._ambient_session`(ContextVar) 하나로 이뤄지고, 그 변수를 세우고 지우는 곳은
**최상위 경계 둘뿐이다**: 이 클래스와 `write_tx()`.

세는 명령: `grep -rn "_ambient_session" app --include=*.py`

**중첩은 합류한다.** 전에는 `__enter__` 가 `RuntimeError` 로 거절했다 — 안쪽이 조용히
no-op 이 되는 것을 막으려는 것이었는데, 그 대가로 경계를 여는 함수를 다른 경계 안에서
재사용할 수 없었다(`hub_service.unassign` 이 그 모양이라 오늘도 호출자가 하나뿐이다).
지금은 합류하고, 그 대가는 `write_tx` 의 rollback-only 딱지가 갚는다: 안쪽이 실패하면
예외가 중간에서 삼켜져도 최상위가 커밋을 거부하고 `TransactionRolledBack` 을 던진다.
"""

from __future__ import annotations

from sqlalchemy.orm import Session, sessionmaker

from app.core.adapters.outbound.persistence.write_tx import (
    TransactionRolledBack,
    _ambient_session,
    _tx_depth,
    _tx_rollback_only,
)


class SqlAlchemyUnitOfWork:
    """`with` 블록 하나 = 트랜잭션 하나.

    같은 인스턴스를 여러 요청이 나눠 쓴다(컨테이너가 하나만 만든다). 그래서 **이 객체는
    상태를 하나도 안 들고 있다** — 열린 세션이 어디 있는지는 `_ambient_session`
    (ContextVar) 만이 안다. 스레드·task 마다 값이 갈리므로 공유해도 안전하다.

    NOTE **여기 상태를 두면 안 된다.** `self._session`·`self._token` 처럼 인스턴스에
    세션을 달면, 같은 인스턴스를 나눠 쓰는 두 요청이 겹칠 때 나중 요청이 앞 요청의
    세션을 덮어써서 앞 요청의 `__exit__` 가 **남의 세션을 커밋하고 자기 것은 열린 채
    버린다**(그 세션이 쥔 행 잠금은 커넥션이 풀에서 재활용될 때까지 산다). 이 회귀는
    작업서 동시 완료/취소 통합 테스트(`test_w11_…` · `test_w12_…`)가 잡는다.
    `__exit__` 는 인스턴스가 아니라 ContextVar 에서 세션을 되읽어야 한다.
    """

    def __init__(self, session_factory: sessionmaker[Session]):
        self.session_factory = session_factory

    def __enter__(self) -> "SqlAlchemyUnitOfWork":
        if _ambient_session.get() is not None:
            # 이미 열린 경계가 있다 — 합류한다. 세션도 안 만들고 커밋도 안 한다.
            # 깊이를 세는 이유는 `__exit__` 가 **자기가 최상위였는지** 알아야 하는데,
            # `__enter__` 와 별개 호출이고 인스턴스에 상태를 둘 수 없기 때문이다(위 NOTE).
            # `write_tx` 는 같은 판정을 지역 변수로 하므로 이 카운터를 안 쓴다.
            _tx_depth.set(_tx_depth.get() + 1)
            return self
        _ambient_session.set(self.session_factory())
        _tx_depth.set(1)
        _tx_rollback_only.set(False)
        return self

    def defer_constraints(self) -> None:
        """포트의 `defer_constraints` 를 Postgres 의 `SET CONSTRAINTS ALL DEFERRED` 로 옮긴다.

        NOTE **이 레포에서 SQL 문자열을 직접 쓰는 유일한 persistence 자리다 — 의도적 예외다.**
        `SET CONSTRAINTS` 는 DML 이 아니라 트랜잭션 제어 문장이라 SQLAlchemy Core 에 대응
        표현이 없다(`select()`/`insert()`/`update()`/`delete()` 어디에도 없다). 그래서 이
        한 줄만은 드라이버로 내려보낸다.

        그 대가를 두 가지로 갚는다:
          · **바인딩할 값이 없다.** 고정 리터럴 한 줄이고 사용자 입력이 한 글자도 안 섞인다
            — raw SQL 금지 규율이 막는 위험(문자열 조립·주입·SQL 이 코드 밖으로 새기)이
            여기엔 성립하지 않는다.
          · **`text()` 를 안 쓴다.** persistence/ 의 `text()` 0 래칫
            (`test_orm_conventions.py::test_no_raw_text_calls_in_persistence_repositories`)
            을 우회하려는 것이 아니라, 그 래칫이 지키려는 것(왕복하는 질의는 Core 표현으로
            쓴다)과 이 문장이 다른 종류이기 때문이다. 이 문장은 결과 집합도 파라미터도
            없다.

        **자기 세션이 없으면 부를 수 없다.** 합류 중이어도 상관없다 — 미루기는 트랜잭션
        전체의 성질이라 어느 블록에서 켜든 같은 트랜잭션에 걸린다.
        """
        session = _ambient_session.get()
        if session is None:
            raise RuntimeError("UnitOfWork 가 열려 있지 않다 — 미룰 트랜잭션이 없다.")
        session.connection().exec_driver_sql("SET CONSTRAINTS ALL DEFERRED")

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        # 인스턴스가 아니라 ContextVar 에서 되읽는다 — 이 블록을 연 것이 **이 실행 흐름**
        # 이라는 보장이 거기에만 있다(위 NOTE).
        session = _ambient_session.get()
        if session is None:
            raise RuntimeError("UnitOfWork 가 열려 있지 않다 — `__enter__` 없이 나갈 수 없다.")
        if exc_type is not None:
            # 딱지는 깊이와 무관하게 남긴다. 최상위면 바로 아래에서 쓰이고, 합류 중이면
            # 예외가 삼켜져도 바깥이 이 값을 보고 커밋을 거부한다.
            _tx_rollback_only.set(True)
        _tx_depth.set(_tx_depth.get() - 1)
        if _tx_depth.get() > 0:
            # 합류 중이었다 — 커밋도 롤백도 close 도 하지 않는다. 전부 최상위 몫이다.
            return
        try:
            if _tx_rollback_only.get():
                # 명시적으로 되돌린다. `close()` 의 암묵적 rollback 에 기대지 않는 것은,
                # 이 자리에서 "실패 = 롤백"이 코드로 읽혀야 하기 때문이다.
                session.rollback()
                if exc_type is None:
                    raise TransactionRolledBack(
                        "안쪽 트랜잭션 구간이 실패했는데 그 예외가 삼켜졌다 — 커밋하지 않고 전부 되감았다."
                    )
            else:
                session.commit()
        finally:
            session.close()
            # 세운 사람이 지운다. 예외로 빠져나가도 반드시 복원된다.
            # `set(...)` 로 충분한 근거는 `write_tx` 모듈 docstring 에 있다 —
            # 세우는 것은 최상위뿐이라 들어올 때의 값이 항상 기본값이다.
            _ambient_session.set(None)
            _tx_depth.set(0)
            _tx_rollback_only.set(False)
        # 예외를 삼키지 않는다 — None 반환.
