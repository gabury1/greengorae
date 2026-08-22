"""ports · Repository — 존 시간표(`zone_schedules`)의 영속 계약.

한 존의 전환점 목록을 읽고, 통째로 갈아 끼운다. 몸통은 비어 있다 — 실제 SQL 은 구현
어댑터 `PostgresZoneScheduleRepository`(outbound) 가 진다.

**`ZoneRepository` 에 얹지 않는다.** 그 포트가 자기 docstring 에 적어 뒀다 — *"한 포트에 두
엔티티를 담으면 `find`/`update` 이름이 부딪혀 슬롯화 자체가 성립하지 않는다"*. 시간표를 거기
얹으면 `find_all` 이 존 목록인지 전환점 목록인지 이름으로 갈리지 않고, 그 어댑터가 이미 지고
있는 락 순서 규약 위에 시간표 규약이 한 벌 더 올라간다.

- 여는 슬롯은 `find_all` · `replace_all` 둘이다. 표준 CRUD 다섯을 안 연다:
  **전환점 하나를 단건으로 다루는 호출자가 없다.** 화면이 시간표 전체를 쥐고 편집해 통째로
  보내고(D6), 이관도 피드백도 목록 단위로 움직인다. 단건 C/U/D 를 미리 열면 그때부터
  "부분 갱신과 전체 교체가 한 테이블에 공존" 하게 되고, 그 둘이 섞이는 순간 통짜 교체가
  남의 부분 갱신을 지운다. **점유자 없는 슬롯을 선언하지 않는다** — 다음 사람이 집어드는
  함정이다(형제 포트가 같은 문장을 적어 뒀다).
- **자연키가 식별자라 `id` 로 부르는 슬롯이 없다.** PK 가 `(zone_id, iso_weekday, at)` 이고
  채번 `id` 가 없다(D9) — 좌표로 부를 자리가 생기면 그것은 `find_all` 로 읽어 도메인
  (`zone_schedule_service`)이 고르는 모양이지, 여기에 좌표 3개짜리 슬롯이 서는 모양이 아니다.

**경계 인자 규약을 그대로 따른다** — `store_id` 는 **맨 앞·키워드 전용·기본값 없음**이다
(정본은 store_scope.py). 경계가 맨 앞이라 두 슬롯의 인자가 전부 키워드 전용이 된다.
`zone_schedules` 에는 `store_id` 컬럼이 없으므로(D3 — `zones` 조인으로 충분하다) 이 경계는
**`zones` 를 지나서** 걸린다. 그 조인이 곧 경계 술어이고, 빠지면 남의 매장 존의 시간표를
읽고 쓰게 된다.

**`ANY_STORE` arm 이 없다.** 경계 없는 전역 조회를 여는 형제 포트(`AirconRepository`)와
갈리는 자리인데, 근거는 `ZoneRepository` 와 같다 — 오늘 그 호출자가 0이고, 열려 있으면
다음 사람이 그것을 집어들어 경계를 건너뛴다. 5분 틱이 존 축으로 전환점을 긁는 날
(축 3) 그 호출자가 생기고, 그때 `UUID | AnyStore` 로 넓히면 된다(좁은 쪽에서 넓은 쪽으로라
호환된다).

**부재를 예외가 아니라 빈 목록으로 말한다** — 이 층의 계약이고 근거는 `ZoneRepository`
모듈 docstring 과 같다(번역을 지는 자리를 한 층 위로 골랐다). 그 대가가 이 포트에서는 더
날카롭다: **빈 시간표와 존 부재가 둘 다 `[]` 다.** 둘은 뜻이 반대이므로(C3) 가르는 것은
창구다 — `ZoneRepository.find` 로 존 존재를 먼저 확인하고, 없으면 `ZONE_NOT_FOUND`, 있는데
0행이면 빈 시간표다. 그 확인 없이 `replace_all` 만 부르면 **남의 매장 존에 저장했다는
200 응답**이 나간다.

같은 이유로 **`IntegrityError` 도 번역하지 않는다.** 목록 안에 같은 `(iso_weekday, at)` 이
둘 들어오면 `pk_zone_schedules` 가 INSERT 중간에 막아 무번역 500 이 된다 — 흔한 경우를
그 앞에서 잡는 것은 도메인 선판정(`zone_schedule_service.validate_no_conflict`)이고,
그 선판정과 저장 사이는 이 포트가 닫지 않는다.
"""

from typing import Protocol, runtime_checkable
from uuid import UUID

from app.core.domain.models.zone.schedule import ZoneSchedule


# runtime_checkable: 구조적 타이핑(덕 타이핑)이라 어댑터가 명시적 상속 없이도
# 이 계약을 만족하는지 isinstance로 런타임 검증 가능 — DI 배선 시 계약 위반 조기 발견용.
@runtime_checkable
class ZoneScheduleRepository(Protocol):
    def find_all(self, *, store_id: UUID, zone_id: UUID) -> list[ZoneSchedule]:
        """그 존의 전환점 전부. 없으면 빈 목록.

        `store_id` 는 **맨 앞·키워드 전용·기본값 없음**이다(fail-open 금지). 이 테이블에는
        그 컬럼이 없으므로 경계는 `zones` 조인으로 걸린다 — 남의 매장 존이면 0행이다.

        **`for_update` 를 안 받는다.** 목록 슬롯이라 켜면 그 존의 전환점을 **전부** 커밋까지
        쥔다(형제 포트의 `find_all` 이 같은 이유로 안 받는다). 고칠 셈으로 읽는 자리는
        `replace_all` 이고, 그쪽은 자기 안에서 존 행을 잠근다.

        NOTE **이 슬롯은 주변 `UnitOfWork` 경계에 합류한다** — Postgres 구현이 `read_tx()`
        로 연다(`ZoneRepository.find` 의 잠그는 갈래와 같은 예외). 경계 안에서 부르면 그
        트랜잭션의 세션으로 읽고, 밖에서 부르면 자기 세션을 여니 **밖에서 부르는 호출자의
        동작은 안 바뀐다.**

        그 예외를 연 이유는 이 슬롯이 *"고칠 셈으로 읽는"* 자리를 겸해서다 — 되돌리기는
        여기서 읽은 목록을 되짚어 `replace_all` 로 되쓰고, 그 판정이 존 락 밖이면 락은 쓰기만
        줄 세우고 되쓰는 값은 낡은 채라 그 사이에 앉은 남의 저장을 덮는다. 근거의 정본은
        `postgres_zone_schedule_repository` 클래스 docstring 이다. **나머지 읽기 슬롯을
        따라 올리지 마라.**

        **선택 필터도 안 연다.** `iso_weekday` 로 좁히고 싶은 호출자가 오늘 없다 — 존당
        행이 한 자릿수라(본죽 실측 6행) 전량을 읽어 도메인이 고르는 편이 싸고, 요일 필터를
        열면 *"앞선 마지막 전환점"* 판정이 저장소와 도메인 둘로 갈린다. 여는 날 기본값은
        `UNSET` 이다(`None` 은 SQL NULL 이라 뜻이 다르다 — store_scope.py 의 3어휘 규약).

        정렬은 `(iso_weekday, at)` 오름차순이다. 화면이 그 순서로 그리고, 도메인 판정도
        같은 순서를 전제한다 — 정렬을 저장소가 지지 않으면 호출자마다 다시 정렬한다.

        Returns:
            전환점 목록. **빈 목록이 "시간표가 없다" 와 "그 존이 없다" 를 겸한다** —
            가르는 것은 창구다(모듈 docstring 의 C3).
        """
        ...

    def replace_all(
        self, *, store_id: UUID, zone_id: UUID, schedules: list[ZoneSchedule]
    ) -> list[ZoneSchedule]:
        """그 존의 전환점을 **통째로 갈아 끼운다** — 기존 전량 삭제 + 받은 것 전량 삽입.

        부분 갱신이 아니다. 목록에 없는 좌표는 지워진다. 그 모양인 근거는 D6 이고 선례는
        매장 스케줄 저장(`SaveStoreScheduleUsecase` — *"받은 것을 걸러내지 않는다"*)이다.
        전환점 모델이라 존당 행이 한 자릿수여서 전체 교체가 부분 갱신보다 싸고, 무엇보다
        편집 화면이 시간표 전체를 쥐고 있어 "무엇이 지워졌나" 를 서버가 추론할 필요가 없다.

        **삭제와 삽입이 한 트랜잭션이다.** 갈리면 그 사이에 시간표가 **빈 채로** 관측되고,
        삽입이 실패하면 그 매장은 전환점을 잃은 채 남는다 — 발행이 붙는 날(축 3) 그 창은
        곧 "에어컨이 종일 꺼진 하루" 다.

        **좌표의 존 축은 `zone_id` 인자가 정한다.** 넘긴 엔티티가 든 `zone_id` 는 이 컬럼을
        정하지 않는다 — 읽으면 잠근 존 밖으로 행이 앉을 수 있고, 그러면 경계 술어를 통과한
        호출이 남의 존 시간표를 덮는다. 경계와 좌표가 같은 값에서 나와야 그 창이 없다.

        **값 검사는 이 계약에 없다.** 범위(18~30 · 요일 1~7)는 엔티티가 이미 걸었고, 목록
        안 좌표 충돌은 도메인(`zone_schedule_service.validate_no_conflict`)이 선판정한다.
        여기까지 온 충돌은 PK 가 INSERT 중간에 막는다.

        Args:
            schedules: 저장할 전환점 전부. **빈 목록은 "전부 지운다" 는 뜻이다** — 그것이
                존 부재와 같은 결과를 내는 것이 이 슬롯의 함정이고, 존 존재 확인을 창구가
                먼저 하는 이유다(모듈 docstring 의 C3).

        Returns:
            저장된 전환점 — 입력 목록이 아니라 `RETURNING` 행으로 재구성한 것이다
            (형제 포트의 C 슬롯과 같은 모양). 대상 존이 없거나 남의 매장 것이면 아무것도
            지우지 않고 아무것도 넣지 않은 채 빈 목록이다.

        Raises:
            sqlalchemy.exc.IntegrityError: 제약 위반이 **번역되지 않고 그대로 전파된다.**
                오늘 걸릴 수 있는 것은 셋이다 — `pk_zone_schedules`(목록 안에 같은
                `(iso_weekday, at)` 이 둘), `ck_zone_schedules_weekday`,
                `ck_zone_schedules_temp`. 번역이 없는 근거는 모듈 docstring.
        """
        ...
