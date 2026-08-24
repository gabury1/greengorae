"""ports · Repository — 존 시간표(`zone_schedules`)의 영속 계약.

**저장 단위는 전환점 하나다.** 목록을 읽고, 한 점을 세우고, 한 점을 고치고, 한 점을 지운다.
몸통은 비어 있다 — 실제 SQL 은 구현 어댑터 `PostgresZoneScheduleRepository`(outbound) 가 진다.

**`ZoneRepository` 에 얹지 않는다.** 그 포트가 자기 docstring 에 적어 뒀다 — *"한 포트에 두
엔티티를 담으면 `find`/`update` 이름이 부딪혀 슬롯화 자체가 성립하지 않는다"*. 시간표를 거기
얹으면 `find_all` 이 존 목록인지 전환점 목록인지 이름으로 갈리지 않고, 그 어댑터가 이미 지고
있는 락 순서 규약 위에 시간표 규약이 한 벌 더 올라간다.

## 왜 통짜 교체가 아니라 행 단위인가

호출자 셋 중 **둘이 한 점만 건드린다** — 피드백 조정은 지금 구간의 설정 온도 하나, 확장은
같은 값이던 형제 구간들이다. 통짜 교체면 그 둘이 정수 하나를
바꾸려고 존 전량을 읽고·다시 세우고·다시 쓰고, 그러고 나서 **무엇이 바뀌었는지를 다시
알아내야** 한다(교체 전후 목록 대조). 이미 아는 것을 잊었다가 되찾는 구조다.

셋째인 운영자 편집만 화면 전체를 쥐지만, 그쪽도 *"이 칸들을 이렇게 고쳤다"* 를 보내면 된다 —
한 요청이 한 묶음(`group_id`)이고 그 안에서 이 슬롯들이 차례로 불린다.

**시각 편집은 `update` 다.** `at` 이 PK 안에 있어도 UPDATE 로 바꾼다 — 지우고 다시 세우면
같은 사건이 이력 두 줄이 되고, 추적 화면이 *"옮겼다"* 를 한 줄로 못 그린다.

**낙관적 락이 아직 없다.** 두 사람이 같은 좌표를 동시에 고치면 뒤엣것이 이긴다. 통짜 교체
시절에는 이것이 *"다른 요일을 편집해도 통째로 진다"* 였는데, 행 단위가 되면서 겹치는 범위가
그 좌표 하나로 줄었다. 편집자가 여럿이 되는 날 `updated_at` 조건을 얹는다.

**경계 인자 규약을 그대로 따른다** — `store_id` 는 **맨 앞·키워드 전용·기본값 없음**이다
(정본은 store_scope.py). `zone_schedules` 에는 `store_id` 컬럼이 없으므로(D3 — `zones`
조인으로 충분하다) 이 경계는 **`zones` 를 지나서** 걸린다. 그 조인이 곧 경계 술어이고,
빠지면 남의 매장 존의 시간표를 읽고 쓰게 된다.

**`ANY_STORE` arm 이 없다.** 경계 없는 전역 조회를 여는 형제 포트(`AirconRepository`)와
갈리는 자리인데, 근거는 `ZoneRepository` 와 같다 — 오늘 그 호출자가 0이고, 열려 있으면
다음 사람이 그것을 집어들어 경계를 건너뛴다. 5분 틱이 존 축으로 전환점을 긁는 날
(축 3) 그 호출자가 생기고, 그때 `UUID | AnyStore` 로 넓히면 된다(좁은 쪽에서 넓은 쪽으로라
호환된다).

## 부재는 값으로, 규칙 위반은 예외로

**부재를 예외가 아니라 값으로 말한다** — 이 층의 계약이고 근거는 `ZoneRepository` 모듈
docstring 과 같다(번역을 지는 자리를 한 층 위로 골랐다). 그 대가가 이 포트에서는 더
날카롭다: **빈 시간표와 존 부재가 둘 다 `[]` 다.** 둘은 뜻이 반대이므로(C3) 가르는 것은
창구다 — `ZoneRepository.find` 로 존 존재를 먼저 확인하고, 없으면 `ZONE_NOT_FOUND`, 있는데
0행이면 빈 시간표다.

**좌표 충돌은 예외다.** 없는 좌표에 세우려다 이미 있거나(`create`), 옮긴 자리가 차 있으면
(`update`) `pk_zone_schedules` 가 막는다. 그 실패는 부재가 아니라 **사장님이 실제로 하는
편집**이라(같은 시각에 전환점 둘) 값으로 접으면 성공과 안 갈린다. 어댑터가 그것을
`ValueError` 로 옮기고, 채널 어휘로 바꾸는 것은 창구다.
"""

from datetime import time
from typing import Callable, Protocol, runtime_checkable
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
        아래 세 슬롯이고, 그쪽은 각자 자기 행을 잠근다.

        NOTE **이 슬롯은 주변 `UnitOfWork` 경계에 합류한다** — Postgres 구현이 `read_tx()`
        로 연다(`ZoneRepository.find` 의 잠그는 갈래와 같은 예외). 경계 안에서 부르면 그
        트랜잭션의 세션으로 읽고, 밖에서 부르면 자기 세션을 여니 **밖에서 부르는 호출자의
        동작은 안 바뀐다.**

        그 예외를 연 이유는 이 슬롯이 *"고칠 셈으로 읽는"* 자리를 겸해서다 — 운영자 편집은
        경계 안에서 이것을 불러 지울 전환점의 값을 읽고(이력의 `before_c`), 확장은 여기서 읽은
        목록으로 무엇을 고칠지 정한다. 그 판정이 존 락 밖이면 락은 쓰기만 줄 세우고 판정
        재료는 낡은 채다. 근거의 정본은 `postgres_zone_schedule_repository`
        클래스 docstring 이다. **나머지 읽기 슬롯을 따라 올리지 마라.**

        **선택 필터를 안 연다.** `iso_weekday` 로 좁히고 싶은 호출자가 오늘 없다 — 존당
        행이 한 자릿수라(본죽 실측 6행) 전량을 읽어 도메인이 고르는 편이 싸고, 요일 필터를
        열면 *"앞선 마지막 전환점"* 판정이 저장소와 도메인 둘로 갈린다. 여는 날 기본값은
        `UNSET` 이다(`None` 은 SQL NULL 이라 뜻이 다르다 — store_scope.py 의 3어휘 규약).

        정렬은 `(iso_weekday, at)` 오름차순이다. 화면이 그 순서로 그리고, 도메인 판정도
        같은 순서를 전제한다 — 정렬을 저장소가 지지 않으면 호출자마다 다시 정렬한다.

        Returns:
            전환점 목록. **빈 목록이 "시간표가 없다" 와 "그 존이 없다" 를 겸한다** —
            가르는 것은 창구다(모듈 docstring).
        """
        ...

    def create(self, *, store_id: UUID, zone_id: UUID, schedule: ZoneSchedule) -> ZoneSchedule | None:
        """없던 좌표에 전환점 하나를 세운다.

        **값 규칙을 안 잰다** — 요일·설정 온도 범위는 `schedule` 이 이미 만들어졌다는 사실이
        증거다(`ZoneSchedule` 생성자가 그 검증을 진다). 여기 오는 것은 통과한 엔티티뿐이다.

        **`schedule.zone_id` 를 안 믿는다.** 좌표의 존 축은 인자 `zone_id` 가 정한다 —
        엔티티가 든 값과 갈리면 경계를 지난 것이 인자이므로 그쪽이 옳다(형제 포트들이 같은
        규약을 적어 뒀다).

        Args:
            store_id: 경계. `zones` 조인으로 걸린다 — 남의 매장 존이면 아무것도 안 저장된다.
            zone_id: 전환점이 매달릴 존.
            schedule: 세울 전환점. 좌표(`iso_weekday`·`at`)와 값(`setpoint_c`)을 든다.

        Returns:
            저장된 전환점 — 보낸 것이 아니라 저장소가 되읽어 준 것이다.
            **존이 없거나 남의 매장 것이면 `None`.**

        Raises:
            ValueError: 그 좌표에 전환점이 이미 있으면. 부재와 갈라 쓰는 이유는 모듈
                docstring 을 보라 — 창구가 409 로 옮긴다.
        """
        ...

    def update(
        self,
        *,
        store_id: UUID,
        zone_id: UUID,
        iso_weekday: int,
        at: time,
        mutate: Callable[[ZoneSchedule], None],
    ) -> ZoneSchedule | None:
        """대상 좌표를 잠그고 → 엔티티로 복원해 → `mutate` 를 먹이고 → 통짜로 되쓴다.

        5단계다(형제 포트들과 같은 모양):
          1. `SELECT … WHERE (zone_id, iso_weekday, at) = (…) FOR UPDATE` — 경계 술어는
             `zones` 조인이다. 0행이면 즉시 `None`.
          2. 잠근 행 → 엔티티 복원. **저장값 그대로** — 표시 판정 금지.
          3. `mutate(entity)`.
          4. 통짜 UPDATE. **좌표 컬럼까지 SET 한다** — 시각을 옮기는 편집이 이 슬롯을 탄다.
          5. 재구성해 반환.

        **무엇이 옳은지는 엔티티가 판정한다.** 콜백이 `setpoint_c` 에 범위 밖 값을 대입하면
        `ZoneSchedule` 의 필드 검증이 그 자리에서 거절하고(그 모델은 `validate_assignment`
        가 켜져 있다), UPDATE 는 발행되지 않는다. 이 슬롯은 그 판정의 사본을 SET 절에 두지
        않는다.

        **좌표를 바꾸는 콜백이 정상이다.** `lambda s: setattr(s, "at", time(6, 50))` 이
        *"07:00 전환점을 06:50 으로 옮긴다"* 이고, 지우고 다시 세우는 것으로 대신하지
        않는다 — 그러면 같은 사건이 이력 두 줄이 되어 추적 화면이 한 줄로 못 그린다.

        Args:
            store_id: 경계.
            zone_id, iso_weekday, at: **고칠 전환점의 지금 좌표.** 콜백이 좌표를 바꾸면
                그 값이 새 좌표이고, 이 인자들은 어디를 잠글지를 말한다.
            mutate: 잠근 엔티티를 제자리에서 고치는 콜백. 반환값을 안 본다.

        Returns:
            고쳐진 전환점 — 저장소가 되읽어 준 것이다. **그 좌표가 없거나 남의 매장 존이면
            `None`.**

        Raises:
            ValueError: 콜백이 옮긴 좌표에 다른 전환점이 이미 있으면.
        """
        ...

    def delete(self, *, store_id: UUID, zone_id: UUID, iso_weekday: int, at: time) -> bool:
        """그 좌표의 전환점을 지운다.

        **하드 삭제다.** 형제 표들이 예정된 것의 취소를 소프트로 하는 것(D5)과 갈리는데,
        전환점은 *"예약"* 이 아니라 시간표의 한 점이고 지워진 사실 자체는 이력
        (`zone_schedule_changes`)이 든다 — 되돌릴 값이 거기 있으므로 행을 남길 이유가 없다.

        **지운 뒤 그 시각 구간은 사라지지 않는다.** 앞선 전환점의 값이 이어진다(전환점
        모델의 성질이고, 그 판정은 `zone_schedule_service.run_of` 가 진다).

        Args:
            store_id: 경계.
            zone_id, iso_weekday, at: 지울 전환점의 좌표.

        Returns:
            지웠으면 `True`. **그 좌표가 없거나 남의 매장 존이면 `False`** — 둘을 안
            가른다(부재는 부재다). 가를 필요가 생기면 창구가 `find_all` 로 먼저 본다.
        """
        ...
