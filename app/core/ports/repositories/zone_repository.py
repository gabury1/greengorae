"""ports · Repository — 존(zones)의 영속 계약.

존 한 엔티티의 영속 계약이 이 파일 하나에 모인다. 몸통은 비어 있다 — 실제 SQL 은 구현
어댑터 `PostgresZoneRepository`(outbound) 가 진다. 표준 CRUD 슬롯은 엔티티당 한 세트라
`AirconRepository` 와 같은 이유로 파일이 갈린다(한 포트에 두 엔티티를 담으면 `find`/`update`
이름이 부딪혀 슬롯화 자체가 성립하지 않는다).

- 여는 슬롯은 create · find · find_all · update · delete 다섯이다.
- **에어컨 배정은 이 포트에 없다.** 존↔에어컨은 1:N 이고 그 관계를 지는 것은
  `aircons.zone_id` 컬럼 하나라(관계 테이블이 없다), 배정은 그 테이블 정본
  (`AirconRepository.update`)의 통짜 UPDATE 한 문장으로 끝난다 — 문장이 하나면 그 자체로
  원자적이라 여기에 원자 슬롯을 둘 이유가 없고, 두면 존 저장소가 남의 테이블을 쓰기
  경로로 만지게 된다. `delete` 가 그 컬럼을 푸는 것은 예외이고 근거는 그 슬롯 docstring
  이다(FK 가 NO ACTION 이라 해제와 행 삭제를 가르면 그 사이가 깨진다).
- **`find_by` 는 안 연다.** 자연키로 보이는 `(store_id, lower(name))` 은 **부분** UNIQUE 다
  (`uq_zones_store_id_name`, `WHERE status = 'ACTIVE'`) — 접힌 존은 같은 이름으로 여럿
  공존하므로 그 키로 단건을 주장할 수 없다. 그 판정은 산문이 아니라
  `tests/unit/test_orm_conventions.py` 의 `_CONDITIONAL_UNIQUE_INDEXES` 에 등록돼 있다.
- **점유자 없는 슬롯을 선언하지 않는다** — 다음 사람이 집어드는 함정이다. D 슬롯이 지금
  몇 자리인지 인용하기 전에 소스에서 다시 재라:

      grep -rn "^    def delete" app/core/ports/repositories/

**부재를 예외가 아니라 `None`/`False` 로 말한다 — 이 층의 계약이다.** 형제 포트
(`AirconRepository.update`)는 같은 자리에서 `AppException(…_NOT_FOUND)` 를 던지고 반환형이
`Optional` 이 아니다. 여기가 그 모양을 안 따르는 이유는 **어휘가 없어서가 아니다** —
`ZoneErrorCode` 는 창구 슬라이스에서 섰고 다섯 멤버 전부 운영에서 쓰인다. 부재를 그 어휘로
옮기는 자리를 **한 층 위(유즈케이스)** 로 골랐기 때문이다: 포트가 던지기 · 라우터가 던지기 ·
창구가 던지기 셋 중 마지막을 골랐고, 근거의 정본은
`application/zone/get_zone_detail_usecase.py` 모듈 docstring 이다. 그 선택을 붙잡아 두는
래칫은 `tests/unit/test_zone_repository_contract.py` 의 `TestAbsenceIsAValueNotAnException`
이다. **이 슬롯들을 형제 포트 모양으로 접는 일은 오늘 안 한다** — 접으려면 슬롯 다섯 ·
어댑터 · conftest 대역 · 그 계약 테스트를 한 판에 뒤집어야 하고, 그 대가로 사는 것이 없다.

같은 이유로 **`IntegrityError` 도 번역하지 않는다.** 이름 충돌
(`uq_zones_store_id_name`)이 지금 그대로 올라가 무번역 500 이 되는 것은 알고 남긴 자리다.
**그 경로에 호출자가 이미 있다** — 존 창구 라우트 일곱이 라이브고 `create`·`update` 를 타는
유즈케이스가 그 앞에 선다. 흔한 충돌이 500 으로 안 나가는 것은 이 층이 아니라 창구의
**선판정** 덕이다: `ZoneService.is_name_taken` 을 `CreateZoneUsecase`·`UpdateZoneUsecase` 가
불러 `ZoneErrorCode.ZONE_NAME_TAKEN`(409)으로 접는다. 남는 것은 그 선판정과 저장 사이의
경쟁이고, 그 창은 좁지만 **안 닫혔다** — 닫는 것은 여전히 DB 제약이며 그때 나가는 응답이
무번역 500 이다.
"""

from typing import Callable, Optional, Protocol, runtime_checkable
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

        NOTE **켜면 락이 주변 `UnitOfWork` 경계까지 이어진다.** 잠그는 갈래만
        `read_tx()` 로 열기 때문이다 — 주변 세션이 있으면 빌려 써서, 락이 그 경계가
        커밋(또는 롤백)할 때까지 산다. 이 파일의 다른 읽기 슬롯은 그렇지 않다(합류하지
        않는다) — 예외를 이 갈래에만 연 근거는 어댑터 클래스 docstring 이 진다.

        **경계 없이 켜면 아무 창도 안 닫는다.** 주변 세션이 없으면 `read_tx()` 가 자기
        세션을 열고, `with` 가 닫히는 순간 락이 풀린다. 그러니 이 인자로 창을 닫으려면
        `with unit_of_work:` **안에서** 불러야 한다 — 오늘의 유일한 호출부
        (`RevertScheduleChangeUsecase`)가 그 모양이다.

        **강도는 `FOR NO KEY UPDATE` 다.** 존 행을 고치려는 것이 아니라 **자물쇠로 쓰는**
        호출부라, 같은 존을 잠그는 형제 슬롯(`ZoneScheduleRepository.replace_all` ·
        `ZoneOperationModeRepository.schedule`)과 같은 강도여야 한다. `FOR UPDATE` 로
        올리면 자식 FK INSERT 가 잡는 `FOR KEY SHARE` 와 부딪혀 데드락이 난다(근거와 실측은
        `postgres_zone_schedule_repository` 모듈 docstring 의 "락 강도").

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
        데드락이 난다. 오늘 정당한 콜백은 `Zone.rename`·`Zone.activate`·`Zone.deactivate` 셋이다.

        Returns:
            갱신된 존. 대상이 없거나 타 매장 소유면 `None` — 그것을 `ZONE_NOT_FOUND` 로
            옮기는 것은 창구다(모듈 docstring 의 "부재를 예외가 아니라 값으로 말한다").

        Raises:
            sqlalchemy.exc.IntegrityError: 바뀐 `name` 이 같은 매장의 다른 ACTIVE 존과
                충돌하면(`uq_zones_store_id_name`) 번역 없이 그대로 전파된다.
            그 밖: `mutate` 가 던진 도메인 예외는 그대로 올라가고, UPDATE 는 발행되지 않는다.
        """
        ...

    def delete(self, *, store_id: UUID, zone_id: UUID) -> bool:
        """존을 지운다 — 존을 가리키던 참조를 먼저 풀고, 행 삭제까지 **한 트랜잭션**으로.

        푸는 것은 넷이다. 셋은 **행을 지우지 않고 귀속만 되돌린다**(`zone_id` → NULL) —
        배정된 에어컨(`aircons.zone_id`) · 그 존에 매달린 피드백
        (`comfort_feedback.zone_id`) · 시간표 변경 이력(`zone_schedule_changes.zone_id`).
        뒤 둘은 존이 사라져도 원장에 남아야 하고, 매장 귀속은 각자의 `store_id` 가 계속
        진다. 넷째(`zone_operation_modes.zone_id`)만 **행째 지운다** — 그 표에는 `store_id`
        가 없어 귀속을 비우면 아무 축으로도 안 읽히는 행이 남고, 그 행은 이력이 아니라
        *지금 이 존이 무엇으로 도나* 를 정하는 판정 입력이다(근거의 정본은 어댑터의 그 슬롯
        docstring). 다섯째 참조 `zone_schedules.zone_id` 는 **CASCADE 라 이 슬롯에 문장이
        없다** — 시간표는 존이 없으면 무의미해 DB 가 함께 지운다.

        한 슬롯인 이유는 그 FK 넷이 `ondelete` 없이(= NO ACTION) 걸려 있기 때문이다.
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

                오늘 그 절에 있는 것은 다섯이다 — `aircons.zone_id` ·
                `comfort_feedback.zone_id` · `zone_operation_modes.zone_id` ·
                `zone_schedule_changes.zone_id` (넷 다 NO ACTION) 과
                `zone_schedules.zone_id`(CASCADE). 앞 넷은 이 슬롯이 전부 풀고, 마지막
                하나는 DB 가 진다. **여기 여섯째가 붙는 날 이 슬롯이 함께 안 바뀌면 그
                매장의 존 삭제가 500 이 된다** — 그 짝을 산문 밖에서 붙잡는 래칫은
                `tests/unit/test_zone_repository_contract.py` 의
                `TestEveryZoneReferenceIsReleased` 다.
        """
        ...
