"""시간표 편집 번역 — 채널이 받은 편집 목록을 `ZoneScheduleOp` 로 세운다."""

from collections.abc import Iterable
from datetime import time
from typing import Optional, Protocol

from pydantic import ValidationError

from app.common.error import AppException, ZoneErrorCode

# 입력 계약은 배럴을 안 탄다 — 자리는 그 유즈케이스 파일이다.
from app.core.application.zone.schedule.save_zone_schedule_usecase import (
    ScheduleOpKind,
    ZoneScheduleOp,
)
from app.core.domain.models.zone.enums.schedule_kind import ScheduleKind


class ZoneScheduleOpFields(Protocol):
    """편집 하나가 들고 와야 할 칸 — 채널 DTO 타입을 import 하지 않으려고 속성으로만 본다."""

    @property
    def op(self) -> str: ...
    @property
    def iso_weekday(self) -> int: ...
    @property
    def at(self) -> time: ...
    @property
    def to_iso_weekday(self) -> Optional[int]: ...
    @property
    def to_at(self) -> Optional[time]: ...
    @property
    def kind(self) -> Optional[ScheduleKind]: ...
    @property
    def setpoint_c(self) -> Optional[int]: ...
    @property
    def rule(self) -> Optional[dict]: ...
    @property
    def memo(self) -> Optional[str]: ...


def build_zone_schedule_ops(items: Iterable[ZoneScheduleOpFields]) -> list[ZoneScheduleOp]:
    """편집 목록을 유즈케이스 입력으로 세우고, 모양 규칙 거절을 채널 어휘로 옮긴다.

    `ZoneScheduleOp` 를 세우는 것이 곧 `validate_shape` 를 돌리는 것이고, 그 거절은 pydantic
    `ValidationError` 다 — `RequestValidationError` 의 하위가 아니라 예외 핸들러가 모르므로
    안 옮기면 사용자 잘못이 500 으로 나간다. DTO 에 같은 검사를 두지 않는 것은 모양 규칙이 두
    벌이 되기 때문이고, 전역 핸들러에 얹지 않는 것은 다른 도메인 모델의 검증 실패까지 같은
    응답으로 접기 때문이다.

    Args:
        items: 채널이 받은 편집들, 받은 순서대로.
    Returns:
        같은 순서의 `ZoneScheduleOp` 목록.
    Raises:
        AppException: `ZONE_SCHEDULE_OP_SHAPE_INVALID` — 편집 하나라도 종류에 맞지 않는 칸을
            실었으면. 목록 전체가 거절된다.
    """
    try:
        return [
            ZoneScheduleOp(
                op=ScheduleOpKind(item.op),
                iso_weekday=item.iso_weekday,
                at=item.at,
                to_iso_weekday=item.to_iso_weekday,
                to_at=item.to_at,
                kind=item.kind,
                setpoint_c=item.setpoint_c,
                rule=item.rule,
                memo=item.memo,
            )
            for item in items
        ]
    except ValidationError as error:
        raise AppException(
            ZoneErrorCode.ZONE_SCHEDULE_OP_SHAPE_INVALID, detail=_op_shape_detail(error)
        ) from error


def _op_shape_detail(error: ValidationError) -> Optional[str]:
    """모양 규칙 거절에서 **사람이 읽을 문장만** 추린다.

    `str(error)` 를 그대로 실으면 보낸 값(`input_value=`)과 pydantic 문서 URL 까지 응답에
    나간다 — 검증 실패에 요청 원문을 싣지 않는 것이 이 경계의 정책이다
    (`error_handler._validation_summary` 도 `loc` 과 `msg` 만 추린다). 사유는
    `ZoneScheduleOp.validate_shape` 가 한국어 한 문장으로 써 두므로 그대로 옮긴다.
    `loc` 은 안 싣는다 — 유즈케이스 입력 계약의 필드 이름이라 채널이 받은 키 이름과 같다는
    보장이 없다.

    Args:
        error: `ZoneScheduleOp` 를 세우다 나온 pydantic 거절.
    Returns:
        추린 사유. 추릴 문장이 없으면 `None` 이고, 그때는 에러코드의 표준 메시지가 나간다.
    """
    reasons = [str(item.get("msg", "")).removeprefix("Value error, ") for item in error.errors()]
    return "; ".join(reason for reason in reasons if reason) or None
