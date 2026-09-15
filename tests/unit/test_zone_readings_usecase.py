"""구역 실측 시계열 창구(`GET /mobile/zones/{zone_id}/readings`)의 단위 테스트.

여기서 재는 것은 **창구가 소유한 것들**이다: 창의 방향과 표본 수 상한을 어느 어휘로
접는가, 구역 부재와 빈 창을 가르는가, 해상도 이름을 어떤 눈금 폭으로 옮겨 조회에 넘기는가,
그리고 조회가 빈 눈금으로 준 것을 응답까지 빈 칸으로 실어 나르는가.

거부 그물 둘(해상도 밖 값 · 오프셋 없는 시각)은 **HTTP 경로에서** 잰다. 그 판정의 주인이
FastAPI 의 파라미터 타입이라, 유즈케이스를 직접 부르면 운영 경로가 만들 수 없는 값으로
재게 된다(`tests/unit/test_mobile_feedback_router.py` 가 같은 이유로 같은 자리를 골랐다).

**여기서 안 재는 것**: 발행 SQL 과 눈금 평균(`tests/integration/
test_postgres_reading_series_queries_db.py`)과 응답 바이트(`tests/wire/test_wire_mobile.py`).
"""

from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.common.dependencies import get_current_session, get_zone_readings_usecase
from app.common.error import AppException, MobileErrorCode, ZoneErrorCode
from app.common.error.error_handler import register_error_handlers
from app.core.adapters.inbound.api_v1_router import api_v1_router
from app.core.application.zone.readings.get_zone_readings_usecase import (
    MAX_SAMPLES,
    GetZoneReadingsUsecase,
    ReadingResolution,
)
from app.core.domain.models.auth.values.session import MobileSession
from app.core.domain.models.zone.zone import Zone
from app.core.ports.contracts.telemetry import ZoneReadingBucketView
from tests.conftest import FakeZoneRepository

STORE_ID = UUID("019700aa-0000-7000-8000-0000000000c1")
OTHER_STORE_ID = UUID("019700aa-0000-7000-8000-0000000000c2")
ZONE_ID = UUID("019700aa-0000-7000-8000-0000000000d1")
MEMBER_ID = UUID("019700aa-0000-7000-8000-0000000000e1")

NOW = datetime(2026, 9, 14, 0, 0, tzinfo=timezone.utc)


class FakeReadingSeriesQueries:
    """조회 포트의 대역 — 받은 인자를 적어 두고 미리 정한 눈금 목록을 돌려준다.

    눈금을 **스스로 안 채운다.** 빈 눈금까지 채우는 것은 실 어댑터가 지는 계약이라
    (그 포트 docstring), 여기서 흉내 내면 창구가 그 배열을 그대로 흘리는지를 못 잰다.
    """

    def __init__(self, buckets: list[ZoneReadingBucketView] | None = None):
        self.buckets = buckets or []
        self.calls: list[dict] = []

    def find_zone_reading_buckets(self, *, store_id, zone_id, start, end, bucket):
        self.calls.append(
            {"store_id": store_id, "zone_id": zone_id, "start": start, "end": end, "bucket": bucket}
        )
        return self.buckets


def _world(buckets=None, *, zone_store_id: UUID = STORE_ID):
    zones = FakeZoneRepository()
    zones.create(Zone(id=ZONE_ID, store_id=zone_store_id, name="홀", created_at=NOW, updated_at=NOW))
    queries = FakeReadingSeriesQueries(buckets)
    return GetZoneReadingsUsecase(zones, queries), queries


def _bucket(minutes: int, temperature_c=None, humidity_percent=None) -> ZoneReadingBucketView:
    return ZoneReadingBucketView(
        at=NOW + timedelta(minutes=minutes),
        temperature_c=temperature_c,
        humidity_percent=humidity_percent,
    )


# ---------------------------------------------------------------------------
# 빈 눈금
# ---------------------------------------------------------------------------


def test_an_empty_bucket_stays_in_the_series_with_both_values_blank():
    """잰 값이 없는 눈금도 표본으로 남는다 — 빼면 화면이 시간축을 못 세운다."""
    usecase, _ = _world([_bucket(0, 24.0, 50.0), _bucket(30), _bucket(60, 25.0, 52.0)])

    result = usecase.execute(
        store_id=STORE_ID,
        zone_id=ZONE_ID,
        start=NOW,
        end=NOW + timedelta(minutes=90),
        resolution=ReadingResolution.MINUTES_30,
    )

    assert [sample.at for sample in result.samples] == [
        NOW,
        NOW + timedelta(minutes=30),
        NOW + timedelta(minutes=60),
    ]
    assert result.samples[1].temperature_c is None
    assert result.samples[1].humidity_percent is None


def test_humidity_can_be_blank_while_temperature_is_not():
    """습도만 없는 표본이 성립한다 — 저장부터 nullable 이라 온도가 있어도 빌 수 있다."""
    usecase, _ = _world([_bucket(0, 24.0, None)])

    result = usecase.execute(
        store_id=STORE_ID,
        zone_id=ZONE_ID,
        start=NOW,
        end=NOW + timedelta(minutes=30),
        resolution=ReadingResolution.MINUTES_30,
    )

    assert result.samples[0].temperature_c == 24.0
    assert result.samples[0].humidity_percent is None


def test_values_are_rounded_to_one_decimal():
    """평균의 자리수는 응답에서 접힌다 — 센서가 0.1 단위라 그보다 촘촘할 근거가 없다."""
    usecase, _ = _world([_bucket(0, 24.333333, 51.666666)])

    result = usecase.execute(
        store_id=STORE_ID,
        zone_id=ZONE_ID,
        start=NOW,
        end=NOW + timedelta(minutes=30),
        resolution=ReadingResolution.MINUTES_30,
    )

    assert result.samples[0].temperature_c == 24.3
    assert result.samples[0].humidity_percent == 51.7


# ---------------------------------------------------------------------------
# 해상도 → 눈금 폭
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("resolution", "expected"),
    [
        (ReadingResolution.MINUTES_30, timedelta(minutes=30)),
        (ReadingResolution.HOUR_1, timedelta(hours=1)),
        (ReadingResolution.HOURS_3, timedelta(hours=3)),
        (ReadingResolution.DAY_1, timedelta(days=1)),
    ],
)
def test_resolution_reaches_the_query_as_a_bucket_width(resolution, expected):
    """조회는 이름이 아니라 폭을 받는다 — 넷 다 제 폭으로 간다."""
    usecase, queries = _world()

    usecase.execute(
        store_id=STORE_ID,
        zone_id=ZONE_ID,
        start=NOW,
        end=NOW + timedelta(hours=6),
        resolution=resolution,
    )

    assert queries.calls[0]["bucket"] == expected


def test_the_window_and_the_store_boundary_reach_the_query_unchanged():
    """창구가 받은 창과 매장을 그대로 넘긴다 — 여기서 손대면 화면이 안 물은 구간이 그려진다."""
    usecase, queries = _world()
    end = NOW + timedelta(hours=6)

    usecase.execute(
        store_id=STORE_ID, zone_id=ZONE_ID, start=NOW, end=end, resolution=ReadingResolution.HOUR_1
    )

    assert queries.calls[0]["store_id"] == STORE_ID
    assert queries.calls[0]["zone_id"] == ZONE_ID
    assert queries.calls[0]["start"] == NOW
    assert queries.calls[0]["end"] == end


# ---------------------------------------------------------------------------
# 창의 방향과 표본 수 상한
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("span", [timedelta(0), timedelta(hours=-1)])
def test_a_reversed_or_empty_window_is_rejected(span):
    """끝이 시작보다 앞이거나 같으면 400 — 표본 0개 응답으로 접지 않는다."""
    usecase, queries = _world()

    with pytest.raises(AppException) as caught:
        usecase.execute(
            store_id=STORE_ID,
            zone_id=ZONE_ID,
            start=NOW,
            end=NOW + span,
            resolution=ReadingResolution.HOUR_1,
        )

    assert caught.value.error_code is MobileErrorCode.MOBILE_READING_WINDOW_INVALID
    assert caught.value.status == 400
    # 거절은 조회에 닿기 전이다 — 닿으면 막으려던 넓은 창이 이미 한 번 돈 것이다.
    assert queries.calls == []


def test_a_window_over_the_sample_cap_is_rejected():
    """창÷해상도가 상한을 넘으면 400 — 상한을 서버가 드는 자리다."""
    usecase, queries = _world()

    with pytest.raises(AppException) as caught:
        usecase.execute(
            store_id=STORE_ID,
            zone_id=ZONE_ID,
            start=NOW,
            end=NOW + timedelta(minutes=30 * (MAX_SAMPLES + 1)),
            resolution=ReadingResolution.MINUTES_30,
        )

    assert caught.value.error_code is MobileErrorCode.MOBILE_READING_WINDOW_TOO_WIDE
    assert caught.value.status == 400
    assert queries.calls == []


def test_the_cap_counts_samples_not_hours():
    """같은 창도 해상도를 낮추면 지나간다 — 상한이 재는 것은 기간이 아니라 표본 수다."""
    usecase, queries = _world()
    end = NOW + timedelta(minutes=30 * (MAX_SAMPLES + 1))

    usecase.execute(
        store_id=STORE_ID, zone_id=ZONE_ID, start=NOW, end=end, resolution=ReadingResolution.HOURS_3
    )

    assert len(queries.calls) == 1


def test_the_cap_admits_a_window_that_lands_exactly_on_it():
    """상한과 같은 수는 통과다 — 경계를 배제하면 광고한 최대 창이 실제로는 못 열린다."""
    usecase, queries = _world()

    usecase.execute(
        store_id=STORE_ID,
        zone_id=ZONE_ID,
        start=NOW,
        end=NOW + timedelta(minutes=30 * MAX_SAMPLES),
        resolution=ReadingResolution.MINUTES_30,
    )

    assert len(queries.calls) == 1


def test_a_partial_last_bucket_counts_as_a_sample():
    """눈금에 딱 안 떨어지는 창은 마지막 조각도 한 표본이다 — 내림으로 세면 상한이 샌다."""
    usecase, queries = _world()

    with pytest.raises(AppException) as caught:
        usecase.execute(
            store_id=STORE_ID,
            zone_id=ZONE_ID,
            start=NOW,
            # 상한만큼의 눈금 + 1분. 내림으로 세면 상한과 같아져 통과해 버린다.
            end=NOW + timedelta(minutes=30 * MAX_SAMPLES + 1),
            resolution=ReadingResolution.MINUTES_30,
        )

    assert caught.value.error_code is MobileErrorCode.MOBILE_READING_WINDOW_TOO_WIDE
    assert queries.calls == []


# ---------------------------------------------------------------------------
# 구역 부재
# ---------------------------------------------------------------------------


def test_a_zone_of_another_store_is_not_found():
    """남의 매장 구역이면 404 — 빈 배열로 접으면 그 id 가 실재한다는 사실이 샌다."""
    usecase, queries = _world(zone_store_id=OTHER_STORE_ID)

    with pytest.raises(AppException) as caught:
        usecase.execute(
            store_id=STORE_ID,
            zone_id=ZONE_ID,
            start=NOW,
            end=NOW + timedelta(hours=6),
            resolution=ReadingResolution.HOUR_1,
        )

    assert caught.value.error_code is ZoneErrorCode.ZONE_NOT_FOUND
    assert caught.value.status == 404
    assert queries.calls == []


def test_an_unknown_zone_is_not_found():
    """아예 없는 구역도 같은 404 다 — 남의 매장 것과 가르면 실재 여부가 새어 나간다."""
    usecase, _ = _world()

    with pytest.raises(AppException) as caught:
        usecase.execute(
            store_id=STORE_ID,
            zone_id=UUID("019700aa-0000-7000-8000-0000000000d9"),
            start=NOW,
            end=NOW + timedelta(hours=6),
            resolution=ReadingResolution.HOUR_1,
        )

    assert caught.value.error_code is ZoneErrorCode.ZONE_NOT_FOUND


def test_a_zone_that_measured_nothing_answers_with_an_empty_series():
    """존재하는 구역의 빈 창은 정상 응답이다 — 부재(404)와 갈린다."""
    usecase, _ = _world([])

    result = usecase.execute(
        store_id=STORE_ID,
        zone_id=ZONE_ID,
        start=NOW,
        end=NOW + timedelta(hours=6),
        resolution=ReadingResolution.HOUR_1,
    )

    assert result.samples == []
    assert result.zone_id == ZONE_ID
    assert result.resolution is ReadingResolution.HOUR_1


# ---------------------------------------------------------------------------
# HTTP 경로 — 모양 거절과 매장 경계의 출처
# ---------------------------------------------------------------------------


class _StubUsecase:
    def __init__(self, result):
        self.result = result
        self.calls: list[dict] = []

    def execute(self, **kwargs):
        self.calls.append(kwargs)
        return self.result


def _client(usecase) -> TestClient:
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(api_v1_router)
    app.dependency_overrides[get_current_session] = lambda: MobileSession(
        member_id=str(MEMBER_ID), store_id=str(STORE_ID), store_role="owner"
    )
    app.dependency_overrides[get_zone_readings_usecase] = lambda: usecase
    return TestClient(app)


def _ok_usecase():
    real, _ = _world()
    return _StubUsecase(
        real.execute(
            store_id=STORE_ID,
            zone_id=ZONE_ID,
            start=NOW,
            end=NOW + timedelta(hours=6),
            resolution=ReadingResolution.HOUR_1,
        )
    )


@pytest.mark.parametrize("sent", ["30m", "1h", "3h", "1d"])
def test_the_closed_set_resolutions_are_accepted(sent):
    """닫힌 집합 넷은 그대로 유즈케이스에 닿는다."""
    usecase = _ok_usecase()

    response = _client(usecase).get(
        f"/api/v1/mobile/zones/{ZONE_ID}/readings",
        params={"from": "2026-09-14T00:00:00+09:00", "to": "2026-09-15T00:00:00+09:00", "resolution": sent},
    )

    assert response.status_code == 200, response.text
    assert usecase.calls[0]["resolution"] is ReadingResolution(sent)


@pytest.mark.parametrize("sent", ["5m", "2d", "60", ""])
def test_a_resolution_outside_the_closed_set_is_422(sent):
    """셋 밖의 해상도는 모양 거절이다 — 유즈케이스에 닿지도 않는다."""
    usecase = _ok_usecase()

    response = _client(usecase).get(
        f"/api/v1/mobile/zones/{ZONE_ID}/readings",
        params={"from": "2026-09-14T00:00:00+09:00", "to": "2026-09-15T00:00:00+09:00", "resolution": sent},
    )

    assert response.status_code == 422, response.text
    assert usecase.calls == []


def test_a_timestamp_without_an_offset_is_422():
    """오프셋 없는 시각은 어느 순간인지가 안 정해진다 — 창을 잴 수조차 없으므로 모양 거절이다."""
    usecase = _ok_usecase()

    response = _client(usecase).get(
        f"/api/v1/mobile/zones/{ZONE_ID}/readings",
        params={"from": "2026-09-14T00:00:00", "to": "2026-09-15T00:00:00"},
    )

    assert response.status_code == 422, response.text
    assert usecase.calls == []


def test_the_window_is_required():
    """창 없이는 못 묻는다 — 기본 창을 서버가 지어내면 화면이 안 물은 구간이 그려진다."""
    usecase = _ok_usecase()

    response = _client(usecase).get(f"/api/v1/mobile/zones/{ZONE_ID}/readings")

    assert response.status_code == 422, response.text
    assert usecase.calls == []


def test_the_store_comes_from_the_session_not_the_request():
    """매장은 세션에서만 나온다 — 질의로 보낸 매장은 응답에 아무 영향이 없다."""
    usecase = _ok_usecase()

    response = _client(usecase).get(
        f"/api/v1/mobile/zones/{ZONE_ID}/readings",
        params={
            "from": "2026-09-14T00:00:00+09:00",
            "to": "2026-09-15T00:00:00+09:00",
            "store_id": str(OTHER_STORE_ID),
        },
    )

    assert response.status_code == 200, response.text
    assert usecase.calls[0]["store_id"] == STORE_ID


def test_the_default_resolution_is_one_hour():
    """통계 탭이 처음 여는 창이 하루라 기본이 1시간이다."""
    usecase = _ok_usecase()

    response = _client(usecase).get(
        f"/api/v1/mobile/zones/{ZONE_ID}/readings",
        params={"from": "2026-09-14T00:00:00+09:00", "to": "2026-09-15T00:00:00+09:00"},
    )

    assert response.status_code == 200, response.text
    assert usecase.calls[0]["resolution"] is ReadingResolution.HOUR_1


def test_a_month_passes_at_day_resolution():
    """한 달을 하루 눈금으로 물으면 지나간다 — `1d` 가 그 창을 위해 있다.

    셋만 있던 때는 한 달의 최대 눈금이 3시간이라 240 표본이었다. 상한에 걸리지는 않았지만
    사장님이 한 달을 볼 때 묻는 것은 *"날마다 몇 도였나"* 라 눈금이 하루여야 짝이 맞는다.
    """
    usecase, queries = _world()
    end = NOW + timedelta(days=30)

    usecase.execute(
        store_id=STORE_ID, zone_id=ZONE_ID, start=NOW, end=end, resolution=ReadingResolution.DAY_1
    )

    assert queries.calls[-1]["bucket"] == timedelta(days=1)
