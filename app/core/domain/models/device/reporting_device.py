"""domain · Entity(공통) — 스스로 보고해서 살아 있음을 알리는 장비.

허브와 노드는 종류가 다르지만 **같은 방식으로 살아 있다** — 주기적으로 보고하고, 그것이
끊기면 죽은 것으로 보인다. 그 부분만 여기 모은다. 임계는 각자 다르므로 상속하는 쪽이
`OFFLINE_THRESHOLD_SECONDS` 를 선언한다.

**저장된 상태와 보이는 상태는 다르다.** 장비는 스스로 "나 죽었다"를 알릴 수 없어서,
마지막 수신이 임계보다 오래됐으면 조회 시 오프라인으로 **본다**. 저장값은 안 건드린다.

**pydantic 모델이 아니다.** 필드는 상속하는 엔티티가 각자 든다 — 여기 두면 상속 순서가
응답 JSON 키 순서를 바꾸는데, 그 엔티티들은 DTO 없이 밖으로 나간다. 여기는 그 필드를 읽는
판정과 전이만 둔다.

**짝 — 한쪽을 고치면 다른 쪽도 따라가야 한다.**

    파이썬   Hub/Node.effective_status(now)   이미 세운 엔티티에게 묻는다
    SQL      소유자가 없다                    아직 아무도 안 맡았다

`postgres_store_repository` 의 매장 목록 집계가 같은 판정을 SQL CASE 로 직접 적는다.
임계·기준시각·coalesce 폴백까지 아래 함수와 대응하는데 **그쪽은 DB 시계를 쓴다.**
`persistence/device_clauses` 로 뽑아 `member_clauses` 와 같은 모양을 만드는 것이
다음 자리다(격자 G-3).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import ClassVar, Optional

from app.core.domain.models.device.enums.device_status import DeviceStatus


class ReportingDevice:
    """보고로 생사를 알리는 장비의 공통 판정·전이."""

    # 이 타입이 **이름으로 읽는** 자식 필드. 부모에 선언하지 않는 이유는 위 대로
    # 필드 순서가 밀리기 때문인데, 그러면 계약이 코드 어디에도 없어진다 — 자식이 필드
    # 이름을 바꿔도 클래스 정의는 통과하고 **그 메서드를 부를 때에야** AttributeError 가
    # 난다. 아래 훅이 그것을 클래스 정의 시점으로 당긴다(import 만 해도 터진다).
    REQUIRED_FIELDS: ClassVar[tuple[str, ...]] = (
        "status",
        "last_seen_at",
        "created_at",
        "updated_at",
    )

    # 임계도 같은 계약인데 **pydantic 필드가 아니라 클래스 상수**라 `model_fields` 에 안
    # 잡힌다 — 위 목록과 따로 세야 한다. 빠뜨리면 `effective_status` 의 기본 인자를
    # 계산할 때 터지고, 그 자리는 조회 경로라 평소엔 안 밟힌다.
    REQUIRED_CLASS_ATTRS: ClassVar[tuple[str, ...]] = ("OFFLINE_THRESHOLD_SECONDS",)

    @classmethod
    def __pydantic_init_subclass__(cls, **kwargs: object) -> None:
        """pydantic 이 자식 모델을 다 세운 뒤 부르는 훅 — 여기서 계약을 확인한다."""
        super().__pydantic_init_subclass__(**kwargs)  # type: ignore[misc]
        missing = [f for f in ReportingDevice.REQUIRED_FIELDS if f not in cls.model_fields]
        if missing:
            raise TypeError(
                f"{cls.__name__} 이 ReportingDevice 를 상속했지만 {missing} 이 없다 — "
                "그 이름으로 읽는 판정(effective_status·mark_seen)이 런타임에 터진다."
            )
        missing_attrs = [a for a in ReportingDevice.REQUIRED_CLASS_ATTRS if not hasattr(cls, a)]
        if missing_attrs:
            raise TypeError(
                f"{cls.__name__} 이 ReportingDevice 를 상속했지만 {missing_attrs} 를 안 정했다 — "
                "임계 없이는 '얼마나 조용하면 끊긴 것인가'에 답할 수 없다."
            )

    # 이보다 오래 조용하면 끊긴 것으로 본다. 상속하는 쪽이 자기 보고 주기에 맞춰 덮는다.
    #
    # **이건 기본값이지 유일한 값이 아니다.** 운영 튜닝을 위해 임계가 설정으로 주입된다
    # (`Settings.device_offline_threshold_seconds`·`hub_…` → 저장소 생성자). 그래서 판정
    # 메서드가 `threshold_seconds` 를 선택 인자로 받는다 — 주입받은 쪽은 그것을 넘기고,
    # 안 넘기면 이 기본값을 쓴다. 넘길 자리를 안 두면 환경변수 튜닝이 조용히 무시된다.
    #
    # **짝** — `common/config.py` 의 기본값과 두 벌이다(둘 다 90 / 900). `common` 은
    # `core` 보다 아래 층이라 도메인을 참조할 수 없어 합칠 수 없다. 한쪽을 고치면 다른
    # 쪽도 따라가야 한다.
    OFFLINE_THRESHOLD_SECONDS: ClassVar[int]

    @staticmethod
    def judge_status(
        *,
        status: DeviceStatus | str,
        last_seen_at: Optional[datetime],
        created_at: Optional[datetime],
        now: datetime,
        threshold_seconds: int,
    ) -> DeviceStatus | str:
        """원시값만으로 표시용 상태를 낸다 — **엔티티를 못 세우는 자리**를 위한 자리다.

        엔티티가 있으면 `effective_status(now)` 를 쓴다. 저장소가 행만 손에 쥔 채 판정해야
        할 때 이쪽을 부른다.

        임계는 "살아 있다고 적힌 것이 사실인가"만 묻는다 — 수신 중이 아니면 저장값 그대로다.
        기준 시각은 `last_seen_at`, 없으면 `created_at`(아직 한 번도 보고 안 한 장비에 주는
        유예). 시간대 없는 값은 UTC 로 본다 — 저장소에서 tz 없이 올라오는 값이 있다.
        """
        if status != DeviceStatus.ONLINE:
            return status
        reference = last_seen_at or created_at
        if reference is None:
            return status
        if reference.tzinfo is None:
            reference = reference.replace(tzinfo=timezone.utc)
        if reference < now - timedelta(seconds=threshold_seconds):
            return DeviceStatus.OFFLINE
        return status

    def effective_status(
        self,
        now: datetime,
        *,
        threshold_seconds: int | None = None,
    ) -> DeviceStatus | str:
        """**표시용** 상태를 낸다. 저장값은 건드리지 않는다.

        이 결과를 `status` 에 담으면 안 된다 — 그 엔티티를 쓰기에 재사용하는 순간
        `OFFLINE` 이 DB 로 되돌아 써진다(격자 G-4). **물어보되 담지 않는다.**

        Args:
            now: 판정 시각.
            threshold_seconds: 설정으로 주입받은 임계. 생략하면 기본값을 쓴다 — 주입받은
                쪽(저장소)은 반드시 넘겨야 환경변수 튜닝이 반영된다.
        """
        return self.judge_status(
            status=self.status,
            last_seen_at=self.last_seen_at,
            created_at=self.created_at,
            now=now,
            threshold_seconds=(
                self.OFFLINE_THRESHOLD_SECONDS if threshold_seconds is None else threshold_seconds
            ),
        )

    def is_online(self, now: datetime, *, threshold_seconds: int | None = None) -> bool:
        """지금 살아 있다고 볼 수 있나."""
        return self.effective_status(now, threshold_seconds=threshold_seconds) == DeviceStatus.ONLINE

    def mark_seen(self, *, now: datetime) -> None:
        """보고를 받았다 — 수신 중으로 되돌리고 마지막 수신 시각을 갱신한다.

        전이에 조건을 걸지 않는 이유는 보고가 도착한 이상 살아 있는 것이 사실이기 때문이다.
        """
        self.status = DeviceStatus.ONLINE
        self.last_seen_at = now
        self.updated_at = now
