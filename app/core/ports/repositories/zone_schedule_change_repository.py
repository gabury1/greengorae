"""존 시간표 변경 이력(`zone_schedule_changes`)의 영속 계약."""

from datetime import datetime
from typing import Final, Protocol, runtime_checkable
from uuid import UUID

from app.core.domain.models.zone.enums.schedule_change_cause import ScheduleChangeCause
from app.core.domain.models.zone.schedule_change import ZoneScheduleChange


# 사장님이 **누른** 계열 — 직접 누른 조정과 그 승인으로 함께 번진 것. `ScheduleChangeCause`
# 다섯 중 둘이고, 나머지 셋(`OPERATOR`·`OWNER`·`MIGRATION`)은 편집 창구나 이관이 세운 값이라
# 여기 없다. 슬롯의 뜻이 이 목록이라 계약과 같은 자리에 둔다 — 어휘 쪽에 얹지 않는 것은 그
# 열거가 *"술어를 하나도 안 얹는다"* 를 결정으로 적어 뒀기 때문이다(그 모듈 docstring).
FEEDBACK_CAUSES: Final = (ScheduleChangeCause.FEEDBACK, ScheduleChangeCause.FEEDBACK_EXPAND)


# runtime_checkable: 구조적 타이핑(덕 타이핑)이라 어댑터가 명시적 상속 없이도
# 이 계약을 만족하는지 isinstance로 런타임 검증 가능 — DI 배선 시 계약 위반 조기 발견용.
@runtime_checkable
class ZoneScheduleChangeRepository(Protocol):
    def record(self, *, changes: list[ZoneScheduleChange]) -> list[ZoneScheduleChange]:
        """바뀐 전환점들을 이력으로 남긴다 — **한 묶음이 한 문장**이다.

        같은 `group_id` 를 든 행들이 한 목록으로 온다. 행마다 왕복하면 묶음이 반쯤 저장된
        상태가 관측되고, 중간에 터졌을 때 추적 목록이 *"그 확장에 뭐가 포함됐더라"* 를
        답하지 못한다 — `group_id` 를 둔 이유가 그 물음을 닫는 것이었다.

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

        정렬은 좌표 오름차순이다. 한 묶음의 행들은 같은 시각에 저장돼 시각으로는 차례가
        정해지지 않고, 추적 화면이 *"어느 전환점들이 함께 바뀌었나"* 를 시간표와 같은
        차례로 그려야 사람이 대조할 수 있다.

        **`for_update` 를 안 받는다.** 이 목록을 읽고 시간표를 고치는 사이를 막는 것은 이
        슬롯의 락이 아니라 **존 락**이다 — 여기서 이력 행을 잠가도 그 행들은 아무도 안
        고치므로 막는 것이 없다.

        NOTE **이 슬롯은 주변 `UnitOfWork` 경계에 합류한다** — 형제 슬롯
        `find_latest_group` 과 같다. 근거와 그 예외의 범위는 그쪽 NOTE 에 한 번만 적는다.

        Returns:
            그 묶음의 이력. **빈 목록이 "그런 묶음이 없다" 와 "남의 매장 것이다" 를
            겸한다** — 둘을 가르지 않는 것이 이 슬롯의 선택이다. 가르면 존재 여부가
            매장 밖으로 새고, 확장 창구는 어느 쪽이든 같은 답(404)을 낸다.
        """
        ...

    def find_latest_group(self, *, zone_id: UUID) -> list[ZoneScheduleChange]:
        """그 존에서 **가장 최근에 남은 묶음** 전부. 이력이 없으면 빈 목록.

        소비처는 확장 창구다 — *"그 존의 마지막 묶음인가"* 를 물어 옛 묶음에 새 행을 얹는 것을
                막고, 락 앞과 락 뒤에서 한 번씩 묻는다. 행 하나가 아니라 묶음을 돌려주는 것이 요점이다
                — 마지막 **행**만 보면 확장으로 함께 조정된 형제 전환점이 그 판정에서 빠진다.

                **쿨다운은 이 슬롯을 안 쓴다.** 이 목록을 어휘로 걸러 연타를 재던 자리가 2026-09-16
                에 `find_last_feedback_adjusted_at` 으로 갈렸다 — 마지막 묶음이 운영자 것이면 그 앞의
                피드백 묶음이 여기 안 실려, 거르는 쪽은 빈손을 보고 쿨다운을 푼다.

                **매장 경계 인자가 없다** — 존 소유 확인을 창구가 지는 형태이고 근거는 모듈
                docstring 이다. 형제 포트(`ZoneOperationModeRepository`)와 같은 자리다.

                **까닭으로 거르지 않는다.** 어느 묶음이든 마지막이면 후보이고, 무엇을 할 수 있나
                하는 판정은 어휘 하나로 답할 수 없어(그 묶음이 이미 확장됐는지 형제 행을 봐야 한다)
                창구가 진다 — `ScheduleChangeCause` 가 술어를 하나도 안 얹는 것과 같은 근거다.

                NOTE **이 슬롯은 주변 `UnitOfWork` 경계에 합류한다** — Postgres 구현이 `read_tx()`
                로 연다. 경계 안에서 부르면 그 트랜잭션의 세션으로 읽고, 밖에서 부르면 자기 세션을
                여니 **밖에서 부르는 호출자의 동작은 안 바뀐다.**

                합류를 연 이유는 이 슬롯이 **존 락 뒤에서 다시 묻는 자리**를 겸해서다. 확장이 오늘
                그렇게 부른다 — *"아직 마지막 묶음인가"* 를 존 락 안에서 되묻는다(그 락을 잡는 것은
                `UnitOfWork` 가 아니라 저장소 쓰기 슬롯의 첫 단계라, 그 자리는
                `ZoneScheduleRepository.update` 의 콜백 안이다). 락 밖에서 읽으면 락은 쓰기만 줄
                세우고 판정 재료는 낡은 채다 — 그 사이에 끼어든 저장을 못 본 채 옛 묶음에 새 행을
                얹는다. 형제 슬롯 `find_last_feedback_adjusted_at` 이 같은 이유로 같은 자리에서
                불린다. 근거의 정본은
                `postgres_zone_schedule_change_repository` 클래스 docstring 이다.
                **나머지 읽기 슬롯을 따라 올리지 마라.**

                Returns:
                    그 묶음의 이력, 좌표 오름차순. 없으면 빈 목록이고 **존이 없어도 빈 목록**이다 —
                    존재 판정은 이 슬롯의 일이 아니다.
        """
        ...

    def find_last_feedback_adjusted_at(self, *, zone_id: UUID) -> datetime | None:
        """그 존에서 **피드백 계열이 마지막으로 조정한 시각**. 그런 이력이 없으면 `None`.

        연속 입력 제한(쿨다운)의 재료 하나다. 세는 까닭은 `FEEDBACK_CAUSES` 가 든다 —
        사장님이 누른 것과 그 승인으로 함께 번진 것 둘이고, 편집 창구가 고친 것
        (`OPERATOR`·`OWNER`)과 이관(`MIGRATION`)은 안 센다. 쿨다운이 막는 것은 *"설정을 1℃
        옮긴 결과가 실내에 나타나기 전의 재조작"* 인데(`ZoneScheduleFeedbackService` 모듈
        docstring), 사장님이 누른 적 없는 변경에는 기다릴 근거가 없다.

        **묶음이 아니라 시각을 낸다.** 부르는 쪽이 필요한 것이 시각 하나라 그만큼만 연다.
        무엇보다 묶음째 내면 부르는 쪽이 어휘로 거르게 되고, 그 자리가 샌다 — 마지막 묶음이
        운영자 것이면 그 앞의 피드백 묶음이 목록에 아예 없어 빈손이 되고, 몇 분 전 누름이
        쿨다운을 못 건다. 그래서 형제 슬롯(`find_latest_group`)에 얹지 않고 따로 열었다.

        **매장 경계 인자가 없다** — 존 소유 확인을 창구가 지는 형태이고 근거는 모듈
        docstring 이다. 형제 슬롯 `find_latest_group` 과 같은 자리다.

        NOTE **이 슬롯도 주변 `UnitOfWork` 경계에 합류한다** — 근거와 그 예외의 범위는
        `find_latest_group` 의 NOTE 에 한 번만 적는다. 여기서 특히 중요한 것은 이 읽기가 존
        락을 잡은 뒤에 불린다는 것이다(`CreateFeedbackUsecase._apply_adjust` 의 콜백) — 락
        밖에서 읽으면 거의 동시에 누른 둘이 둘 다 빈 이력을 보고 지나간다.

        Returns:
            마지막 조정 시각(tz-aware). 그런 이력이 없으면 `None` 이고 **존이 없어도
            `None`** 이다 — 존재 판정은 이 슬롯의 일이 아니다. `None` 은 창구에서 그대로
            *"잰 적 없는 존"* 이 되어 첫 피드백을 통과시킨다.
        """
        ...
