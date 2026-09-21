"""application · Usecase — 한 구역이 창 안에서 잰 온·습도를 통계 탭 그래프 모양으로 낸다.

**온도와 습도가 한 응답에 함께 실린다.** 통계 탭에서 둘은 칩 하나로 즉시 전환되고 같은
창·같은 눈금을 쓴다(앱·서버 합의 2026-09-14) — 갈라 두면 전환할 때마다 왕복이 한 번씩
생기는데 사장님은 그 둘을 자주 오간다.

**창의 상한을 여기서 든다.** 화면은 하루에서 한 달까지 연속으로 줌하므로 막지 않으면 한
달을 30분 눈금으로 물어 표본 천 몇백 개가 한 응답에 실린다. 그 판단을 화면에 맡기지 않는
것은, 맡기면 그 규율이 클라이언트 수만큼 갈리고 그중 하나가 안 지키는 날 서버가 먼저
무너지기 때문이다.

- 밟는 순서: 요청 모양 판정(창 방향 → 표본 수) → 구역 실재 확인 → 눈금 조회 → 화면 계약.
- 규칙을 맡기는 협력자: 없다. 눈금 셋과 표본 상한은 **이 창구의 입력 계약**이지 구역
  업무 규칙이 아니라, 도메인으로 올리지 않았다(엔티티에 두면 값 규칙의 소유자가 둘이 된다).
- 트랜잭션을 열지 않는다 — 읽기 둘이고 각자 자기 세션에서 끝난다.
- NOTE 그래서 두 읽기 사이가 창이다. 그 사이에 구역이 지워지면 배정이 풀려 **빈 눈금만**
  나간다 — 없는 구역을 404 로 접는 것과 답이 갈리지만, 읽기라 거짓을 저장하지 않는다
  (`GetZoneScheduleUsecase` 가 같은 자리에 같은 메모를 든다).
"""

from datetime import datetime, timedelta
from enum import Enum
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.common.error import AppException, MobileErrorCode, ZoneErrorCode
from app.core.ports.contracts.telemetry import ZoneReadingBucketView
from app.core.ports.queries.reading_series_queries import ReadingSeriesQueries
from app.core.ports.repositories.zone_repository import ZoneRepository


# 한 응답에 실을 수 있는 표본 수의 상한. 넘으면 400 이다.
#
# 1000 인 근거는 화면이 실제로 그리는 폭이다 — 점주 앱의 그래프는 폰 한 화면이라 가로
# 픽셀이 400 언저리고, 그보다 촘촘한 표본은 화면에서 겹쳐 사라진다. 두 배 남짓 여유를
# 둔 것은 가로로 눕혀 보거나 태블릿으로 보는 경우다. 이 수가 곧 허용 창의 넓이를 정한다:
# 30분 눈금면 약 20일, 1시간이면 약 41일, 3시간이면 넉 달, 하루면 두 해가 넘는다.
MAX_SAMPLES = 1000

# 표본 값을 소수 몇째 자리까지 내는가. 센서가 0.1℃ 단위로 올리므로 평균도 그 자리까지만
# 남긴다 — 더 내면 화면에 `24.333333` 이 뜨고, 덜 내면 눈금 사이 차이가 뭉개진다
# (`zone_temperature_service` 모듈의 `TEMPERATURE_DECIMALS` 와 같은 잣대 — 모듈 상수라
# `ZoneTemperatureService` 클래스 속성이 아니다).
READING_DECIMALS = 1


class ReadingInterval(str, Enum):
    """그래프 눈금의 폭 — **넷으로 닫힌 집합**이다. 그 밖의 값은 창구에서 422 다.

    열어 두지 않는 이유가 둘이다. 임의의 분 수를 받으면 (1) 표본 수 상한이 실질적으로
    풀린다 — 1분 눈금으로 하루를 물으면 1440 표본이고, 상한이 그것을 막더라도 창마다
    "얼마까지 되나" 가 달라져 화면이 규칙을 못 배운다. (2) 캐시나 사전 집계를 나중에 얹을
    때 눈금이 열려 있으면 얹을 자리가 없다.

    **`1d` 는 화면이 한 달을 그리는 자리다**(은수 2026-09-15). 셋만 두면 한 달의 최대 눈금이
    3시간이라 240 표본이 되는데, 그것으로도 선은 그려지지만 사장님이 한 달을 볼 때 묻는 것은
    *"날마다 몇 도였나"* 라 눈금이 하루여야 그 물음과 짝이 맞는다.

    눈금의 경계는 **창 시작(`from`)이 정한다** — 조회가 `date_bin` 의 origin 에 그 값을
    넣는다(`PostgresReadingSeriesQueries` 모듈 docstring). 그래서 `1d` 로 물어도 자정 경계가
    UTC 로 밀리지 않는다: 부르는 쪽이 `from` 을 매장 벽시계의 자정으로 주면 거기서부터 잘린다.

    값이 곧 질의 파라미터의 글자다 — 개명은 API 계약 변경이다.
    """

    MINUTES_30 = "30m"
    HOUR_1 = "1h"
    HOURS_3 = "3h"
    DAY_1 = "1d"

    @property
    def bucket(self) -> timedelta:
        """그 눈금의 폭. 조회 포트는 이름이 아니라 폭을 받는다."""
        return _BUCKETS[self]


# 이름 → 폭. Enum 멤버의 `_value_` 를 파싱해 만들지 않는다 — 파싱하면 `"30m"` 이라는
# **API 계약 문자열**이 곧 폭의 정본이 되어, 표기를 바꾸는 순간 눈금이 함께 움직인다.
_BUCKETS = {
    ReadingInterval.MINUTES_30: timedelta(minutes=30),
    ReadingInterval.HOUR_1: timedelta(hours=1),
    ReadingInterval.HOURS_3: timedelta(hours=3),
    ReadingInterval.DAY_1: timedelta(days=1),
}


class ZoneReadingSampleResult(BaseModel):
    """그래프의 점 하나 — *"이 눈금에서 구역은 몇 도, 몇 %였나"*.

    **두 칸이 비어 있어도 배열에 남는다.** 잰 값이 없는 구간이고, 빼면 화면이 시간축을
    표본 차례로 세우다가 눈금을 밀어 버린다 — 남겨야 그 구간을 끊어 그린다.
    """

    model_config = ConfigDict(frozen=True)

    at: datetime  # 눈금의 **시작** 시각. 간격은 봉투의 `interval` 이 말한다
    temperature_c: float | None  # 그 눈금의 평균 온도(℃). `None` 이면 잰 값이 없다
    # 습도(%). 온도가 있어도 빌 수 있다 — 저장부터 nullable 이다(`sensor_readings.humidity`).
    humidity_percent: float | None

    @classmethod
    def of(cls, view: ZoneReadingBucketView) -> "ZoneReadingSampleResult":
        """조회 투영에서 화면 모양으로 옮기며 자리수를 접는다.

        반올림이 조회가 아니라 여기인 것은 자리수가 **화면 어휘**라서다 — 투영이 접어
        오면 다른 화면이 같은 값을 더 촘촘히 볼 길이 없어진다.
        """
        return cls(
            at=view.at,
            temperature_c=_rounded(view.temperature_c),
            humidity_percent=_rounded(view.humidity_percent),
        )


def _rounded(value: float | None) -> float | None:
    """빈 칸은 빈 칸으로 둔 채 자리수만 접는다 — `round(None)` 이 터지는 자리를 막는다."""
    return None if value is None else round(value, READING_DECIMALS)


class ZoneReadingSeriesResult(BaseModel):
    """한 구역의 실측 시계열 한 창.

    **눈금을 되돌려 싣는다.** 표본은 시작 시각만 들고 폭을 안 드므로(그 타입 docstring),
    간격을 아는 자리가 봉투뿐이다. 화면이 보낸 값을 그대로 되비추는 것이지만, 요청을 손에
    안 쥔 채 응답만 캐시해 그리는 자리에서 그 간격이 필요하다.

    **빈 배열이 정상 상태다** — 그 창에 아무것도 안 잰 구역이고(센서를 막 달았거나 매장이
    쉬었다), 그것은 "구역이 없다" 와 다르다. 둘을 가르는 것은 창구이고 여기까지 온 빈
    배열은 *"그때 잰 값이 없다"* 하나만 뜻한다.
    """

    model_config = ConfigDict(frozen=True)

    zone_id: UUID  # 이 시계열의 주인. 표본마다 되풀이하지 않고 봉투가 한 번 든다
    interval: ReadingInterval
    # 표본 0개인 창도 유효 → 가변 기본값이지만 pydantic 이 인스턴스마다 새 리스트를
    # 만들어 공유 위험이 없다(`ZoneScheduleResult.entries` 와 같은 자리).
    samples: list[ZoneReadingSampleResult] = []

    @classmethod
    def of(
        cls, zone_id: UUID, interval: ReadingInterval, buckets: list[ZoneReadingBucketView]
    ) -> "ZoneReadingSeriesResult":
        """눈금 목록을 봉투에 담는다 — 구역 축과 눈금는 인자로 받는다.

        목록이 비면 표본에서 뽑을 것이 없고, 그때 봉투의 주인과 간격이 사라지면 빈 응답이
        어느 구역의 어느 눈금인지 말하지 못한다(`ZoneScheduleResult.of` 와 같은 자리).
        """
        return cls(
            zone_id=zone_id,
            interval=interval,
            samples=[ZoneReadingSampleResult.of(view) for view in buckets],
        )


class GetZoneReadingsUsecase:
    """한 구역의 실측 온·습도를 창과 눈금으로 접어 그래프 모양으로 낸다."""

    def __init__(
        self,
        zone_repository: ZoneRepository,
        reading_series_queries: ReadingSeriesQueries,
    ):
        # 구역 실재만 물으므로 조회 포트(`ZoneQueries`)가 아니라 정본 포트를 받는다 — 그쪽은
        # 배정 에어컨까지 함께 긁어 오는 투영이라 여기서 쓰지 않을 것을 읽는다
        # (`GetZoneScheduleUsecase` 와 같은 자리·같은 근거).
        self.zone_repository = zone_repository
        self.reading_series_queries = reading_series_queries

    def execute(
        self,
        *,
        store_id: UUID,
        zone_id: UUID,
        start: datetime,
        end: datetime,
        interval: ReadingInterval,
    ) -> ZoneReadingSeriesResult:
        """그 구역이 `[start, end)` 동안 잰 값을 그 눈금으로 접어 낸다.

        1. 창의 방향을 본다 — 끝이 시작보다 뒤여야 한다. 아니면 400.
        2. 창을 눈금으로 나눠 표본 수를 세고 상한과 견준다 — 넘으면 400. **조회 전에**
           세는 것은 이 판정의 재료가 요청뿐이라 DB 를 안 봐도 답이 나오기 때문이다.
        3. 구역 실재를 확인한다 — 없거나 남의 매장 것이면 404. 이 확인이 빠지면 없는
           구역과 빈 창이 같은 응답이 된다.
        4. 눈금 평균을 읽는다. 빈 눈금까지 채워 오는 것은 조회 포트의 계약이다.
        5. 화면 모양으로 옮긴다 — 자리수는 Result 가 접는다.

        **1·2 가 3 보다 앞이라도 실재 여부가 새지 않는다.** 두 판정의 재료가 요청뿐이라
        남의 매장 구역 id 를 넣든 없는 id 를 넣든 같은 400 이 나간다 — 새는 것은 답이
        **구역에 따라 갈릴 때**뿐이다.

        Args:
            store_id: 매장 경계. **세션에서만 온다**(라우터 주석) — 두 협력자에 함께 넘겨
                남의 매장 구역을 막는다.
            zone_id: 그래프의 주어인 구역. 배정 에어컨이 둘이면 둘의 리딩이 함께 접힌다.
            start: 창의 시작이자 눈금의 원점. 포함이다.
            end: 창의 끝. 배제다.
            interval: 눈금 폭. 셋으로 닫힌 집합이고 그 밖의 값은 창구(DTO)가 422 로 접는다.

        Returns:
            그 창의 표본 전부. 잰 값이 없는 눈금도 두 칸이 빈 표본으로 자리를 지킨다.

        Raises:
            AppException(MobileErrorCode.MOBILE_READING_WINDOW_INVALID): 창이 뒤집혔거나
                길이가 0일 때.
            AppException(MobileErrorCode.MOBILE_READING_WINDOW_TOO_WIDE): 표본 수가
                `MAX_SAMPLES` 를 넘을 때.
            AppException(ZoneErrorCode.ZONE_NOT_FOUND): 그 매장에 없는 구역일 때. 남의 매장
                구역과 아예 없는 구역을 가르지 않는다 — 가르면 id 실재 여부가 새어 나간다.
        """

        # 1 창의 방향. 길이 0 도 접는다 — 표본 0개 응답은 "그때 잰 값이 없다" 와 같은
        #   모양이라, 화면이 자기 요청이 뒤집혔다는 사실을 못 배운다.
        if end <= start:
            raise AppException(MobileErrorCode.MOBILE_READING_WINDOW_INVALID)

        # 2 표본 수 상한. 정수 나눗셈으로 센다 — 실수로 나누면 한 달치 경계에서 부동소수점
        #   오차가 한 표본을 만들거나 없앤다.
        bucket = interval.bucket
        span = end - start
        samples = span // bucket + (1 if span % bucket else 0)
        if samples > MAX_SAMPLES:
            raise AppException(
                MobileErrorCode.MOBILE_READING_WINDOW_TOO_WIDE,
                detail=f"표본 {samples}개는 한 번에 받을 수 있는 {MAX_SAMPLES}개를 넘습니다",
            )

        # 3 구역 실재. 부재를 값으로 말하는 포트의 답을 여기서 어휘로 옮긴다.
        if self.zone_repository.find(store_id=store_id, zone_id=zone_id) is None:
            raise AppException(ZoneErrorCode.ZONE_NOT_FOUND)

        # 4 눈금 평균. 남의 매장 구역이면 여기서도 빈 눈금뿐이지만, 그 판정은 3 이 이미 지났다.
        buckets = self.reading_series_queries.find_zone_reading_buckets(
            store_id=store_id, zone_id=zone_id, start=start, end=end, bucket=bucket
        )

        # 5 화면 모양으로 옮긴다 — 조회 투영을 그대로 내보내지 않는다.
        return ZoneReadingSeriesResult.of(zone_id, interval, buckets)
