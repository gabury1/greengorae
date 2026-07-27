"""OfflineStatusService.effective_status 경계값 고정 테스트.

D-store 회수로 판정 기준 시각이 DB 시각(func.now())에서 앱 시각
(datetime.now(timezone.utc))으로 바뀌었다. 기존 테스트(test_device_offline_display.py,
test_postgres_repo_dashboard.py)는 600초/120초처럼 임계에서 한참 떨어진 값만 써서
`reference < threshold`의 부등호 방향(strict `<`) 회귀를 못 잡는다. 이 파일은 임계
바로 앞뒤(±1초)와 임계 정확히 그 값을 고정해 부등호가 `<=`로 바뀌면 반드시 깨지게 한다.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.core.domain.models.device.enums.device_status import DeviceStatus
from app.core.domain.services.device.offline_status_service import OfflineStatusService

_NOW = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
_THRESHOLD = 100


def test_reference_one_second_within_threshold_stays_online():
    reference = _NOW - timedelta(seconds=_THRESHOLD - 1)

    result = OfflineStatusService.effective_status(DeviceStatus.ONLINE, reference, None, _NOW, _THRESHOLD)

    assert result == DeviceStatus.ONLINE


def test_reference_exactly_at_threshold_stays_online():
    """현재 구현은 엄격 부등호(`reference < threshold`) — 정확히 임계와 같으면 아직
    ONLINE으로 판정한다. 부등호가 `<=`로 바뀌면 이 테스트가 깨져야 한다.
    """
    reference = _NOW - timedelta(seconds=_THRESHOLD)

    result = OfflineStatusService.effective_status(DeviceStatus.ONLINE, reference, None, _NOW, _THRESHOLD)

    assert result == DeviceStatus.ONLINE


def test_reference_one_second_past_threshold_goes_offline():
    reference = _NOW - timedelta(seconds=_THRESHOLD + 1)

    result = OfflineStatusService.effective_status(DeviceStatus.ONLINE, reference, None, _NOW, _THRESHOLD)

    assert result == DeviceStatus.OFFLINE


def test_created_at_fallback_one_second_within_threshold_stays_online():
    created_at = _NOW - timedelta(seconds=_THRESHOLD - 1)

    result = OfflineStatusService.effective_status(DeviceStatus.ONLINE, None, created_at, _NOW, _THRESHOLD)

    assert result == DeviceStatus.ONLINE


def test_created_at_fallback_exactly_at_threshold_stays_online():
    created_at = _NOW - timedelta(seconds=_THRESHOLD)

    result = OfflineStatusService.effective_status(DeviceStatus.ONLINE, None, created_at, _NOW, _THRESHOLD)

    assert result == DeviceStatus.ONLINE


def test_created_at_fallback_one_second_past_threshold_goes_offline():
    created_at = _NOW - timedelta(seconds=_THRESHOLD + 1)

    result = OfflineStatusService.effective_status(DeviceStatus.ONLINE, None, created_at, _NOW, _THRESHOLD)

    assert result == DeviceStatus.OFFLINE


def test_provisioning_status_returned_as_is_near_threshold():
    """status가 ONLINE이 아니면 임계와 무관하게 그대로 반환한다."""
    stale_reference = _NOW - timedelta(seconds=_THRESHOLD + 1)

    result = OfflineStatusService.effective_status(
        DeviceStatus.PROVISIONING, stale_reference, None, _NOW, _THRESHOLD
    )

    assert result == DeviceStatus.PROVISIONING


def test_offline_status_returned_as_is_near_threshold():
    fresh_reference = _NOW - timedelta(seconds=_THRESHOLD - 1)

    result = OfflineStatusService.effective_status(
        DeviceStatus.OFFLINE, fresh_reference, None, _NOW, _THRESHOLD
    )

    assert result == DeviceStatus.OFFLINE


def test_naive_reference_within_threshold_treated_as_utc_stays_online():
    """naive datetime은 UTC로 간주 — 임계 바로 안쪽에서도 aware now와 비교돼 ONLINE."""
    naive_reference = (_NOW - timedelta(seconds=_THRESHOLD - 1)).replace(tzinfo=None)

    result = OfflineStatusService.effective_status(
        DeviceStatus.ONLINE, naive_reference, None, _NOW, _THRESHOLD
    )

    assert result == DeviceStatus.ONLINE


def test_naive_reference_past_threshold_treated_as_utc_goes_offline():
    naive_reference = (_NOW - timedelta(seconds=_THRESHOLD + 1)).replace(tzinfo=None)

    result = OfflineStatusService.effective_status(
        DeviceStatus.ONLINE, naive_reference, None, _NOW, _THRESHOLD
    )

    assert result == DeviceStatus.OFFLINE
