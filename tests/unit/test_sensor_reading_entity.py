"""domain/models/telemetry — SensorReading 엔티티가 흡수한 규칙 테스트.

값 규칙이 도메인 서비스(`report_service`)와 저장소(`postgres_telemetry_repository`)에
흩어져 있었다 — 그중 둘(measured_at UTC 정규화·습도 범위)은 저장소가 지고 있어
PostgresRepository 규율 위반이었다. `SensorReading` 은 지금까지 **생성 호출이 0곳**이라
배선 없이 바로 흡수해도 우회 경로가 안 생긴다(device 와 다른 지점).
"""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest

from app.common.error import AppException, TelemetryErrorCode
from app.core.domain.models.telemetry.sensor_reading import SensorReading


NOW = datetime(2026, 7, 30, 12, 0, tzinfo=timezone.utc)
NODE_ID = uuid4()


def _reading(**overrides) -> SensorReading:
    defaults = dict(
        node_id=NODE_ID,
        temperature=25.3,
        now=NOW,
        measured_at=NOW,
    )
    defaults.update(overrides)
    return SensorReading.record(**defaults)


class TestRecord:
    def test_필수_값으로_기록된다(self):
        reading = _reading()
        assert reading.node_id == NODE_ID
        assert reading.temperature == Decimal("25.3")
        assert reading.measured_at == NOW
        assert reading.created_at == NOW

    def test_식별자는_스스로_만든다(self):
        assert _reading().id != _reading().id

    def test_습도는_생략할_수_있다(self):
        assert _reading().humidity is None

    def test_습도를_주면_기록된다(self):
        assert _reading(humidity=47.0).humidity == Decimal("47.0")

    def test_습도_경계는_통과한다(self):
        assert _reading(humidity=0).humidity == Decimal("0")
        assert _reading(humidity=100).humidity == Decimal("100")

    def test_습도_범위_밖은_거부한다(self):
        for bad in (-0.01, 100.01, -5, 999):
            with pytest.raises(AppException) as exc:
                _reading(humidity=bad)
            assert exc.value.error_code is TelemetryErrorCode.SENSOR_READING_HUMIDITY_OUT_OF_RANGE

    def test_extra가_없으면_None이다(self):
        assert _reading().extra is None

    def test_빈_extra는_None으로_정규화한다(self):
        # report_service 가 하던 "빈 dict면 None으로" 정규화 — 부가필드 없음을 명시.
        assert _reading(extra={}).extra is None

    def test_extra를_그대로_담는다(self):
        extra = {"illuminance_lux": 310.0, "seq": 42}
        assert _reading(extra=extra).extra == extra

    def test_존을_모르면_None이다(self):
        # 에어컨에 안 물린 노드의 리딩도 저장한다 — 존을 모른다고 버리지 않는다.
        assert _reading().zone_id is None

    def test_저장_순간의_존을_그대로_담는다(self):
        zone_id = uuid4()
        assert _reading(zone_id=zone_id).zone_id == zone_id

    def test_측정시각이_naive면_거부한다(self):
        # naive datetime을 흘리면 서버·클라이언트 시각 가정이 흔들린다
        # (ControlOverride 가 같은 문제를 같은 방식으로 막는다).
        with pytest.raises(Exception):
            _reading(measured_at=NOW.replace(tzinfo=None))


class TestStale:
    def test_기본_임계는_10분이다(self):
        assert SensorReading.STALE_AFTER == timedelta(minutes=10)

    def test_임계_안이면_신선하다(self):
        reading = _reading()
        assert reading.is_stale(NOW + timedelta(minutes=9, seconds=59)) is False

    def test_임계를_넘으면_stale이다(self):
        reading = _reading()
        assert reading.is_stale(NOW + timedelta(minutes=10)) is True

    def test_임계를_주입할_수_있다(self):
        reading = _reading()
        assert reading.is_stale(NOW + timedelta(minutes=1), stale_after=timedelta(seconds=30)) is True


class TestJudgeStale:
    """엔티티를 못 세우는 자리(View 원시값)를 위한 static 판정."""

    def test_수신_이력이_없으면_stale이다(self):
        assert SensorReading.judge_stale(None, NOW) is True

    def test_원시값으로도_같은_임계를_쓴다(self):
        seen_at = NOW - timedelta(minutes=5)
        assert SensorReading.judge_stale(seen_at, NOW) is False
        assert SensorReading.judge_stale(seen_at, NOW + timedelta(minutes=6)) is True

    def test_커스텀_임계를_받는다(self):
        seen_at = NOW - timedelta(seconds=601)
        assert SensorReading.judge_stale(seen_at, NOW, stale_after=timedelta(seconds=600)) is True
