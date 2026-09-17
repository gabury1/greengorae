"""UnitOfWork 포트 — 여러 저장소 호출을 한 트랜잭션으로 묶는 경계.

**왜 포트인가.** 헥사고날에서 포트는 코어 안에 있고, 도메인이 포트를 부르는 것이 그 설계의
목적이다. 그러므로 트랜잭션 경계를 도메인·응용 층이 아는 것은 층 위반이 아니다 — 그 층이
아는 것은 "여기부터 여기까지가 한 덩어리"라는 **의도**뿐이고, 그것이 SQL 트랜잭션인지
무엇인지는 어댑터가 안다. 이 파일에 SQLAlchemy 타입이 하나도 없는 것이 그 계약이다.

**무엇을 고치려고 만들었나.** 지금 트랜잭션을 여는 도구(`write_tx`)가 어댑터 안에만 있다.
그래서 "이 셋은 한 트랜잭션이어야 한다"는 요구가 곧 "이 셋을 한 저장소 메서드에 넣어라"가
됐고, **조율이 트랜잭션을 따라 어댑터로 내려왔다.** 그 결과가 셋이다:

  · 어댑터가 도메인 팩토리를 부른다 (`Membership.grant` 를 저장소가 세운다)
  · 어댑터가 도메인 규칙을 SQL 로 진다 (폐기 멱등 가드·전이 판정·연결 가능 판정)
  · 한 저장소가 남의 테이블을 UPDATE 한다 (`release` 가 `nodes` 를, `close` 가 `stores` 를)

셋은 증상이 다르지만 뿌리가 하나다. 이 포트가 그 뿌리를 옮긴다 — 조율이 있어야 할 자리
(도메인 서비스·usecase)에서 트랜잭션을 열 수 있게 되면, 위 셋을 각각 제자리로 돌릴 수 있다.

**쓰는 법.** 실물은 `domain/services/device/hub_service.py` 의 `unassign` 이다 — 아래는 그
자리를 그대로 줄인 것이라, 베껴 쓰기 전에 그쪽을 읽어라.

    with self.unit_of_work:
        self.hub_repository.update(
            store_id=store_id,
            hub_id=hub_id,
            mutate=lambda h: h.release_from_store(now=now),  # 전이는 **콜백 안에서만** 일어난다
        )
        count = self.node_repository.unpair_all(hub_id=hub_id)
    # 블록이 정상 종료하면 커밋, 예외가 나면 롤백

NOTE 엔티티 전이를 콜백 **밖에서** 한 번 더 부르지 마라. U 슬롯은 잠근 행을 저장값 그대로
복원해 `mutate` 를 먹이므로, 블록 밖 인스턴스에 건 전이는 저장되지 않는다(그리고 `now` 를
두 번 읽는 코드로 읽힌다). 조회는 반대다 — R 슬롯은 이 세션에 합류하지 않는 것이 있어
(`hub_repository.find`), 읽어야 하면 블록 밖에서 읽고 값만 들고 들어온다.

블록 안에서 부른 **쓰기** 메서드는 자기 트랜잭션을 새로 열지 않고 이 트랜잭션에 합류한다
(`write_tx`). 그래서 기존 저장소를 한 줄도 안 고치고 감쌀 수 있다 — 전환을 한 슬롯씩 할 수
있다는 뜻이다. 읽기는 `read_tx` 를 쓰는 슬롯만 합류한다.

**커밋을 노출하지 않는다.** `uow.commit()` 같은 메서드를 두지 않는 것은 의도다. `write_tx`
가 존재하는 이유가 "`session.commit()` 을 빠뜨리면 쓴 값이 조용히 사라지고 에러도 안 난다"
였는데, 커밋을 손에 쥐여 주면 그 함정이 한 층 위로 올라올 뿐이다. 정상 종료 = 커밋이다.

NOTE **못 묶는 것이 있다.** `PostgresTelemetryRepository` 는 `Session` 이 아니라
`engine.begin()`(Core Connection)으로 자기 트랜잭션을 연다. 이 경계는 `Session` 을 공유하는
방식이라 그쪽은 **합류하지 않는다** — 같은 `with` 안에 있어도 별도 트랜잭션이다.
세는 명령: `grep -rn "engine.begin()" app/core/adapters/outbound/persistence/*.py`
출력에는 주석 안의 언급도 섞여 나온다 — 실제 호출은 `with self.engine.begin()` 형태다.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class UnitOfWork(Protocol):
    """한 트랜잭션의 수명을 `with` 블록으로 표현하는 경계.

    구현체는 블록 진입에서 트랜잭션을 열고, **정상 종료에서 커밋 · 예외에서 롤백**한다.
    """

    def __enter__(self) -> UnitOfWork:
        """트랜잭션을 연다. **이미 열려 있으면 그 경계에 합류한다.**

        합류한 블록은 커밋하지 않는다 — 커밋도 롤백도 가장 바깥 블록이 한다. 그래서 경계를
        여는 함수를 다른 경계 안에서 그대로 재사용할 수 있고, 부르는 쪽은 자기가 중첩인지
        알 필요가 없다.

        그 대가는 "안쪽 블록이 끝났으니 거기까지 저장됐다"가 거짓이 된다는 것이고,
        `__exit__` 의 rollback-only 규칙이 그것을 갚는다.
        """
        ...

    def defer_constraints(self) -> None:
        """이 경계 안에서는 무결성 검사를 **커밋 시점까지** 미룬다.

        **왜 경계의 일인가.** 미루기의 수명이 정확히 트랜잭션 하나다 — 블록이 끝나면
        원래대로 돌아간다. 그것을 저장소 슬롯에 두면 "이 저장소를 부르면 그 뒤로도 계속
        느슨하다"가 되어 수명이 시그니처와 어긋나고, 미룬 범위가 자기 테이블 밖까지
        걸친다는 사실도 가려진다.

        **오늘 점유자는 하나다** — 기기 용도 전환(`UpdateDeviceUsecase`). 복합 FK
        `(mac_address, node_type) → devices (mac_address, device_type)` 가 양방향으로
        묶여 있어 `devices` 를 먼저 고치든 `nodes` 를 먼저 고치든 **그 순간 위반**이다
        (설계 제약 C6). 두 UPDATE 를 한 문장으로 합칠 방법이 없으므로 검사 시점을 옮기는
        것 말고 길이 없다.

        **평상시 엄격함은 그대로다.** 그 FK 는 `DEFERRABLE INITIALLY IMMEDIATE` 라 부르지
        않은 트랜잭션은 지금처럼 문장마다 즉시 검사한다. 이 호출이 미루는 것은 이 블록
        하나뿐이다.

        NOTE **미룬 위반은 커밋에서 터진다.** 그 시점의 실패는 `with` 블록 밖이라 잡을
        자리가 없고, 번역 없는 `IntegrityError`(500)가 된다. 그러므로 부르는 쪽은
        "커밋 시점에 반드시 앞뒤가 맞는다"를 블록 안에서 스스로 보장해야 한다.

        **경계를 안 열고 부르는 것은 뜻이 없다.** 이 메서드는 `__enter__` 뒤에만 부른다.
        """
        ...

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        """정상 종료면 커밋, 예외면 롤백한다. 예외를 삼키지 않는다.

        **한 번이라도 실패한 구간이 있으면 이 경계는 커밋될 수 없다.** 안쪽 블록이 예외로
        끝났다는 사실은 그 구간이 삼켰더라도 남고, 가장 바깥 블록이 그것을 보고 커밋 대신
        롤백한 뒤 예외를 던진다 — 실패가 조용히 커밋되는 경로를 남기지 않는다.
        """
        ...
