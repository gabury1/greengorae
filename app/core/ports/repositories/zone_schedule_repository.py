"""ports · Repository — 존 시간표(`zone_schedules`)의 영속 계약."""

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

        그 예외를 연 이유는 **경계 안에서 방금 쓴 것을 되읽는 호출자**가 있어서다 — 시간표
        편집은 편집을 전부 적용한 뒤 같은 경계 안에서 이 슬롯으로 그 존의 전량을 읽어 응답에
        싣는다. 자기 세션을 열면 그 세션은 다른 트랜잭션이라 아직 커밋되지 않은 편집을 못 보고,
        응답이 **저장 전 시간표**를 말한다(`read_tx` 헬퍼 docstring 의 그 자리다).

        NOTE **이 합류가 존 락을 주지는 않는다.** 락을 잡는 것은 아래 세 슬롯의 첫 단계이지
        경계가 아니다 — 그래서 *"무엇을 고칠지"* 를 이 목록으로 정하는 호출자(확장)는 경계
        안에서 읽어도 그 판정이 락 밖이다. 그 창을 닫는 자리는 이 슬롯이 아니라 `update` 의
        콜백이고(락이 잡은 값을 그 안에서 다시 본다), 확장이 실제로 그렇게 한다. 근거의
        정본은 `postgres_zone_schedule_repository` 클래스 docstring이다.
        **나머지 읽기 슬롯을 따라 올리지 마라.**

        **선택 필터를 안 연다.** `iso_weekday` 로 좁히고 싶은 호출자가 오늘 없다 — 존당
        행이 한 자릿수라(고객 매장 실측 6행) 전량을 읽어 도메인이 고르는 편이 싸고, 요일 필터를
        열면 *"앞선 마지막 전환점"* 판정이 저장소와 도메인 둘로 갈린다. 여는 날 기본값은
        `UNSET` 이다(`None` 은 SQL NULL 이라 뜻이 다르다 — store_scope.py 의 3어휘 규약).

        정렬은 `(iso_weekday, at)` 오름차순이다. 화면이 그 순서로 그리고, 도메인 판정도
        같은 순서를 전제한다 — 정렬을 저장소가 지지 않으면 호출자마다 다시 정렬한다.

        Returns:
            전환점 목록. **빈 목록이 "시간표가 없다" 와 "그 존이 없다" 를 겸한다** —
            가르는 것은 창구다(모듈 docstring).
        """
        ...

    def find_on_weekday_for_stores(self, *, store_ids: list[UUID], iso_weekday: int) -> list[ZoneSchedule]:
        """여러 매장의 존 전부가 그 요일에 가진 전환점. 없으면 빈 목록.

        5분 틱이 매장 묶음마다 한 번 부른다 — 존마다 `find_all` 을 부르면 왕복이 존 수만큼
        는다. 요일로만 좁힌다: *"앞선 마지막 전환점"* 판정은 그대로 도메인
        (`ZoneScheduleService.runs_of`)이 진다.

        경계는 `find_all` 과 같이 `zones` 조인으로 걸린다 — `store_ids` 밖 매장의 존은 안
        나온다. 주변 `UnitOfWork` 에 합류하지 않는다(틱은 경계 밖에서 읽는다).

        Returns:
            전환점 목록. 차례는 `(zone_id, at)` 오름차순이다.
        """
        ...

    def create(
        self,
        *,
        store_id: UUID,
        zone_id: UUID,
        schedule: ZoneSchedule,
        mutate: Callable[[ZoneSchedule], ZoneSchedule] | None = None,
    ) -> ZoneSchedule | None:
        """없던 좌표에 전환점 하나를 세운다.

        **값 규칙을 안 잰다** — 요일·설정 온도 범위는 `schedule` 이 이미 만들어졌다는 사실이
        증거다(`ZoneSchedule` 생성자가 그 검증을 진다). 여기 오는 것은 통과한 엔티티뿐이다.

        **`schedule.zone_id` 를 안 믿는다.** 좌표의 존 축은 인자 `zone_id` 가 정한다 —
        엔티티가 든 값과 갈리면 경계를 지난 것이 인자이므로 그쪽이 옳다(형제 포트들이 같은
        규약을 적어 뒀다).

        **`mutate` 는 존 락 뒤에 선다.** 세울 값이 *"락 안에서 읽은 지금 시간표"* 에 달린
        호출자가 그것을 여기서 정한다 — 밖에서 미리 정하면 그 사이에 저장된 편집을 못 본
        절대값이 INSERT 로 나간다(형제 슬롯 `update` 의 콜백과 같은 근거). 콜백이 예외를
        내면 INSERT 는 발행되지 않는다.

        **콜백은 새 인스턴스를 돌려준다**(S3). `ZoneSchedule` 이 `frozen=True` 라(그 모듈
        docstring) 콜백이 받은 엔티티를 제자리에서 못 고친다 — 검증을 마친 새
        `ZoneSchedule` 을 만들어 반환하면 그것으로 INSERT 가 나간다.

        Args:
            store_id: 경계. `zones` 조인으로 걸린다 — 남의 매장 존이면 아무것도 안 저장된다.
            zone_id: 전환점이 매달릴 존.
            schedule: 세울 전환점. 좌표(`iso_weekday`·`at`)와 값(`setpoint_c`·`rule`)을 든다.
            mutate: 존 락을 잡은 뒤, INSERT 전에 세울 값을 다시 정하는 콜백 — 받은
                엔티티를 참고해 **새 인스턴스를 반환**한다. 안 넘기면 받은 엔티티가 그대로
                저장된다.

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
        mutate: Callable[[ZoneSchedule], ZoneSchedule],
    ) -> ZoneSchedule | None:
        """대상 좌표를 잠그고 → 엔티티로 복원해 → `mutate` 로 갈아 끼우고 → 통짜로 되쓴다.

        5단계다(형제 포트들과 같은 모양):
          1. `SELECT … WHERE (zone_id, iso_weekday, at) = (…) FOR UPDATE` — 경계 술어는
             `zones` 조인이다. 0행이면 즉시 `None`.
          2. 잠근 행 → 엔티티 복원. **저장값 그대로** — 표시 판정 금지.
          3. `entity = mutate(entity)` — 콜백이 돌려준 새 인스턴스로 갈아 끼운다.
          4. 통짜 UPDATE. **좌표 컬럼까지 SET 한다** — 시각을 옮기는 편집이 이 슬롯을 탄다.
          5. 재구성해 반환.

        **무엇이 옳은지는 새 인스턴스 구성이 판정한다.** 콜백이 `setpoint_c` 에 범위 밖
        값을 주거나 `kind`·`setpoint_c`·`rule` 짝이 어긋나면 `ZoneSchedule` 생성자가 그
        자리에서 거절하고, UPDATE 는 발행되지 않는다. 이 슬롯은 그 판정의 사본을 SET 절에
        두지 않는다.

        **좌표를 바꾸는 콜백이 정상이다.** `lambda s: _with(s, at=time(6, 50))`(테스트
        헬퍼 — 새 인스턴스를 구성해 돌려준다)가 *"07:00 전환점을 06:50 으로 옮긴다"* 이고,
        지우고 다시 세우는 것으로 대신하지 않는다 — 그러면 같은 사건이 이력 두 줄이 되어
        추적 화면이 한 줄로 못 그린다.

        **왜 제자리 대입(`setattr`)이 아니라 새 인스턴스인가(S3).** `ZoneSchedule` 이
        `frozen=True` 라 대입 통로 자체가 없다 — `kind`·`setpoint_c`·`rule` 세 칸의 짝을
        지키는 교차 검증자가 `validate_assignment` 아래에서 돌면, 대입을 먼저 저장하고
        나서 거절해 거절 뒤에도 인스턴스가 깨진 채 남을 수 있다(`ZoneSchedule` 모듈
        docstring). 새 인스턴스 구성은 실패하면 그 인스턴스 자체가 존재하지 않아 그
        창이 없다.

        Args:
            store_id: 경계.
            zone_id, iso_weekday, at: **고칠 전환점의 지금 좌표.** 콜백이 반환한 새
                인스턴스의 좌표가 다르면 그 값이 새 좌표이고, 이 인자들은 어디를 잠글지를
                말한다.
            mutate: 잠근 엔티티를 참고해 **새 인스턴스를 반환**하는 콜백.

        Returns:
            고쳐진 전환점 — 저장소가 되읽어 준 것이다. **그 좌표가 없거나 남의 매장 존이면
            `None`.**

        Raises:
            ValueError: 콜백이 옮긴 좌표에 다른 전환점이 이미 있으면.
        """
        ...

    def delete(self, *, store_id: UUID, zone_id: UUID, iso_weekday: int, at: time) -> ZoneSchedule | None:
        """그 좌표의 전환점을 지우고, **지워진 전환점을 되읽어 준다.**

        **하드 삭제다.** 형제 표들이 예정된 것의 취소를 소프트로 하는 것(D5)과 갈리는데,
        전환점은 *"예약"* 이 아니라 시간표의 한 점이고 지워진 사실 자체는 이력
        (`zone_schedule_changes`)이 든다 — 되돌릴 값이 거기 있으므로 행을 남길 이유가 없다.

        **지운 값을 이 슬롯이 낸다.** 이력의 `before_c` 는 지워진 값이라 부르는 쪽이 그것을
        알아야 하는데, 밖에서 미리 읽으면 그 읽기가 **존 락 앞**이다 — 락은 이 슬롯의 첫
        단계(`_lock_zone`)가 잡으므로, 지우는 것이 요청의 첫 편집이면 미리 읽기와 지우는
        문장 사이에 남의 저장이 들어온다. 지우는 문장이 `RETURNING` 으로 되읽으면 그 창이
        아예 없다 — 읽은 값이 곧 지워진 행이다. 형제 슬롯 `update` 가 콜백으로 잠근 값을
        낚아채는 것과 같은 근거이고, 여기서 콜백을 안 쓰는 것은 **고칠 것이 없어서**다:
        건네줄 일만 있는 자리에 콜백을 두면 부르는 쪽이 값을 받아 두는 껍데기를 쓴다.

        **지운 뒤 그 시각 구간은 사라지지 않는다.** 앞선 전환점의 값이 이어진다(전환점
        모델의 성질이고, 그 판정은 `zone_schedule_service.run_of` 가 진다).

        Args:
            store_id: 경계.
            zone_id, iso_weekday, at: 지울 전환점의 좌표.

        Returns:
            지워진 전환점 — 지우는 문장이 되읽어 준 것이다. **그 좌표가 없거나 남의 매장
            존이면 `None`** — 둘을 안 가른다(부재는 부재다).
        """
        ...
