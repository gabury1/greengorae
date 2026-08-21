"""존 시간표 변경 이력(`zone_schedule_changes`)의 영속 계약.

바뀐 전환점 한 묶음을 남기고, 되돌릴 묶음을 찾아 읽는다. 몸통은 비어 있다 — 실제 SQL 은
구현 어댑터 `PostgresZoneScheduleChangeRepository`(outbound) 가 진다.

**`ZoneScheduleRepository` 에 얹지 않는다.** 다른 표이고 무엇보다 **수명이 반대**다 —
시간표는 통짜 교체라 매 저장마다 전량이 지워지고 다시 앉는 자리인데, 이력은 한 번 앉으면
안 바뀌고 안 지워진다. 한 포트에 담으면 `replace_all` 과 `record` 가 같은 테이블을 뜻하는
것처럼 읽히고, 그 오해 위에서 *"교체하면서 이력도 갈아 끼운다"* 는 구현이 나온다. 형제
포트(`ZoneOperationModeRepository`)가 같은 자리에 같은 문장을 적어 뒀다.

- 여는 슬롯은 `record` · `find_by_group` · `find_latest_group` 셋이다. 표준 CRUD 다섯을
  안 연다: **이력은 낸 뒤로 안 바뀐다.** `update`·`delete` 는 점유자가 있을 수 없고
  (되돌리기도 원본을 고치지 않고 `REVERT` 행을 새로 남긴다), 단건 `find` 는 되돌리기가
  **묶음째** 움직여서 점유자가 없다. **점유자 없는 슬롯을 선언하지 않는다** — 형제 포트가
  같은 문장을 적어 뒀고, 여기서는 특히 `delete` 가 위험하다: 열려 있으면 다음 사람이
  *"되돌렸으니 원본을 지운다"* 로 집어들고, 그러면 *"이건 이미 되돌렸다"* 는 상태를 가질
  데가 사라져 같은 묶음이 두 번 물린다.
- **`record` 가 목록을 받는다.** 확장이 만드는 것은 행 하나가 아니라 같은 `group_id` 를 든
  여러 행이고, 그것들이 한 문장으로 앉아야 묶음이 반쯤 남는 상태가 없다. 단건은 길이 1인
  목록이다 — 단건 슬롯을 따로 열면 되돌리기 코드가 갈래 둘이 된다.

**경계 인자는 `find_by_group` 에만 있다.** 셋을 한 잣대로 안 맞춘 것이 이 포트의 결정이고,
근거는 슬롯마다 *"무엇이 그 호출을 좁히나"* 가 다르기 때문이다.

- `find_by_group` 은 **클라이언트가 준 `group_id` 하나가 유일한 손잡이**다(되돌리기 창구의
  경로 인자). 그 값을 그대로 술어로 쓰면 남의 매장 묶음을 읽어 되돌리는 길이 열린다 —
  이 표에는 `store_id` 컬럼이 실재하므로(`comfort_feedback` 과 같은 패턴) 경계를 한 컬럼
  술어로 걸 수 있고, 걸 수 있는데 안 거는 것은 fail-open 이다. 그래서 **맨 앞·키워드
  전용·기본값 없음**이다(정본은 store_scope.py).
- `find_latest_group` 의 손잡이는 `zone_id` 이고, *"그 존이 이 매장 것인가"* 는 창구가
  이미 묻는다(`ZoneRepository.find(store_id=…)` → 아니면 `ZONE_NOT_IN_STORE`). 형제 포트
  (`ZoneOperationModeRepository`)와 같은 자리·같은 근거다. NOTE **그 확인 없이 이 슬롯을
  부르면 남의 매장 존의 마지막 묶음이 나온다.** 그 확인은 이 계약이 안 지고, 지금 이
  문장이 그것을 지는 유일한 자리다.
- `record` 는 좁히는 슬롯이 아니라 앉히는 슬롯이라 술어가 없다 — 매장·존 귀속은 넘긴
  엔티티가 든 값 그대로 앉는다. 그 값을 세우는 자리가 창구이고, 창구는 거기서 이미 매장을
  쥐고 있다.

**부재를 예외가 아니라 빈 목록으로 말한다** — 번역을 지는 자리를 한 층 위(유즈케이스)로
고른 이 층의 계약이고, 근거는 `ZoneRepository` 모듈 docstring 과 같다. 되돌리기 창구는
빈 목록을 *"그런 묶음이 없다"* 로 옮긴다.

**`IntegrityError` 를 번역하지 않는다.** 오늘 걸릴 수 있는 것은 CHECK 셋(어휘 밖 `kind`·
`cause`, 요일 범위)과 FK 셋이다 — 앞엣것은 엔티티가 이미 막았고 뒤엣것은 창구가 존·매장을
먼저 확인한 뒤에도 그 사이에 지워진 경우다. 무번역으로 나간다.

**전부 `Protocol` 이다** — 이 레포에 `ABC`·`abstractmethod` 는 0건이다.
"""

from typing import Protocol, runtime_checkable
from uuid import UUID

from app.core.domain.models.zone.schedule_change import ZoneScheduleChange


# runtime_checkable: 구조적 타이핑(덕 타이핑)이라 어댑터가 명시적 상속 없이도
# 이 계약을 만족하는지 isinstance로 런타임 검증 가능 — DI 배선 시 계약 위반 조기 발견용.
@runtime_checkable
class ZoneScheduleChangeRepository(Protocol):
    def record(self, *, changes: list[ZoneScheduleChange]) -> list[ZoneScheduleChange]:
        """바뀐 전환점들을 이력으로 남긴다 — **한 묶음이 한 문장**이다.

        같은 `group_id` 를 든 행들이 한 목록으로 온다. 행마다 왕복하면 묶음이 반쯤 앉은
        상태가 관측되고, 중간에 터졌을 때 *"그 확장에 뭐가 포함됐더라"* 를 되돌리기가 다시
        추측하게 된다 — `group_id` 를 둔 이유가 그 추측을 없애는 것이었다.

        **묶는 것은 이 계약이 아니라 창구다.** 여기서 `group_id` 를 지어 넣지 않는다 —
        엔티티 하나가 형제 행을 못 보므로 그 값은 한 인스턴스가 정할 수 없고, 그래서
        도메인에도 팩토리가 없다(`ZoneScheduleChange` docstring). 목록 안에 서로 다른
        `group_id` 가 섞여 있어도 이 슬롯은 막지 않는다 — 그것이 뜻을 갖는 호출인지
        아닌지는 부르는 쪽이 안다.

        **`created_at` 을 안 받는다.** 엔티티가 그 값을 들고 있어도 INSERT 에 싣지 않고
        `server_default now()` 가 정한다 — 한 묶음의 행들이 같은 시각을 갖는 것이 추적
        목록의 정렬과 *"마지막 묶음"* 판정의 전제인데, 앱이 행마다 시각을 지어 넣으면 그
        전제가 호출부의 성실함에 매달린다. 형제 저장소(`ZoneOperationModeRepository`)가
        같은 자리에 같은 규약을 쓴다.

        Args:
            changes: 남길 이력 전부. **빈 목록이면 아무 문장도 발행하지 않는다** — 바뀐
                것이 없는 저장(같은 값을 다시 눌렀다)이 정상 경로라, 그때 이력을 0행
                남기는 것과 호출을 접는 것이 같은 뜻이어야 창구가 분기하지 않는다.

        Returns:
            남은 이력 — 입력 목록이 아니라 `RETURNING` 행으로 재구성한 것이다(형제 포트의
            쓰기 슬롯과 같은 모양). `created_at` 이 DB 것이라 되읽지 않으면 응답이 앱이 지은
            시각을 말하게 된다.

        Raises:
            sqlalchemy.exc.IntegrityError: 제약 위반이 **번역되지 않고 그대로 전파된다**
                (모듈 docstring).
        """
        ...

    def find_by_group(self, *, store_id: UUID, group_id: UUID) -> list[ZoneScheduleChange]:
        """그 묶음의 이력 전부. 없거나 남의 매장 것이면 빈 목록.

        `store_id` 는 **맨 앞·키워드 전용·기본값 없음**이다(fail-open 금지) — 이 슬롯의
        다른 인자가 클라이언트가 준 값이라 경계가 빠지면 남의 매장 묶음이 그대로 나온다
        (모듈 docstring).

        정렬은 좌표 오름차순(`iso_weekday`, `at`)이다. 한 묶음의 행들은 같은 시각에 앉아
        시각으로는 차례가 정해지지 않고, 되돌리기 화면이 *"어느 전환점들이 함께 물리나"* 를
        시간표와 같은 차례로 그려야 사람이 대조할 수 있다.

        **`for_update` 를 안 받는다.** 되돌리기가 이 목록을 읽고 시간표를 고치는 사이
        같은 묶음이 두 번 물리는 것을 막는 것은 이 슬롯의 락이 아니라 시간표 저장이 잡는
        존 락이다(`ZoneScheduleRepository.replace_all` 이 `zones` 를 잠근다) — 여기서
        이력 행을 잠가도 그 행들은 아무도 안 고치므로 막는 것이 없다.

        Returns:
            그 묶음의 이력. **빈 목록이 "그런 묶음이 없다" 와 "남의 매장 것이다" 를
            겸한다** — 둘을 가르지 않는 것이 이 슬롯의 선택이다. 가르면 존재 여부가
            매장 밖으로 새고, 되돌리기 창구는 어느 쪽이든 같은 답(404)을 낸다.
        """
        ...

    def find_latest_group(self, *, zone_id: UUID) -> list[ZoneScheduleChange]:
        """그 존에서 **가장 최근에 남은 묶음** 전부. 이력이 없으면 빈 목록.

        되돌리기가 *"마지막 1건만 되돌린다 — 확장까지 한 건이면 묶음째"* 라, 그 *한 건*을
        고르는 자리다. 행 하나가 아니라 묶음을 돌려주는 것이 요점이다 — 마지막 **행**을
        골라 그 행만 되돌리면 확장으로 함께 밀린 형제 전환점이 밀린 채 남는다.

        **매장 경계 인자가 없다** — 존 소유 확인을 창구가 지는 형태이고 근거는 모듈
        docstring 이다. 형제 포트(`ZoneOperationModeRepository`)와 같은 자리다.

        **`REVERT` 묶음도 후보다.** 되돌리기가 남긴 것을 또 되돌리는 것은 원래 값으로
        돌아갔다가 다시 밀리는 정상 왕복이고, 여기서 그 어휘를 거르면 *"되돌리기를
        되돌리기"* 가 조용히 안 되는 창구가 된다. 무엇을 되돌릴 수 있나 하는 판정은 어휘
        하나로 답할 수 없어(같은 묶음이 이미 물렸는지 형제 행을 봐야 한다) 창구가 진다 —
        `ScheduleChangeCause` 가 술어를 하나도 안 얹는 것과 같은 근거다.

        Returns:
            그 묶음의 이력, 좌표 오름차순. 없으면 빈 목록이고 **존이 없어도 빈 목록**이다 —
            존재 판정은 이 슬롯의 일이 아니다.
        """
        ...
