"""ports · Repository — 매장 대표 제어정책(control_policies)의 쓰기 계약."""

from datetime import datetime
from typing import Optional, Protocol
from uuid import UUID

from app.core.domain.models import TemperatureRange


class ControlPolicyRepository(Protocol):
    def retune(
        self,
        *,
        store_id: UUID,
        min_temp: float,
        max_temp: float,
        now: datetime,
    ) -> Optional[TemperatureRange]:
        """매장 대표 정책의 목표 온도범위를 재조정하고 반영된 값을 반환한다.

        **원자인 이유**: 대상 선정 술어(`aircon_id IS NULL AND status = 'ACTIVE'` =
        매장 대표 정책, 부분 유니크 `uq_control_policies_active_store_default` 가 1행으로
        캡한다)와 `default_target_temp` 클램프가 **한 UPDATE 문 안**에 있다. 술어가 쓰기
        문장 밖으로 나가면 죽은 행에 쓰고 200 을 주고, 클램프가 밖으로 나가면 저장값을
        읽는 read-then-write 창이 열린다.

        **대상이 없으면 `None` 이다 — 예외가 아니다.** U 슬롯이 아니라 원자라서 그렇다:
        호출자가 "매장은 있는데 활성 정책이 없다" 를 자기 채널 코드
        (`MOBILE_SETTINGS_NOT_FOUND`)로 번역한다. 그게 오늘의 wire 계약이다.

        입력값 검증은 호출측 책임이다(`TemperatureRange` 로 이미 검증됐다). 반환값은
        저장 후 `RETURNING` 으로 되읽은 값이며, 읽기 경로의 관용을 그대로 쓴다 —
        finite 값은 범위 밖이라도 보존하고 비유한(NaN/inf) 값만 `None` 으로 차단한다.

        Args:
            store_id: 대상 매장.
            min_temp: 새 하한(℃).
            max_temp: 새 상한(℃).
            now: `updated_at` 에 찍을 앱 시계 시각.
                NOTE **이 한 컬럼에 두 시계가 섞인다.** 앱 시계는 `retune` 뿐이고,
                **같은 운영 경로인**
                `postgres_store_repository._insert_default_control_policy`(신규 매장
                기본 정책)는 `server_default now()` 에 맡긴다. dev 시드 upsert 와
                Alembic 백필도 DB 시계다. `aircons` 와 **모양이 다르다** — 거긴 운영이
                전부 앱 시계이고 dev 만 갈렸다. 여기서 "dev 만 갈렸다"로 읽지 마라.
                감수 근거는 clock 규약 §4 판정 (b): `control_policies.updated_at` 을
                **읽는 코드를 찾지 못했다** — 정렬 키도 커서도 아니고 wire DTO 에도 없어
                두 시계가 섞여도 비교할 곳이 없다. 다시 재는 법:
                `grep -rn "control_policies" app --include=*.py` 를 돌리고, 그 출력에
                `updated_at` 을 select·정렬·wire 로 옮기는 줄이 있는지
                본다. **부재를 직접 grep 하지 않는다** — `ControlPolicyRow.updated_at` 로
                좁히면 빈 출력이 돌아오는데, 그것이 "소비자가 없다" 인지 "심볼 철자가
                바뀌어 명령이 썩었다" 인지 구별해 주지 않는다. 쓰기 목록의 정본은
                `tests/unit/test_clock_injection_convention.py` 의 `_TIMESTAMP_WRITERS`
                이고, 판정 전문은 `app/common/clock.py` §6 에 있다.
        Returns:
            반영된 온도범위. 대상 정책이 없으면 `None`.
        """
        ...
