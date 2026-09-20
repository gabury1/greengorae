"""domain/services/zone — 존 대표 실온 판정의 경계 테스트.

`ListZonesUsecase._temperatures` 였던 것을 승격한 도메인 서비스다(S4 C1). 여기서 못박는
것은 넷이다.

1. **평균이 배정 에어컨들의 최신 리딩 산술 평균인가** — 소수 첫째 자리에서 반올림한다.
2. **stale 판정이 도메인 임계(`SensorReading.STALE_AFTER`)를 쓰는가** — 오래된 리딩은
   평균에서 빠진다.
3. **잴 값이 0개인 존은 키가 아예 없는가** — "0대"와 "평균 미상"을 같은 모양으로 접지
   않는다는 계약(모듈 docstring).
4. **미배정 리딩이 어느 존에도 안 섞이는가.**

발사기(S4 C4)와 존 목록(`ListZonesUsecase`)이 이 서비스 하나를 함께 쓴다 — 그래서 입력은
포트 계약 타입(`StoreAirconSnapshotView`)이지 유즈케이스 전용 모양이 아니다.
"""

from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from app.core.domain.models.telemetry.sensor_reading import SensorReading
from app.core.domain.services.zone.zone_temperature_service import ZoneTemperatureService
from app.core.ports.contracts.store import StoreAirconSnapshotView

NOW = datetime(2026, 9, 21, 9, 0, 0, tzinfo=timezone.utc)


def _reading(zone_id: UUID | None, temperature_c: float | None, *, seen_at=NOW) -> StoreAirconSnapshotView:
    return StoreAirconSnapshotView(
        aircon_id=str(uuid4()),
        aircon_name="에어컨",
        zone_id=str(zone_id) if zone_id is not None else None,
        latest_temperature_c=temperature_c,
        latest_sensor_seen_at=seen_at,
    )


def test_대표_온도가_배정_에어컨들의_평균이다():
    zone_id = uuid4()
    service = ZoneTemperatureService()

    result = service.temperatures_by_zone([_reading(zone_id, 24.0), _reading(zone_id, 25.0)], NOW)

    assert result[zone_id] == 24.5


def test_대표_온도가_소수_첫째자리에서_반올림된다():
    zone_id = uuid4()
    service = ZoneTemperatureService()

    result = service.temperatures_by_zone(
        [_reading(zone_id, 24.0), _reading(zone_id, 24.0), _reading(zone_id, 25.0)], NOW
    )

    assert result[zone_id] == 24.3


def test_오래된_리딩은_평균에서_빠진다():
    zone_id = uuid4()
    service = ZoneTemperatureService()

    result = service.temperatures_by_zone(
        [
            _reading(zone_id, 24.0, seen_at=NOW - SensorReading.STALE_AFTER + timedelta(minutes=1)),
            _reading(zone_id, 30.0, seen_at=NOW - SensorReading.STALE_AFTER),
        ],
        NOW,
    )

    assert result[zone_id] == 24.0


def test_잴_값이_0개인_존은_키가_아예_없다():
    zone_id = uuid4()
    service = ZoneTemperatureService()

    result = service.temperatures_by_zone([_reading(zone_id, 24.0, seen_at=NOW - timedelta(hours=3))], NOW)

    assert zone_id not in result


def test_빈_스냅샷은_빈_딕셔너리다():
    service = ZoneTemperatureService()

    assert service.temperatures_by_zone([], NOW) == {}


def test_미배정_리딩은_어느_존에도_안_섞인다():
    zone_id = uuid4()
    service = ZoneTemperatureService()

    result = service.temperatures_by_zone([_reading(zone_id, 24.0), _reading(None, 30.0)], NOW)

    assert result[zone_id] == 24.0
