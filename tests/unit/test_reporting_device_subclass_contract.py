"""ReportingDevice 를 상속할 때 지켜야 하는 계약이 **클래스 정의 시점에** 걸리는지 고정한다.

이 믹스인은 자식 필드를 **이름으로 읽는다**(`self.status`·`self.last_seen_at` …).
이름이 안 맞으면 클래스 정의는 조용히 통과하고 그 메서드를 부를 때에야 터지는데,
`effective_status` 는 조회 경로라 평소 테스트에 안 밟힌다 — 운영에서 처음 터진다.
그래서 `__pydantic_init_subclass__` 훅이 그 실패를 import 시점으로 당긴다.

여기서 고정하는 것은 **훅이 실제로 막는가**다. 훅이 사라지거나 검사 목록이 줄면 깨진다.
"""

from __future__ import annotations

from datetime import datetime
from typing import ClassVar, Optional

import pytest
from pydantic import BaseModel

from app.core.domain.models.device.enums.device_status import DeviceStatus
from app.core.domain.models.device.reporting_device import ReportingDevice


def test_subclass_missing_a_required_field_fails_at_class_definition():
    """`last_seen_at` 이 없는 자식은 **정의되는 순간** 거절된다."""
    with pytest.raises(TypeError) as exc:

        class NoLastSeen(ReportingDevice, BaseModel):
            OFFLINE_THRESHOLD_SECONDS: ClassVar[int] = 90

            status: str = DeviceStatus.ONLINE
            created_at: Optional[datetime] = None
            updated_at: Optional[datetime] = None

    assert "last_seen_at" in str(exc.value)


def test_subclass_missing_the_threshold_fails_at_class_definition():
    """임계는 pydantic 필드가 아니라 클래스 상수라 필드 검사에 안 걸린다 — 따로 막는다.

    이 검사가 없으면 `effective_status(now)` 를 인자 없이 부르는 순간
    `AttributeError` 가 난다. 그 자리는 조회 경로라 평소엔 안 밟힌다.
    """
    with pytest.raises(TypeError) as exc:

        class NoThreshold(ReportingDevice, BaseModel):
            status: str = DeviceStatus.ONLINE
            last_seen_at: Optional[datetime] = None
            created_at: Optional[datetime] = None
            updated_at: Optional[datetime] = None

    assert "OFFLINE_THRESHOLD_SECONDS" in str(exc.value)


def test_subclass_meeting_the_contract_is_accepted():
    """넷과 임계를 다 갖추면 통과하고, 판정도 실제로 돈다."""

    class Good(ReportingDevice, BaseModel):
        OFFLINE_THRESHOLD_SECONDS: ClassVar[int] = 90

        status: str = DeviceStatus.ONLINE
        last_seen_at: Optional[datetime] = None
        created_at: Optional[datetime] = None
        updated_at: Optional[datetime] = None

    assert Good().effective_status(datetime(2026, 1, 1, tzinfo=None).astimezone()) is not None
