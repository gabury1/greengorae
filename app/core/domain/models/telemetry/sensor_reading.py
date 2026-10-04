"""domain · Entity — 센서 리딩."""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from typing import ClassVar, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, model_validator
from uuid6 import uuid7

from app.common.error import AppException, TelemetryErrorCode


class SensorReading(BaseModel):
    model_config = ConfigDict(validate_default=True, validate_assignment=True)

    # 저장 제약 `ck_sensor_readings_humidity` 와 짝. 온도는 범위를 두지 않는다 — 물리적으로
    # 타당한 값을 정할 근거(펌웨어·센서 스펙)가 레포 어디에도 없다. 지어낸 숫자를 걸면
    # 정상 측정값을 거부할 수 있다(`rated_kw` 가 같은 이유로 실측 뒤에야 범위를 잡았다).
    HUMIDITY_LIMITS: ClassVar[tuple[Decimal, Decimal]] = (Decimal("0"), Decimal("100"))

    # 이보다 오래 안 들어오면 오래된 것으로 본다. **이 임계의 소유자는 여기다** — 파이썬
    # 사본을 다른 층에 두면 같은 판정이 자리마다 갈린다. `common/config.py` 의 5분/15분
    # (freshness 배너)과는 다른 임계다 — 그건 "지연 배너를 언제 띄우나"라는 화면 규칙이라
    # 여기로 옮기지 않는다.
    STALE_AFTER: ClassVar[timedelta] = timedelta(minutes=10)

    id: UUID
    node_id: UUID
    # 저장되는 순간 이 노드가 속한 존. **없을 수 있다** — 에어컨에 안 물린 노드, 존에 배정
    # 안 된 에어컨의 노드도 리딩은 저장한다(`sensor_readings.zone_id` nullable). 조회 순간의
    # 매핑을 따라가지 않으므로 노드를 다른 존·매장으로 옮겨도 이 값은 그대로다. 매장은
    # 그 존의 `store_id` 로 따라온다.
    zone_id: Optional[UUID] = None
    temperature: Decimal
    humidity: Optional[Decimal] = None
    extra: Optional[dict] = None
    measured_at: datetime
    created_at: datetime

    @model_validator(mode="after")
    def _reject_naive_measured_at(self) -> "SensorReading":
        # naive datetime을 흘리면 "언제 잰 값인가"가 서버 로컬시간 가정에 흔들린다
        # (`ControlOverride` 가 같은 문제를 같은 방식으로 막는다).
        if self.measured_at.tzinfo is None:
            raise ValueError("measured_at must be timezone-aware (naive datetime 금지)")
        return self

    # ── 생성 ────────────────────────────────────────────────────────────────

    @classmethod
    def record(
        cls,
        *,
        node_id: UUID,
        temperature: float | Decimal,
        measured_at: datetime,
        now: datetime,
        humidity: float | Decimal | None = None,
        # 노드가 실어 보낸 부속 계측. **도메인이 안을 안 깐다**(키를 읽는 코드가 0) 이라
        # Vo 로 세우지 않는다 — Entity.md §2 의 예외.
        extra: dict | None = None,
        zone_id: UUID | None = None,
    ) -> SensorReading:
        """센서 리딩 한 건을 기록한다.

        온도는 필수다 — 측정값이 없는 리포트(IR 헬스 신호 등)는 애초에 이 메서드를 부를
        수 없다. 식별자는 여기서 만든다.

        Args:
            node_id: 이 값을 낸 노드.
            temperature: 측정 온도.
            measured_at: 측정(서버 확정) 시각. aware 여야 한다.
            now: 기록 시각.
            humidity: 측정 습도. 모르면 생략한다.
            extra: 부가 측정치(조도·순번 등). 빈 dict 는 "부가필드 없음"으로 `None` 이 된다.
            zone_id: 저장 순간 이 노드가 속한 존. 모르면 생략한다. 그 존이 실재하는지는
                여기서 안 본다(엔티티가 다른 행을 조회할 수 없다) — 마지막 그물은 FK
                `fk_sensor_readings_zone_id_zones` 다.
        Returns:
            새 센서 리딩.
        Raises:
            AppException: 습도가 0~100 범위 밖이면
                TelemetryErrorCode.SENSOR_READING_HUMIDITY_OUT_OF_RANGE.
        """
        return cls(
            id=uuid7(),
            node_id=node_id,
            zone_id=zone_id,
            temperature=Decimal(str(temperature)),
            humidity=cls.ensure_humidity(humidity),
            extra=extra or None,
            measured_at=measured_at,
            created_at=now,
        )

    # ── 질문 ──────────────────────────────────────────────────────────────

    def is_stale(self, now: datetime, *, stale_after: timedelta | None = None) -> bool:
        """지금 기준으로 오래된 값인가."""
        return self.judge_stale(self.measured_at, now, stale_after=stale_after)

    @staticmethod
    def judge_stale(
        seen_at: datetime | None,
        now: datetime,
        *,
        stale_after: timedelta | None = None,
    ) -> bool:
        """원시 시각만으로 오래됐나를 판정한다 — **엔티티를 못 세우는 자리**를 위한 것이다.

        조회 View 가 이미 집계한 `latest_sensor_seen_at` 처럼 엔티티를 세울 수 없는 자리가
        있다(`get_mobile_home_usecase` 가 그렇다). 그 자리는 이쪽을 쓴다.

        Args:
            seen_at: 마지막 수신 시각. 아예 없으면(`None`) 오래된 것으로 본다.
            now: 판정 시각.
            stale_after: 임계. 생략하면 `STALE_AFTER` 를 쓴다.
        """
        if seen_at is None:
            return True
        threshold = SensorReading.STALE_AFTER if stale_after is None else stale_after
        return now - seen_at >= threshold

    # ── 값 규칙 ───────────────────────────────────────────────────────────

    @classmethod
    def ensure_humidity(cls, humidity: float | Decimal | None) -> Decimal | None:
        """습도가 0~100 범위인지 확인하고 `Decimal` 로 돌려준다.

        Raises:
            AppException: 범위 밖이면 SENSOR_READING_HUMIDITY_OUT_OF_RANGE.
        """
        if humidity is None:
            return None
        value = Decimal(str(humidity))
        minimum, maximum = cls.HUMIDITY_LIMITS
        if not (minimum <= value <= maximum):
            raise AppException(TelemetryErrorCode.SENSOR_READING_HUMIDITY_OUT_OF_RANGE)
        return value
