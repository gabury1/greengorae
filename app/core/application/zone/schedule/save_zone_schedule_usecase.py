"""application · Usecase — 한 존의 시간표를 **편집 목록으로** 고친다."""

from datetime import datetime, time
from enum import StrEnum
from typing import Callable
from uuid import UUID

from pydantic import BaseModel, ConfigDict, ValidationError, model_validator
from uuid6 import uuid7

from app.common.clock import utc_now
from app.common.error import AppException, ZoneErrorCode
from app.core.application.zone.result.zone_schedule_result import ZoneScheduleResult
from app.core.application.zone.zone_audit import emit_zone_audit
from app.core.domain.models.zone.enums.schedule_change_cause import ScheduleChangeCause
from app.core.domain.models.zone.enums.schedule_kind import ScheduleKind
from app.core.domain.models.zone.schedule import DAY_START, ZoneSchedule
from app.core.domain.services.zone.zone_schedule_edit_service import (
    ZoneScheduleEditService,
)
from app.core.ports.repositories.zone_repository import ZoneRepository
from app.core.ports.repositories.zone_schedule_repository import ZoneScheduleRepository
from app.core.ports.unit_of_work import UnitOfWork

# 엔티티 필드 이름 → 사장님이 읽는 말. 값 규칙 거절이 어느 칸에서 났는지만 옮긴다
# (`_to_schedule`). 여기 없는 칸은 필드 이름 그대로 나가므로, 엔티티에 칸을 더하면 여기도 더한다.
# `kind` 가 값과 어긋난 편집은 `ZoneScheduleOp.validate_shape` 가 먼저 거절하므로 사람이
# 직접 걸릴 일이 거의 없지만, 엔티티의 모델 전체 검증자 오류의 loc 가 여기로 떨어질 수
# 있어 같이 둔다.
_FIELD_NAMES = {
    "iso_weekday": "요일",
    "at": "시각",
    "setpoint_c": "설정 온도",
    "rule": "규칙",
    "kind": "종류",
    "memo": "메모",
}


class ScheduleOpKind(StrEnum):
    """이 편집이 무엇을 시키나.

    **이력의 `ScheduleChangeKind` 와 다른 어휘다.** 저쪽은 *일어난 일*을 좌표 두 벌에서
    유도한 이름이고(`MOVED` 가 거기 있다), 이쪽은 *시키는 일*이라 화면이 고를 수 있는 셋
    뿐이다 — 시각을 옮기는 편집은 여기서 `UPDATE` 이고, 그것이 이력에서 `MOVED` 가 되는지는
    좌표가 실제로 옮겨졌느냐가 정한다.
    """

    CREATE = "CREATE"
    UPDATE = "UPDATE"
    DELETE = "DELETE"


class ZoneScheduleOp(BaseModel):
    """편집 하나 — **아직 엔티티가 아니다.**

    이 유즈케이스의 입력 계약이고, 채널 DTO(`SaveZoneScheduleRequest`)가 여기까지 오지
    못하게 막는 자리다(R1 — `*Request` 는 라우터 안에서만 산다). `dict` 로 풀어 넘기지
    않는 것도 같은 이유다: 그러면 타입만 사라지고 채널의 입력 모양에 묶인 것은 그대로다.

    **값 규칙을 지지 않는다.** 요일·온도 범위를 여기서 재면 규칙이 엔티티와 두 벌이 되고,
    그 둘이 갈리는 날 *"여기선 되는데 저장이 거부"* 가 원인 없는 실패로 보인다. 여기가 보는
    것은 **편집의 모양**뿐이다 — 어느 종류가 어느 칸을 요구하나.

    `UPDATE` 는 **바꾼 뒤의 상태를 통째로** 싣는다(`to_*` 와 `setpoint_c`·`memo`). 부분
    갱신을 받지 않는 이유는 `setpoint_c=None` 이 *"끄기"* 라는 뜻을 이미 갖고 있어서다 —
    *"안 바꿈"* 을 표현하려면 어휘가 하나 더 필요한데, 편집 화면은 그 행의 전체 상태를
    어차피 쥐고 있다. `memo=None` 도 같은 자리다: *"안 적었다"* 이자 *"지운다"* 이고, 메모만
    고치는 편집도 그 행의 설정 온도를 함께 실어 보낸다.

    `zone_id` 가 없다 — 좌표의 존 축은 경로가 정하고, 본문이 그것을 말할 자리가 없다.
    """

    model_config = ConfigDict(frozen=True)

    op: ScheduleOpKind
    # `CREATE`·`UPDATE` 가 저장할 전환점의 종류. 안 실으면(`None`) `setpoint_c`·`rule` 의
    # 모양에서 정한다 — `kind` 를 모르는 앱 빌드가 보내는 편집이 그 모양이다. 값 모양에서
    # 안 나오는 종류(`ZoneSchedule.INFERABLE_KINDS` 밖)는 여기 실어야만 세워진다.
    kind: ScheduleKind | None = None
    # 편집이 가리키는 **지금** 좌표. `CREATE` 면 세울 자리다.
    iso_weekday: int  # 1=월 … 7=일. 범위 판정은 엔티티가 진다
    at: time
    # `UPDATE` 가 옮길 좌표. 안 보내면 제자리다(값만 바뀐 편집).
    to_iso_weekday: int | None = None
    to_at: time | None = None
    # `CREATE`·`UPDATE` 가 저장할 값. `None` 은 끄기다(단, `rule` 이 실리면 규칙 구간이다).
    setpoint_c: int | None = None
    # `CREATE`·`UPDATE` 가 저장할 규칙(S3). `setpoint_c` 와 완전 배타적이다(정본 문서 §3) —
    # 둘 다 오면 `validate_shape` 가 거절한다. 모양(조건 개수·비교·범위)은 여기서 안 잰다 —
    # 값 규칙의 주인은 `ZoneScheduleRule` 하나다(`_to_schedule` 이 그 검증을 통과시킨다).
    rule: dict | None = None
    # 그 전환점에 적는 까닭. `None` 은 안 적었다(그리고 `UPDATE` 에서는 지운다)이고,
    # 길이 상한은 여기서 안 잰다 — 그 규칙의 주인은 `ZoneSchedule` 하나다.
    memo: str | None = None

    @model_validator(mode="after")
    def validate_shape(self) -> "ZoneScheduleOp":
        """편집 종류가 요구하는 칸만 왔는지 본다.

        `DELETE` 에 값이나 옮길 좌표가 실려 오면 화면과 서버가 서로 다른 일을 하고 있다는
        뜻이다 — 조용히 무시하면 *"온도도 같이 바꾼 줄 알았는데 지워졌다"* 가 된다. 메모도
        같은 자리다: 지우는 편집에 메모가 실려 오면 화면은 *"고쳤다"* 를 보낸 것이다.
        `rule` 도 같은 자리다(S3) — 지우는 편집에 규칙이 실려 오면 화면은 *"규칙으로
        바꿨다"* 를 보낸 것이다.

        **`setpoint_c` 와 `rule` 은 완전 배타적이다**(정본 문서 §3). 둘 다 오면 서버가 어느
        쪽을 따를지 조용히 고르는 대신 거절한다 — 화면과 서버가 다른 종류를 생각하고 있다는
        뜻이라서다.

        🔴 **새로 앉히는 좌표는 분 눈금이어야 한다.** 점주가 화면에서 고르는 눈금이 분이고,
        피드백이 세우는 좌표도 분으로 자른다(`create_feedback_usecase`). 초가 실린 좌표를
        받으면 `00:00:00.000001` 같은 값이 `DAY_START` 와 **다른 좌표**가 되어 자정 가드를
        지나가고, 그 요일에 자정 행이 둘이 된다 — `run_of` 가 `at <= 지금` 으로 고르므로 그
        둘째 행이 자정 직후를 지배한다. 존마다 이레의 자정 칸이 하나씩이라는 불변식이 편집
        창구로 깨지는 자리다(2026-09-16 실측).

        ⚠️ **가리키는 좌표(`at`)는 안 막는다.** 초가 실린 옛 행이 이미 앉아 있으면 그것을
        지우거나 고치려면 그 좌표를 그대로 보내야 한다. 막으면 손댈 수 없는 행이 된다.

        **실은 종류는 값과 맞아야 한다.** 종류는 끄기인데 온도가 실려 오면 화면과 서버가 서로
        다른 종류를 생각하고 있다는 뜻이다 — 어느 쪽을 따를지 조용히 고르지 않고 거절한다.
        값이 가리키는 종류는 엔티티가 답한다(`ZoneSchedule.kind_of_value`). 지우는 편집에
        종류가 실려 오는 것도 같은 자리다: 화면은 *"이 종류로 바꿨다"* 를 보낸 것이다.
        자동제어 중지(`MANUAL`)는 끄기와 값 모양이 같아 그 대조로는 못 잰다 — 온도도 규칙도
        안 실렸는지를 직접 본다.

        Raises:
            ValueError: `DELETE` 가 `to_*` 나 `kind`·`setpoint_c`·`rule`·`memo` 를, `CREATE` 가
                `to_*` 를 실었으면. `setpoint_c`·`rule` 이 함께 왔으면. 실은 `kind` 가 값과
                어긋나면. 새로 앉히는 좌표에 초·마이크로초가 실렸으면.
        """
        if self.op is ScheduleOpKind.DELETE and (
            self.to_iso_weekday is not None
            or self.to_at is not None
            or self.setpoint_c is not None
            or self.rule is not None
            or self.memo is not None
        ):
            raise ValueError("DELETE 편집은 옮길 좌표나 설정 온도·규칙·메모를 싣지 않습니다")
        if self.op is ScheduleOpKind.DELETE and self.kind is not None:
            raise ValueError("DELETE 편집은 종류를 싣지 않습니다")
        if self.op is ScheduleOpKind.CREATE and (self.to_iso_weekday is not None or self.to_at is not None):
            raise ValueError("CREATE 편집은 옮길 좌표를 싣지 않습니다 — 세울 자리가 곧 좌표입니다")
        if self.setpoint_c is not None and self.rule is not None:
            raise ValueError("설정 온도와 규칙을 함께 실을 수 없습니다")
        if self.kind is ScheduleKind.MANUAL:
            if self.setpoint_c is not None or self.rule is not None:
                raise ValueError("종류와 값이 맞지 않습니다 — 종류에 맞는 설정 온도·규칙만 실어 주세요")
        elif self.kind is not None and self.kind is not ZoneSchedule.kind_of_value(
            setpoint_c=self.setpoint_c, rule=self.rule
        ):
            raise ValueError("종류와 값이 맞지 않습니다 — 종류에 맞는 설정 온도·규칙만 실어 주세요")
        planted = self.at if self.op is ScheduleOpKind.CREATE else self.to_at
        if planted is not None and (planted.second or planted.microsecond):
            raise ValueError("전환점은 분 단위로만 세웁니다 — 초를 뺀 HH:MM 으로 보내 주세요")
        return self


class SaveZoneScheduleUsecase:
    """존 시간표 편집 유즈케이스 — 편집 목록.

    NOTE **존 실재 확인과 편집 사이는 창이다.** 그 사이에 존이 지워지면 쓰기 슬롯들이
    아무것도 못 찾고 부재를 값으로 낸다 — 그 답을 성공으로 읽으면 *"저장했다"* 가 거짓이
    되므로 각 편집이 그것을 다시 404 로 접는다. 창 자체를 닫는 것은 이 층이 아니다: 쓰기
    슬롯이 경계 술어를 **자기 락 SELECT 에** 걸고 있어(어댑터 `_lock_zone`), 거기서 0행이면
    어떤 문장도 발행되지 않는다.

    NOTE **편집 사이의 순서는 화면이 정한다.** 서버가 재배열하지 않는다 — 좌표를 서로
    넘겨주는 편집(`07:00`을 `06:50`으로 옮기고 그 자리에 새 전환점)은 순서가 곧 성립
    조건이라, 재배열하면 화면이 본 그림과 다른 결과가 저장된다. 순서가 틀려 충돌하면 그
    요청은 통째로 되감기고 화면이 다시 보낸다.
    """

    def __init__(
        self,
        zone_repository: ZoneRepository,
        zone_schedule_repository: ZoneScheduleRepository,
        zone_schedule_edit_service: ZoneScheduleEditService,
        unit_of_work: UnitOfWork,
        clock: Callable[[], datetime] = utc_now,
    ):
        # 시각은 여기서 읽는다 — 도메인 서비스·엔티티는 시계를 모른다
        # (`app/common/clock.py` 규약 §2).
        self.zone_repository = zone_repository
        self.zone_schedule_repository = zone_schedule_repository
        self.zone_schedule_edit_service = zone_schedule_edit_service
        self.unit_of_work = unit_of_work
        self.clock = clock

    def execute(
        self,
        *,
        actor_member_id: UUID,
        cause: ScheduleChangeCause,
        store_id: UUID,
        zone_id: UUID,
        ops: list[ZoneScheduleOp],
    ) -> ZoneScheduleResult:
        """받은 편집들을 순서대로 적용한다 — 전부 저장되거나 하나도 안 저장된다.

        1. 존 실재를 **먼저** 확인한다(`ZoneRepository.find`) — 없으면 404. 이 확인 없이
           편집만 부르면 남의 매장 존에 저장했다는 200 이 나간다(포트 docstring).
        2. 한 경계 안에서 편집을 차례로 적용한다. **저장 한 번이 묶음 하나다**(`uuid7()`)
           — 확장과 추적 화면이 묶음 단위로 돌기 때문이다
           (`ZoneScheduleChangeRepository.find_latest_group`). 한 저장이 묶음 여럿을
           남기면 추적 화면이 한 번의 저장을 여러 줄기로 그리고, 하나를 여러 저장이 나눠
           쓰면 남의 편집까지 한 줄기로 묶인다.
        3. 누가 무엇을 저장했는지 감사로 남긴다 — **저장 뒤여야** "저장됐다" 가 거짓이
           안 된다.
        4. 그 존의 시간표 전량을 봉투로 옮겨 낸다 — 조회와 같은 모양이다. 편집만 되비추지
           않는 것은 편집이 이웃 구간의 뜻까지 바꾸기 때문이다(전환점 하나가 곧 다음까지의
           구간이라, 한 점을 지우면 앞 구간이 늘어난다).

        Args:
            actor_member_id: 저장하는 회원. 감사와 이력의 행위자로 실린다.
            cause: 이력에 남길 까닭. 감사에도 실어 로그에서 채널이 갈리게 한다.
            store_id, zone_id: 대상. 좌표의 존 축은 이 인자가 정한다.
            ops: 적용할 편집들, **화면이 보낸 순서 그대로**. 빈 목록이면 아무것도 안 한다.

        Returns:
            적용 뒤 그 존의 전환점 전부.

        Raises:
            AppException: 존이 없거나 남의 매장 것이면 ZONE_NOT_FOUND,
                고치거나 지울 전환점이 없으면 ZONE_SCHEDULE_SWITCH_NOT_FOUND,
                요일 경계(`00:00`)를 지우거나 옮기려 하면 ZONE_SCHEDULE_DAY_START_UNDELETABLE,
                값 규칙을 어겼으면 ZONE_SCHEDULE_INVALID,
                세우거나 옮길 좌표가 이미 차 있으면 ZONE_SCHEDULE_DUPLICATE,
                종류를 안 실은 `UPDATE` 가 값 모양에서 추론할 수 없는 종류의 전환점을
                가리키면 ZONE_SCHEDULE_KIND_REQUIRED.
        """
        now = self.clock()

        # 1 존 실재를 먼저 확인한다.
        if self.zone_repository.find(store_id=store_id, zone_id=zone_id) is None:
            raise AppException(ZoneErrorCode.ZONE_NOT_FOUND)

        # 2 편집들을 한 경계 안에서. 안쪽 편집의 경계는 여기에 합류한다.
        group_id = uuid7()
        with self.unit_of_work:
            for op in ops:
                self._apply(
                    op,
                    store_id=store_id,
                    zone_id=zone_id,
                    group_id=group_id,
                    cause=cause,
                    actor_member_id=actor_member_id,
                    now=now,
                )
            saved = self.zone_schedule_repository.find_all(store_id=store_id, zone_id=zone_id)

        # 3 감사. 저장 성공 뒤다.
        emit_zone_audit(
            event="zone_schedule_saved",
            message="존 시간표 저장",
            actor_member_id=actor_member_id,
            store_id=store_id,
            zone_id=zone_id,
            entry_count=len(saved),
            op_count=len(ops),
            cause=str(cause),
            # 로그 레코드 시각이 아니라 **앱 시계로 못박은 저장 시각**을 싣는다 — 바로
            # 위에서 남긴 이력 행들이 같은 `now` 를 들고 갔다. 표에 저장되는 `created_at` 은
            # 결국 DB 가 정하지만(`record` 가 앱 시각을 안 싣는다), 이 한 번의 저장 안에서
            # 감사와 이력이 서로 다른 시계를 보는 자리는 없어야 한다.
            saved_at=now.isoformat(),
        )

        # 4 저장된 것을 조회와 같은 봉투로 되비춘다.
        return ZoneScheduleResult.of(zone_id, saved)

    def _apply(
        self,
        op: ZoneScheduleOp,
        *,
        store_id: UUID,
        zone_id: UUID,
        group_id: UUID,
        cause: ScheduleChangeCause,
        actor_member_id: UUID,
        now: datetime,
    ) -> None:
        """편집 하나. 시간표와 이력이 함께 저장되는 것은 도메인 서비스가 진다.

        **값 규칙 위반과 좌표 충돌이 둘 다 `ValueError` 로 온다.** 가르는 것은 누가 냈느냐라,
        엔티티를 **먼저** 세워 값 규칙을 재고(`ZONE_SCHEDULE_INVALID`) 그 뒤에 저장소가 내는
        것을 충돌로 읽는다(`ZONE_SCHEDULE_DUPLICATE`). 순서가 그 구분을 만든다.

        **요일 경계(`00:00`)를 없애는 편집은 저장소에 닿기 전에 거절한다.** 존마다 이레의
        그 좌표에 전환점이 하나씩 있는 것이 시간표의 불변식이라(`ZoneSchedule` 모듈
        docstring) 지우기도 그 좌표 밖으로 옮기기도 그 불변식을 깬다. **같은 불변식을 지는
        자리가 셋이다** — 존을 여는 창구의 이레 루프(`CreateZoneUsecase`), 여기 가드 둘,
        마이그레이션 `20260916_0001` 의 `generate_series`. 저장소가 아니라
        여기서 막는 이유는 저장소가 아는 것이 좌표 하나뿐이라서다 — *"이 칸이 없어지면
        안 된다"* 는 목록 전체의 성질이다. **값만 바꾸는 편집은 통과한다.**

        **옮기기 판정은 요일 축과 시각 축을 함께 본다.** 시각만 보면 월 `00:00` → 화
        `00:00` 이 통과하고, 그 편집은 월요일의 경계를 없앤다. 대상 좌표가 차 있는
        존에서는 저장소가 막아 주지만 그때 나가는 어휘가 충돌
        (`ZONE_SCHEDULE_DUPLICATE`)이라 사장님이 받는 문장이 실제 이유를 안 말하고,
        자정 행이 빠진 존에서는 아예 성공해 구멍이 요일을 옮겨 간다.

        **종류를 안 실은 `UPDATE` 는 추론할 수 있는 종류의 전환점만 고친다.** 그런 편집은
        값 모양에서 종류를 정하는데, 저장된 전환점이 그 추론이 못 내는 종류
        (`ZoneSchedule.INFERABLE_KINDS` 밖)면 고친 결과가 화면이 모르는 다른 종류가 된다 —
        `ZONE_SCHEDULE_KIND_REQUIRED` 로 거절한다. 저장된 종류는 **존 락 안에서** 읽는다
        (쓰기 슬롯의 콜백): 락 앞에서 읽으면 그 사이에 남이 종류를 바꾼 전환점을 덮어쓴다.
        """
        common = {
            "store_id": store_id,
            "zone_id": zone_id,
            "group_id": group_id,
            "cause": cause,
            "actor_member_id": actor_member_id,
            "now": now,
        }

        if op.op is ScheduleOpKind.DELETE:
            if op.at == DAY_START:
                raise AppException(
                    ZoneErrorCode.ZONE_SCHEDULE_DAY_START_UNDELETABLE,
                    detail=f"{op.iso_weekday}요일 {op.at}",
                )
            # 좌표만 넘긴다 — 지워진 값(`before_c`)은 지우는 문장이 존 락 안에서 되읽어 준다
            # (`ZoneScheduleEditService.delete`). 여기서 미리 읽으면 그 읽기가 락 앞이다.
            if not self.zone_schedule_edit_service.delete(iso_weekday=op.iso_weekday, at=op.at, **common):
                raise AppException(ZoneErrorCode.ZONE_SCHEDULE_SWITCH_NOT_FOUND)
            return

        if op.op is ScheduleOpKind.CREATE:
            schedule = self._to_schedule(
                zone_id, op.iso_weekday, op.at, op.kind, op.setpoint_c, op.rule, op.memo
            )
            try:
                created = self.zone_schedule_edit_service.create(schedule=schedule, **common)
            except ValueError as error:
                raise AppException(ZoneErrorCode.ZONE_SCHEDULE_DUPLICATE, detail=str(error)) from error
            if created is None:
                raise AppException(ZoneErrorCode.ZONE_NOT_FOUND)
            return

        # UPDATE — 옮길 좌표를 안 보냈으면 제자리다.
        to_iso_weekday = op.to_iso_weekday if op.to_iso_weekday is not None else op.iso_weekday
        to_at = op.to_at if op.to_at is not None else op.at
        if op.at == DAY_START and (to_at, to_iso_weekday) != (DAY_START, op.iso_weekday):
            # **옮기는 것도 없애는 것이다.** 시각 축만 보면 월 `00:00` → 화 `00:00` 이
            # 빠져나간다 — `to_at` 이 `00:00` 이라서다. 그 편집은 월요일의 경계를 없애고
            # 화요일 좌표로 밀어 넣는 것이라, 두 축을 함께 견줘야 *"제자리인가"* 가 선다.
            # 값만 바꾸는 편집은 여기 안 걸린다 — 24시간 영업 매장이 이 칸을 켜기로
            # 돌리는 것이 정상 편집이다.
            raise AppException(
                ZoneErrorCode.ZONE_SCHEDULE_DAY_START_UNDELETABLE,
                detail=f"{op.iso_weekday}요일 {op.at} → {to_iso_weekday}요일 {to_at}",
            )
        # 바꾼 뒤 상태를 **콜백 밖에서 먼저** 세운다. 값 규칙 거절을 여기서 400 으로 접기
        # 위해서다 — 콜백 안에서 터지면 저장소가 낸 충돌과 같은 `ValueError` 로 섞인다.
        moved = self._to_schedule(zone_id, to_iso_weekday, to_at, op.kind, op.setpoint_c, op.rule, op.memo)

        def move_and_set(schedule: ZoneSchedule) -> ZoneSchedule:
            # 종류를 안 실은 편집은 `moved` 의 종류가 값 모양에서 추론된 것이다. 잠근 전환점이
            # 추론으로 못 내는 종류면 그것으로 갈아 끼우지 않는다 — 시각만 옮기거나 메모만
            # 고치려던 편집이 종류까지 바꾼다. `ValueError` 가 아닌 업무 예외로 올려 아래
            # `except` 의 좌표 충돌과 섞이지 않게 한다. 여기서 터지면 쓰기는 발행되지 않는다.
            if op.kind is None and schedule.kind not in ZoneSchedule.INFERABLE_KINDS:
                raise AppException(
                    ZoneErrorCode.ZONE_SCHEDULE_KIND_REQUIRED,
                    detail=(f"{op.iso_weekday}요일 {op.at}: 이 전환점은 종류를 함께 보내야 고칠 수 있습니다"),
                )
            # `schedule` 은 저장소가 존 락 안에서 복원한 살아있는 엔티티다 — `moved` 는
            # 이미 값 규칙을 통과한 완성 인스턴스라 그대로 돌려주면 갈아 끼워진다(S3).
            # `ZoneSchedule` 이 `frozen=True` 라 필드를 하나씩 대입하는 통로가 없다 —
            # 옛 방식(`schedule.iso_weekday = moved.iso_weekday` 류 순차 대입)은 교차
            # 검증자가 대입을 먼저 저장하고 나서 거절해, 거절 뒤에도 인스턴스가 깨진 채
            # 남을 수 있었다(`ZoneSchedule` 모듈 docstring).
            return moved

        try:
            updated = self.zone_schedule_edit_service.update(
                iso_weekday=op.iso_weekday, at=op.at, mutate=move_and_set, **common
            )
        except ValueError as error:
            raise AppException(ZoneErrorCode.ZONE_SCHEDULE_DUPLICATE, detail=str(error)) from error
        if updated is None:
            raise AppException(ZoneErrorCode.ZONE_SCHEDULE_SWITCH_NOT_FOUND)

    @staticmethod
    def _to_schedule(
        zone_id: UUID,
        iso_weekday: int,
        at: time,
        kind: ScheduleKind | None,
        setpoint_c: int | None,
        rule: dict | None,
        memo: str | None,
    ) -> ZoneSchedule:
        """전환점 하나를 엔티티로 세운다 — 값 규칙 거절을 채널 어휘로 옮기는 것이 창구 몫이라서.

        `ZoneSchedule.of_value` 로 만든다 — 편집이 종류를 실었으면 그 종류로, 안 실었으면
        `setpoint_c`·`rule` 의 모양에서 스스로 고른다(S3). 그 판정을 여기서 다시 하면(예:
        `rule is not None` 이면 RULE) 규칙이 도메인과 두 벌이 된다(R10).

        거절 메시지에 **좌표와 어느 칸이 걸렸는지만** 싣고 범위·길이 숫자는 안 싣는다 — 그
        숫자들의 정본이 엔티티라(`MIN/MAX_SETPOINT_C` · `MAX_MEMO_LENGTH`), 여기 베끼면 상한을
        옮기는 날 응답이 옛 값을 말한다. 메모 본문도 안 싣는다(검증 실패에 요청 원문을 안 싣는
        것이 이 경계의 정책이다).

        🔴 **검증기 원문을 그대로 싣지 않는다.** `str(error)` 는 *"Input should be less than or
        equal to 30"* 처럼 **영어이고 상한 숫자를 들고 있어** 위 두 규칙을 한 번에 어긴다.
        사장님이 읽는 문장이라 걸린 칸의 이름만 우리말로 옮긴다(2026-09-16 무대 검증에서 실제로
        새어 나갔다).
        """
        try:
            return ZoneSchedule.of_value(
                zone_id=zone_id,
                iso_weekday=iso_weekday,
                at=at,
                kind=kind,
                setpoint_c=setpoint_c,
                rule=rule,
                memo=memo,
            )
        except ValidationError as error:
            fields = {
                _FIELD_NAMES.get(str(first), str(first)) if first is not None else "종류"
                for entry in error.errors()
                for first in (entry["loc"][:1] or (None,))
            }
            raise AppException(
                ZoneErrorCode.ZONE_SCHEDULE_INVALID,
                detail=f"{iso_weekday}요일 {at}: {' · '.join(sorted(fields))} 값이 규칙에 맞지 않습니다",
            ) from error
