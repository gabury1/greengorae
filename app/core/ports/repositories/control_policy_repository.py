"""ControlPolicyRepository 포트 — 매장 대표 제어정책(control_policies)의 쓰기 계약.

정본 6슬롯 중 점유자가 **하나도 없다** — 이 포트에는 원자 `retune` 하나뿐이다.
빈 슬롯을 선언하지 않는다(03 §5).

WHY `StoreRepository` 에서 떼어냈나: 한 클래스에 엔티티가 둘이면 CRUD 슬롯이 두 벌
충돌해 슬롯화가 성립하지 않는다(03 §선행 조건이 이 분리를 명시한다). 구
`postgres_store_repository.update_store_temperature_range` 가 매장 저장소에 얹혀
있었던 근거는 "같은 한 행의 CRUD 가 두 저장소로 갈리면 안 된다" 였는데, 그 근거의
나머지 두 다리(생성·조회)는 이 판에서 각각 `StoreRepository.provision`(원자성 때문에
잔류)과 `StoreQueries.get_settings`(조회 갈래)로 이미 갈렸다.

──────────────────────────────────────────────────────────────────────────────
WHY `ControlPolicy` 엔티티를 이번 판에 세우지 않았나 (04 §7 의 P1-d 판단)
──────────────────────────────────────────────────────────────────────────────
04 §「엔티티에 새로 필요한 메서드」는 `ControlPolicy` 엔티티 신설 +
`change_temperature_range(min, max, *, now)` 를 적어 뒀다. 이번 판은 **세우지 않는다.**
근거 넷 — 셋은 세우면 생기는 손해고, 하나는 세워도 안 생기는 이득이다.

① **클램프가 저장값을 입력으로 쓴다.** `default_target_temp` 의
   `greatest(min, least(default, max))` 는 "지금 저장된 default" 를 읽어 계산한다.
   엔티티를 세우려면 SELECT → mutate → UPDATE 가 되는데, 그 사이를 막으려면 행 락이
   필요하다. 즉 **조건부 단문 CAS 였던 것이 락 잡는 RMW 로 바뀐다** — 계약을 조용히
   바꾸지 않는다는 이 판의 규율에 정면으로 걸린다. 어댑터의 기존 주석이 그 경쟁을
   이미 명시적으로 근거로 들고 있다.
② **반환 타입이 엔티티가 아니다.** 04 §7 배치표의 시그니처가
   `-> TemperatureRange | None` 이다. 호출자(모바일 온도범위 변경)가 쓰는 것도 그
   값객체 하나뿐이라, 엔티티를 세워도 경계에서 다시 값객체로 접힌다.
③ **복원이 새 실패 경로를 만든다.** 정본 복원은 엄격해야 하는데(03 §2단계),
   `control_policies` 에는 16~30℃ CHECK 가 없고 `TemperatureRange` VO 는 그 범위를
   강제한다. 범위 밖 legacy 행(구 `_mobile_temperature_range_or_none` 주석이 방어
   대상으로 든 바로 그것)을 엄격 복원하면 **오늘 200 인 쓰기가 500 이 된다.**
④ **팩토리 호출부가 0이 된다.** ①~③ 때문에 `retune` 이 엔티티를 안 쓰게 되므로,
   지금 세우면 프로덕션 호출부 0인 엔티티가 하나 더 생긴다 — 이 카드가 고치러 온
   문제(`Store` 호출부 0)를 그대로 재생산하는 셈이다.

`TemperatureRange` 값객체(16~30℃)는 이미
`domain/models/control/values/temperature_range.py` 에 있다 — **중복 정의하지 않는다.**

주요 협력자:
  · 구현체 PostgresControlPolicyRepository (outbound 어댑터).
  · app.core.application.store.settings.UpdateStoreTemperatureRangeUsecase.
"""

from datetime import datetime
from typing import Optional, Protocol
from uuid import UUID

from app.core.domain.models import TemperatureRange


class ControlPolicyRepository(Protocol):
    """매장 대표 제어정책의 원자 갱신 계약."""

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
            store_id: 대상 매장. **UUID 다**(구 계약은 `str` 이었다).
            min_temp: 새 하한(℃).
            max_temp: 새 상한(℃).
            now: `updated_at` 에 찍을 앱 시계 시각.
                ⚠️ **이 슬롯이 그 컬럼을 앱 시계로 옮겼다**(구
                `postgres_store_repository.update_store_temperature_range` 는
                `updated_at=func.now()` 였다). 그래서 한 컬럼에 두 시계가 섞인다 —
                `retune` 만 앱 시계이고, **같은 운영 경로인**
                `postgres_store_repository._insert_default_control_policy`(신규 매장
                기본 정책)는 `server_default now()` 에 맡긴다. dev 시드 upsert 와
                Alembic 백필도 DB 시계다. `aircons` 와 **모양이 다르다** — 거긴 운영이
                전부 앱 시계이고 dev 만 갈렸다. 여기서 "dev 만 갈렸다"로 읽지 마라.
                감수 근거는 clock 규약 §4 판정 (b): `control_policies.updated_at` 을
                **읽는 코드를 찾지 못했다** — 정렬 키도 커서도 아니고 wire DTO 에도 없어
                두 시계가 섞여도 비교할 곳이 없다. 세는 법:
                `grep -rn "control_policies" app --include=*.py` 를 돌리고, 그 출력에
                `updated_at` 을 select·정렬·wire 로 옮기는 줄이 있는지
                본다. **부재를 직접 grep 하지 않는다** — `ControlPolicyRow.updated_at` 로
                좁히면 빈 출력이 돌아오는데, 그것이 "소비자가 없다" 인지 "심볼 철자가
                바뀌어 명령이 썩었다" 인지 구별해 주지 않는다.
                "없다" 가 아니라 "그때 돌린 grep 한 번" 이 근거다. 쓰기 목록의 정본은
                `tests/unit/test_clock_injection_convention.py` 의 `_TIMESTAMP_WRITERS`
                이고, 판정 전문은 `app/common/clock.py` §6 에 있다.
        Returns:
            반영된 온도범위. 대상 정책이 없으면 `None`.
        """
        ...
