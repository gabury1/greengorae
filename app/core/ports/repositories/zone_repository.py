"""ports · Repository — 존(zones)의 영속 계약.

존 한 엔티티의 영속 계약이 이 파일 하나에 모인다. 몸통은 비어 있다 — 실제 SQL 은 구현
어댑터 `PostgresZoneRepository`(outbound) 가 진다. 표준 CRUD 슬롯은 엔티티당 한 세트라
`AirconRepository` 와 같은 이유로 파일이 갈린다(한 포트에 두 엔티티를 담으면 `find`/`update`
이름이 부딪혀 슬롯화 자체가 성립하지 않는다).

- 여는 슬롯은 create · find · find_all · update · delete 다섯, 그리고 배정 갱신
  원자(`replace_aircons`) 하나다.
- **`find_by` 는 안 연다.** 자연키로 보이는 `(store_id, lower(name))` 은 **부분** UNIQUE 다
  (`uq_zones_store_id_name`, `WHERE status = 'ACTIVE'`) — 접힌 존은 같은 이름으로 여럿
  공존하므로 그 키로 단건을 주장할 수 없다. 그 판정은 산문이 아니라
  `tests/unit/test_orm_conventions.py` 의 `_CONDITIONAL_UNIQUE_INDEXES` 에 등록돼 있다.
- **점유자 없는 슬롯을 선언하지 않는다** — 다음 사람이 집어드는 함정이다. D 슬롯이 지금
  몇 자리인지 인용하기 전에 소스에서 다시 재라:

      grep -rn "^    def delete" app/core/ports/repositories/

**부재를 예외가 아니라 `None`/`False` 로 말한다 — 한시적이다.** 형제 포트
(`AirconRepository.update`)는 같은 자리에서 `AppException(…_NOT_FOUND)` 를 던지고 반환형이
`Optional` 이 아니다. 여기서 그러지 못하는 이유는 하나다: **존 전용 에러코드가 아직
없다**(`ZoneErrorCode` 는 창구 슬라이스에서 선다). 남의 도메인 코드를 빌리면 응답 `code` 에
매장·장비 어휘가 실려 나간다 — `error_handler.py` 가 enum 멤버 이름을 그대로 싣기 때문이다
(근거의 정본은 `domain/models/zone/zone.py` 모듈 docstring). 그래서 이 판에서는 번역을 아예
하지 않고, 부재는 반환값으로 말한다. **에러코드가 선 날 이 슬롯들은 형제 포트와 같은
모양(예외 + 비-Optional 반환)으로 접힌다** — 오늘 호출자가 0이라 그 전환의 비용이 가장 싼
시점이 그때다.

같은 이유로 **`IntegrityError` 도 번역하지 않는다.** 이름 충돌
(`uq_zones_store_id_name`)이 지금 그대로 올라가 무번역 500 이 되는 것은 알고 남긴
자리이고, 창구가 서기 전까지 그 경로를 타는 호출자가 없다. 미리 막고 싶으면 예외가 아니라
**판정**을 쓴다 — `ZoneService.is_name_taken` 이 그 자리다(경쟁은 여전히 DB 제약이 닫는다).
"""

from typing import Callable, Optional, Protocol, Sequence, runtime_checkable
from uuid import UUID

from app.core.domain.models.zone.zone import Zone


# runtime_checkable: 구조적 타이핑(덕 타이핑)이라 어댑터가 명시적 상속 없이도
# 이 계약을 만족하는지 isinstance로 런타임 검증 가능 — DI 배선 시 계약 위반 조기 발견용.
@runtime_checkable
class ZoneRepository(Protocol):
    def create(self, zone: Zone) -> Zone:
        """이미 만들어진 존 엔티티를 저장한다.

        식별자·시각은 엔티티가 들고 온다(오늘의 생성 경로는 `Zone.provision`) — 어댑터가
        `gen_random_uuid()`/`now()` 로 만들지 않는다. `status` 도 마찬가지다: 컬럼에
        `server_default 'ACTIVE'` 가 있지만 이 슬롯은 엔티티 값을 명시한다.

        **값 검사는 이 계약에 없다.** 어떤 팩토리로 세워진 엔티티가 오든 그대로 저장한다 —
        공백뿐인 `name` 도 온 그대로 들어간다(길이 상한을 아직 안 건 이유는 `ZoneRow`
        docstring).

        **반환은 입력 엔티티가 아니라 `RETURNING` 행으로 재구성한 것이다.** 오늘 두 값이
        갈리는 컬럼은 없지만(에어컨의 `numeric(10,2)` 반올림 같은 자리가 zones 엔 없다),
        저장이 정한 값을 응답 계약으로 삼는 모양은 형제 슬롯과 같게 둔다 — 그래야 나중에
        갈리는 컬럼이 생겨도 이 슬롯만 다르게 굴지 않는다.

        Raises:
            sqlalchemy.exc.IntegrityError: 제약 위반이 **번역되지 않고 그대로 전파된다.**
                오늘 걸릴 수 있는 것은 셋이다 — `uq_zones_store_id_name`(같은 매장에 같은
                이름의 ACTIVE 존), `fk_zones_store_id_stores`(없는 매장),
                `ck_zones_status`(어휘 밖 상태). 번역이 없는 근거는 모듈 docstring.
        """
        ...

    def find(self, *, store_id: UUID, zone_id: UUID, for_update: bool = False) -> Optional[Zone]:
        """존 하나를 찾는다. 없으면 None.

        `store_id` 는 **맨 앞·키워드 전용·기본값 없음**이다(fail-open 금지, 인자 순서와
        "엔티티에도 있는 값을 왜 또 받나"의 정본은 store_scope.py). 경계가 맨 앞이라 이
        슬롯의 인자는 전부 키워드 전용이다.

        **`ANY_STORE` arm 이 없다.** 형제 포트(`AirconRepository.find`)는 경계 없는 전역
        조회를 여는데, 그것은 노드→에어컨 역참조라는 실제 내부 경로가 있어서다. 존에는
        오늘 그런 호출자가 0이고, 점유자 없는 arm 을 열면 다음 사람이 그것을 집어들어
        경계를 건너뛴다. 필요해지는 날 `UUID | AnyStore` 로 넓히면 되고, 그 방향은
        호환된다(좁은 쪽에서 넓은 쪽으로).

        `for_update` — `True` 면 잠그는 SELECT 로 읽는다. 세 축은 형제 포트와 같다:
          · **"고칠 셈으로 읽는다"는 뜻이다.** 읽은 값으로 판정해 곧 그 행을 고칠 자리면
            켠다. 끄고 읽으면 두 문장 사이에 남이 그 행을 바꿀 수 있다.
          · **켜면 안 고칠 행도 잠근다.** 판정이 거짓으로 나 쓰기를 안 해도 락은 남는다.
          · **경계 인자와 직교한다** — 잠기는 것은 매치한 그 행이다.

        NOTE **오늘 이 인자는 계약만 열어 둔 것이고, 켜는 호출부가 없다.** 켜도 이
        어댑터에서는 락이 이 슬롯 밖으로 안 이어진다 — 읽기 슬롯이 주변 `UnitOfWork`
        세션에 합류하지 않고 `session_factory()` 를 직접 열어, `with` 가 닫히는 순간 락이
        풀린다(어댑터 클래스 docstring 의 NOTE). **이걸로 창이 닫힌다고 쓰지 마라.**

        NOTE **행이 아직 없는 자리는 이 인자로 안 닫힌다.** 0행을 매치한
        `SELECT … FOR UPDATE` 는 아무것도 잠그지 않아 같은 이름의 동시 INSERT 가 그대로
        지나간다 — 그 경쟁을 닫는 것은 락이 아니라 `uq_zones_store_id_name` 이다.
        """
        ...

    def find_all(self, *, store_id: UUID) -> list[Zone]:
        """그 매장의 존 전부. 접힌(INACTIVE) 존도 포함한다.

        **`for_update` 를 안 받는다.** 목록 슬롯이라 술어가 매장 하나뿐이고, 켜면 그
        매장의 존을 **전부** 커밋까지 쥔다 — 고칠 셈으로 읽는 자리가 아니다(형제 포트의
        `find_all` 도 같은 이유로 안 받는다).

        **선택 필터도 안 연다.** `status` 로 거르고 싶은 화면이 오늘 없다. 여는 날 기본값은
        `UNSET` 이다(`None` 은 SQL NULL 이라 뜻이 다르다 — store_scope.py 의 3어휘 규약).

        정렬은 `created_at` 오름차순이다 — id 가 uuid7 이라 생성순과 같지만, 정렬 키를
        시각으로 두면 나중에 id 체계가 바뀌어도 화면 순서가 안 흔들린다.
        """
        ...

    def update(self, *, store_id: UUID, zone_id: UUID, mutate: Callable[[Zone], None]) -> Optional[Zone]:
        """대상을 잠그고 → 엔티티로 복원해 → `mutate` 를 먹이고 → 통짜로 되쓴다.

        5단계:
          1. `SELECT … WHERE id = :id AND store_id = :store_id FOR UPDATE` —
             **경계 술어를 락 술어에 함께 건다.** 0행이면 즉시 `None`(경계 판정과 갱신
             사이에 TOCTOU 창이 없다).
          2. 잠근 행 → 엔티티 복원. **저장값 그대로** — 표시 판정·관용 강하 금지.
          3. `mutate(entity)`.
          4. 통짜 UPDATE + `RETURNING *`. 갱신 문장에도 매장 술어가 함께 걸린다.
          5. 그 행으로 엔티티를 재구성해 반환.

        `store_id` 는 **맨 앞·키워드 전용·기본값 없음**이다. 쓰기에는 `ANY_STORE` 를
        허용하지 않는다(store_scope.py).

        **`mutate` 계약 — 엔티티 메서드만 부른다.** 콜백이 도는 동안 1단계의 행 락이
        유지된다. 콜백 안에서 저장소를 조회하거나 MQTT 를 발행하면 그 왕복·네트워크
        시간만큼 락이 잡혀 있고, 콜백이 자기 락을 더 잡으면 호출자별로 락 순서가 갈려
        데드락이 난다. 오늘 정당한 콜백은 `Zone.rename`·`Zone.deactivate` 둘이다.

        Returns:
            갱신된 존. 대상이 없거나 타 매장 소유면 `None`(모듈 docstring 의 "부재를
            예외가 아니라 값으로 말한다" — 한시적이다).

        Raises:
            sqlalchemy.exc.IntegrityError: 바뀐 `name` 이 같은 매장의 다른 ACTIVE 존과
                충돌하면(`uq_zones_store_id_name`) 번역 없이 그대로 전파된다.
            그 밖: `mutate` 가 던진 도메인 예외는 그대로 올라가고, UPDATE 는 발행되지 않는다.
        """
        ...

    def delete(self, *, store_id: UUID, zone_id: UUID) -> bool:
        """존을 지운다 — 존을 가리키던 참조를 먼저 풀고, 행 삭제까지 **한 트랜잭션**으로.

        푸는 것은 둘이다: 배정된 에어컨(`aircons.zone_id`)과 그 존에 매달린 피드백
        (`comfort_feedback.zone_id`). 뒤엣것은 **행을 지우지 않고 귀속만 되돌린다** —
        손님이 낸 반응은 존이 사라져도 원장에 남아야 하고, 매장 귀속은
        `comfort_feedback.store_id` 가 계속 진다.

        한 슬롯인 이유는 그 FK 둘이 `ondelete` 없이(= NO ACTION) 걸려 있기 때문이다.
        해제와 행 삭제를 두 트랜잭션으로 가르면 그 사이가 양방향으로 깨진다 — 해제 커밋 후
        DELETE 전에 배정이 끼면 DELETE 가 FK 로 막혀 **번역 없는 500**, DELETE 가 먼저
        들어가면 배정 쪽이 사라진 부모를 가리킨다
        (`AirconRepository.delete` 가 nodes 를 안고 있는 것과 같은 자리·같은 근거).

        **락 순서가 이 슬롯의 성질이다** — 어댑터 docstring 의 `zones → aircons → hubs →
        nodes`. 여기서 zones 를 먼저 잡고 그 다음 aircons 를 만지므로 그 순서의 부분열이다.
        뒤집으면 "에어컨 삭제 ↔ 존 배정" 이 겹치는 순간 `deadlock detected` 가 번역 없는
        500 으로 나간다.

        **접기(`deactivate`)와 다른 동작이다.** 접기는 상태 전이라 `update` 로 가고, 이
        슬롯은 행을 없앤다. 둘 중 무엇을 창구가 부를지는 창구 슬라이스의 판단이다.

        Returns:
            지웠으면 `True`, 대상이 없거나 타 매장 소유면 `False`. 해제된 에어컨 수를 안
            돌려주는 것은 wire 계약이 아직 없어서다 — 형제 슬롯
            (`AirconRepository.delete -> int`)이 `int` 인 것은 라우터가 그 수를
            `{"unpaired_nodes": n}` 으로 내보내기 때문이고, 그런 소비자가 여기엔 없다.

        Raises:
            sqlalchemy.exc.IntegrityError: 여기서 풀지 않는 FK 가 존을 참조하고 있으면
                번역 없이 그대로 전파된다. 그 목록을 재는 명령(head 적용 DB):

                    psql "$TEMPIO_TEST_DATABASE_URL" -c "\\d zones"    # 'Referenced by' 절

                오늘 그 절에 있는 것은 `aircons.zone_id` 와 `comfort_feedback.zone_id`
                둘이고, 이 슬롯이 둘 다 푼다. **여기 셋째가 붙는 날 이 슬롯이 함께 안
                바뀌면 그 매장의 존 삭제가 500 이 된다.**
        """
        ...

    def replace_aircons(
        self, *, store_id: UUID, zone_id: UUID, aircon_ids: Sequence[UUID]
    ) -> Optional[list[UUID]]:
        """존의 에어컨 배정을 **통째로 갈아끼운다** — 해제와 배정을 한 트랜잭션으로.

        **왜 원자 슬롯인가.** 배정 갱신은 두 문장이다 — 지금 이 존에 붙어 있는데 새 목록에
        없는 에어컨을 떼고(`zone_id = NULL`), 새 목록의 에어컨을 붙인다(`zone_id = :zone`).
        그 둘을 호출자가 저장소 슬롯 두 개로 부르면 **사이가 창**이다: 뗀 뒤 붙이기 전에
        요청이 실패하거나 프로세스가 죽으면 그 존은 에어컨이 하나도 없는 상태로 남고, 그
        상태가 정상인지 사고인지 아무도 구별할 수 없다. 자동 제어는 그 사이에 "빈 존"을
        읽는다.

        **부분 성공이 없다.** 목록 중 남의 매장 에어컨이 섞여 있으면 그 행은 매장 술어에
        안 걸려 그냥 안 붙는다 — 예외가 아니다. 그것을 400 으로 만드는 것은 창구의 일이고,
        판정 재료가 이 슬롯의 반환값이다(요청한 것과 실제로 붙은 것의 차집합이 곧 남의
        매장 에어컨이다).

        락 순서는 `zones → aircons` 다(어댑터 docstring 의 정본 `zones → aircons → hubs →
        nodes` 의 부분열). 존 행을 먼저 잠그므로 같은 존에 대한 동시 배정 갱신은 줄을 서고,
        `AirconRepository.delete`(aircons → nodes)와도 AB-BA 가 안 된다.

        Args:
            store_id: 매장 경계. 존과 에어컨 **양쪽** 술어에 들어간다.
            zone_id: 대상 존.
            aircon_ids: 이 존에 있어야 할 에어컨 전량. **빈 목록이면 전부 해제**한다 —
                "아무것도 안 바꾼다"가 아니다. 중복은 무시된다(집합으로 다룬다).

        Returns:
            실제로 이 존에 붙은 에어컨 id 목록. 대상 존이 없거나 타 매장 소유면 `None`.
            빈 목록은 "전부 해제했다"이고 `None` 과 뜻이 다르다.

        Raises:
            sqlalchemy.exc.IntegrityError: 배정이 다른 제약을 건드리면 번역 없이 전파된다.
        """
        ...
