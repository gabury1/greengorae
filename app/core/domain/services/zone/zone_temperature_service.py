"""domain · Service — 배정 에어컨들의 최신 리딩에서 존 대표 실온을 낸다."""

from datetime import datetime
from uuid import UUID

from app.core.domain.models.telemetry.sensor_reading import SensorReading
from app.core.ports.contracts.store import StoreAirconSnapshotView

# 대표 온도를 소수 몇째 자리까지 내는가. 센서가 0.1℃ 단위로 올리므로 평균도 그 자리까지만
# 남긴다 — 더 내면 화면에 `24.333333` 이 뜨고, 덜 내면 존 사이 차이가 뭉개진다.
TEMPERATURE_DECIMALS = 1


class ZoneTemperatureService:
    """존별 대표 실온 — 배정 에어컨들의 stale 아닌 최신 리딩 평균.

    `ListZonesUsecase._temperatures` 였던 것을 승격했다(S4 C1) — 발사기의 규칙 판정
    (`RuleJudgementService`)이 존 목록과 **같은 계산**을 써야 화면과 실제가 갈리지 않는다.

    ⚠️ **단위는 센서가 아니라 에어컨이다.** 재료(`StoreAirconSnapshotView`)가 에어컨별
    최신 리딩 한 건씩이라, 이 평균은 정확히는 "그 존에 배정된 에어컨들의 최신 리딩 평균"
    이다. 정본 문서(`시간표 규칙 스키마·API.md` §4)는 이것을 "신선한 센서 평균"이라
    적어 뒀는데, 존마다 센서가 하나뿐인 지금은 결과가 같아서 그렇게 읽어도 틀리지
    않지만, 에어컨 한 대에 센서가 둘 붙거나 존에 에어컨이 둘 붙는 날에는 "에어컨별
    최신값의 평균"과 "그 존이 낸 모든 센서의 평균"이 갈린다. 이 문단이 정본이다.
    """

    def temperatures_by_zone(
        self, snapshots: list[StoreAirconSnapshotView], now: datetime
    ) -> dict[UUID, float]:
        """존별 대표 실온 — 매장 스냅샷(에어컨별 최신 리딩)을 존 축으로 접는다.

        Args:
            snapshots: 매장의 에어컨별 최신 리딩. 미배정 에어컨(`zone_id is None`)과
                온도가 없는 에어컨(`latest_temperature_c is None`)은 셈에서 빠진다.
            now: 신선도 판정 시각. `SensorReading.judge_stale` 이 이 값과
                `latest_sensor_seen_at` 의 차를 `SensorReading.STALE_AFTER` 와 견준다.
        Returns:
            존 id → 대표 실온(소수 첫째 자리 반올림). **잴 값이 하나도 없는 존은 키가
            아예 없다** — "0대"와 "평균 미상"을 같은 모양으로 접지 않기 위해서다. 부르는
            쪽은 `dict.get` 으로 `None` 을 받아 그 자리를 비운다.
        """
        readings: dict[UUID, list[float]] = {}
        for snapshot in snapshots:
            if snapshot.zone_id is None or snapshot.latest_temperature_c is None:
                continue
            if SensorReading.judge_stale(
                snapshot.latest_sensor_seen_at, now, stale_after=SensorReading.STALE_AFTER
            ):
                continue
            readings.setdefault(UUID(snapshot.zone_id), []).append(snapshot.latest_temperature_c)
        return {
            zone_id: round(sum(values) / len(values), TEMPERATURE_DECIMALS)
            for zone_id, values in readings.items()
        }
