"""domain/models — store 도메인의 엔티티: Store.

매장. 식별자로 추적되고 생애주기 상태가 전이하므로 엔티티다.
값 제약은 품고 있는 값객체가 소유하고, 이 타입은 상태 전이만 진다.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, ClassVar, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from uuid6 import uuid7

from app.common.error import AppException, StoreErrorCode
from app.core.domain.models.store.enums.store_status import StoreStatus
from app.core.domain.models.store.values.schedule import StoreSchedule


class Store(BaseModel):
    # 둘 다 pydantic 기본이 off다. 끄면 기본값과 대입이 검증을 건너뛴다.
    # 이 타입은 상태를 대입으로 바꾼다(`change_profile` 의 `setattr` · 전이 메서드 넷) —
    # 끄면 그 대입이 검증을 건너뛰어, 타입이 어긋난 값이 그대로 앉는다.
    model_config = ConfigDict(validate_default=True, validate_assignment=True)

    # 사용자 입력 필드의 길이 범위 (최소, 최대) — 무엇이 얼마나 길 수 있는지의 단일 진실원.
    #
    # 최대는 넉넉하게, 최소는 느슨하게 잡는다. 조이면 정상 입력을 막는데, 그 손해가 헐거워서
    # 생기는 손해보다 크다 — 빈 값은 어차피 `…FIELD_EMPTY` 가 따로 막는다.
    #
    # **필드 제약이 아니라 쓰기 경로 검사다.** 필드에 `min_length`/`max_length` 를 걸면
    # 저장소 복원 경로에도 걸려, 범위를 벗어난 옛 행이 하나라도 있으면 그 매장 조회가 통째로
    # 터진다. 새로 들어오는 값만 막고 옛 값은 읽힌다.
    #
    # (2026-07-30 프로덕션 실측 — 이게 가정이 아니라 사실이다.
    #  최대는 여유롭다: 상호 4~12자·주소 0~23자로 상한에 한참 못 미친다.
    #  **최소를 어기는 행이 실제로 있다**: 매장 3개 중 주소가 빈 값인 것이 2개, 지역은 3개
    #  전부 빈 값이다. 필드 제약으로 걸었다면 매장 셋 중 둘이 조회 불가였다.
    #  다시 재려면: `SELECT min(length(address)), max(length(address)) FROM stores;`)
    #
    # 저장 제약과 아직 짝이 아니다 — DB 쪽에 대응하는 CHECK 가 없어 이 코드를 우회한
    # 쓰기는 여전히 범위 밖 값을 넣을 수 있다. 배선 전환으로 쓰기가 이 타입을 거치게 된 뒤
    # 마이그레이션으로 맞춘다.
    LENGTH_LIMITS: ClassVar[dict[str, tuple[int, int]]] = {
        "name": (2, 40),  # 한 글자 상호는 사실상 오타. 위로는 프랜차이즈 긴 상호를 위해 여유
        # 최소 3 은 "서울시" 같은 대략적 주소를 통과시키는 선이다. 5 로 잡았다가 테스트가
        # 잡았다 — 어디까지가 주소인지는 우리가 정할 일이 아니고, 막아서 얻는 것보다
        # 정상 입력을 막아 잃는 것이 크다.
        "address": (3, 200),
        "region": (2, 30),  # 짧은 라벨
        "store_type": (2, 30),  # 짧은 라벨
    }

    id: UUID
    name: str
    address: str
    region: str
    store_type: str

    # 신규 매장 초기 상태의 단일 진실원 — 저장소의 컬럼 기본값과 같은 값을 여기서 선언한다.
    status: StoreStatus = StoreStatus.ONBOARDING

    floor_area_m2: Optional[Decimal] = None  # 면적. 반올림 오차를 피하려 Decimal
    aircon_count: int = 0

    # 영업시간이 두 벌로 존재한다 — 이 필드와 아래 `schedule.operating`.
    #
    #    **정본은 `schedule` 이다**(은수 결정 2026-07-30). 가르는 근거는 "무엇이 판정에
    #    쓰이는가"다 — 영업 중인가·특별일·공휴일 판정은 `store_schedule_service` 가
    #    `schedule.operating` 만 읽는다. 이 필드는 모바일 설정 화면이 저장·조회하는 값일 뿐
    #    어떤 판정에도 들어가지 않는다.
    #
    #    그래서 **사장님이 모바일에서 바꾼 영업시간은 제어에 반영되지 않는다.** 둘을 잇는
    #    코드가 없기 때문이다. 통합 전까지 두 벌인 사실을 숨기지 않는다.
    #
    #    지우지 않는다 — 모바일 설정 경로(`GET/PUT /mobile/settings`)가 아직 이 값을
    #    읽고 쓴다. 새 코드는 `schedule` 을 쓰고, 이 필드는 그 경로가 옮겨간 뒤에 걷는다.
    business_hours: Optional[dict[str, Any]] = None

    # 영업·제어 일정의 **정본**. 위 `business_hours` 와 겹치지만 판정이 읽는 것은 이쪽이다.
    schedule: StoreSchedule = StoreSchedule()

    last_occupied: Optional[bool] = None  # 마지막 재실 판정 결과. 아직 판정 전이면 None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def _clean(cls, field: str, value: str) -> str:
        """사용자 입력 한 조각을 다듬고 검사한다 — 생성·수정이 같은 규칙을 쓰게 하는 자리.

        공백을 먼저 다듬은 뒤 길이를 잰다. 앞뒤 공백 때문에 상한을 넘는 것은 사용자 잘못이
        아니기 때문이다.

        Args:
            field: 필드 이름. 길이 범위를 고르는 데 쓴다.
            value: 사용자가 준 값.
        Returns:
            앞뒤 공백을 다듬은 값.
        Raises:
            AppException: 공백뿐이면 StoreErrorCode.STORE_PROFILE_FIELD_EMPTY,
                범위를 벗어나면 STORE_PROFILE_FIELD_TOO_SHORT / …_TOO_LONG.
                빈 값과 짧은 값을 가르는 이유는 사용자에게 다른 말을 해줘야 하기 때문이다
                ("입력하세요" ↔ "너무 짧습니다").
        """
        cleaned = (value or "").strip()
        if not cleaned:
            raise AppException(StoreErrorCode.STORE_PROFILE_FIELD_EMPTY)
        minimum, maximum = cls.LENGTH_LIMITS[field]
        if len(cleaned) < minimum:
            raise AppException(StoreErrorCode.STORE_PROFILE_FIELD_TOO_SHORT)
        if len(cleaned) > maximum:
            raise AppException(StoreErrorCode.STORE_PROFILE_FIELD_TOO_LONG)
        return cleaned

    @classmethod
    def register(
        cls,
        *,
        name: str,
        address: str,
        store_type: str,
        now: datetime,
        region: str | None = None,
        floor_area_m2: Optional[Decimal] = None,
    ) -> Store:
        """매장을 등록한다. **준비 중 상태로 태어난다.**

        운영 중이 아니라 준비 중으로 시작하는 이유는 제어 대상이 아직 아니기 때문이다
        (`is_controllable()` 이 거짓). 다만 연결 키는 받을 수 있어야 첫 점주가 합류하므로
        `is_connectable()` 은 참이다.

        값 규칙은 `change_profile` 과 같다 — 공백을 다듬고, 빈 값을 거부한다. 생성 경로만
        느슨하면 규칙을 어긴 매장이 태어나고, 그 뒤 수정하려 할 때마다 걸린다.

        **지역만 예외로 생략할 수 있다.** 대시보드 생성 폼이 지역을 안 받아 실제로 빈 채로
        태어난다("아직 안 채움"). 다만 한 번 채우면 `change_profile` 이 비우기를 막으므로
        되돌릴 수 없는 방향이다.

        식별자는 여기서 만든다 — 내부 PK 라 밖에서 정해 줄 이유가 없다.

        Args:
            name: 상호.
            address: 주소.
            store_type: 업종.
            now: 등록 시각.
            region: 지역. 아직 모르면 생략한다.
            floor_area_m2: 영업 면적. 실측 전이면 생략한다.
        ⚠️ **`app/` 에서 이 팩토리를 부르는 곳은 지금 0이다. 그래도 지우지 마라.**
        죽은 코드가 아니라 **아직 안 켠 엄격한 팩토리**다. 오늘의 생성 경로
        (`POST /dashboard/stores` → `CreateStoreUsecase`)는 옆의 `register_as_submitted`
        를 탄다 — 이유는 그 팩토리의 docstring 에 실측과 함께 적혀 있다(요지: 채널 DTO
        `CreateStoreRequest.address` 의 기본값이 `""` 라 주소 없는 생성이 오늘의 계약이고,
        여기를 태우면 그 요청이 201 에서 400 으로 좁아진다).
        켜는 방법은 `CreateStoreUsecase.execute` 가 `register_as_submitted` 대신 이것을
        타게 하는 것 하나다 — `Aircon.register` 와 같은 자리, 같은 판단(백로그 F-15).
        세는 법: `grep -rn "Store\\.register" app --include=*.py` — `Aircon.register` 와 같은
        이유로 부재를 직접 grep 하지 않는다(빈 출력은 "안 불린다"와 "명령이 썩었다"를
        구별해 주지 않는다). 출력에서 오늘의 생산 호출이 `register_as_submitted` 쪽뿐임을
        읽는다.

        Returns:
            준비 중 상태의 새 매장.
        Raises:
            AppException: 상호·주소·업종이 공백뿐이면
                StoreErrorCode.STORE_PROFILE_FIELD_EMPTY. 면적이 0 이하일 때도 같다.
        """
        required = {"name": name, "address": address, "store_type": store_type}
        trimmed = {field: cls._clean(field, value) for field, value in required.items()}

        if floor_area_m2 is not None and floor_area_m2 <= 0:
            raise AppException(StoreErrorCode.STORE_PROFILE_FIELD_EMPTY)

        # 아직 안 채운 지역은 빈 문자열로 둔다 — 저장 컬럼이 NOT NULL 이고 옛 행들도 그렇다.
        # 값을 주면 다른 필드와 같은 규칙을 건다.
        cleaned_region = cls._clean("region", region) if region and region.strip() else ""

        return cls(
            id=uuid7(),
            **trimmed,
            region=cleaned_region,
            status=StoreStatus.ONBOARDING,
            floor_area_m2=floor_area_m2,
            created_at=now,
            updated_at=now,
        )

    @classmethod
    def register_as_submitted(
        cls,
        *,
        name: str,
        address: str,
        store_type: str,
        now: datetime,
    ) -> Store:
        """매장을 **받은 값 그대로** 등록한다. 오늘의 생성 경로가 쓰는 팩토리다.

        `register` 와 같은 매장을 만들되 값 규칙을 하나도 걸지 않는다 — 빈 주소, 공백뿐인
        상호·업종, 앞뒤 공백이 손대지 않은 채로 저장된다. 식별자·초기 상태·시각·지역은
        `register` 와 같은 규칙으로 여기서 정한다.

        **왜 관대한가 (실측 근거).** 이 전환 전까지 매장 생성은 엔티티를 아예 안 거쳤고
        (`store_repository.create_store(name, store_type, address)` 가 row 를 바로 INSERT),
        채널 DTO `CreateStoreRequest.address` 의 기본값이 `""` 다
        (`adapters/inbound/dto/dashboard_request.py`). 즉 **주소 없는 생성이 오늘의 계약**
        이고 그 경로로 태어난 행이 프로덕션에 실재한다(위 `LENGTH_LIMITS` 주석의
        2026-07-30 실측: 매장 3개 중 주소가 빈 값인 것이 2개). `register` 를 태우면
        `_clean("address", "")` 가 `STORE_PROFILE_FIELD_EMPTY` 를 던져 그 요청이
        201 → 400 으로 좁아진다. **리팩터가 계약을 조용히 바꾸면 안 된다** — 파일럿의
        같은 사고(03 §파일럿 ⓐ, `Aircon.register_as_submitted`)와 같은 판단이다.
        조일 때는 `register` 를 다시 태우고 DTO·FE·기존 행을 함께 판단한다(백로그 F-15).

        엔티티를 건너뛰지 않는 이유: 관대한 것은 **값 규칙뿐**이고, 식별자·시각·초기
        상태·"신규 매장의 지역은 빈 문자열"의 정본은 엔티티여야 하기 때문이다. 그 넷은
        전까지 어댑터 SQL 안에 있었다(`id=str(uuid7())` 리터럴 발급 · `region=""` 리터럴 ·
        `status`/시각은 컬럼 `server_default`).

        ⚠️ **"유일한 생성 경로"가 아니다.** `stores` 행을 쓰는 자리가 이 팩토리 말고도
        있고, 둘 다 엔티티를 안 거쳐 지역을 직접 박는다 — `dev_seed.py` 의
        `pg_insert(StoreRow)`(`region="local"`)와 `scripts/seed-live.sh` 의 raw SQL
        (`'서울 강남구'`). 전자는 dev 전용이고 후자는 셸이라 파이썬 검사기 사정거리
        밖이다. 여기서 말하는 "정본" 은 **제품 생성 경로(`POST /dashboard/stores`)의
        정본**이라는 뜻이다. 세는 법(개수를 여기 적지 않는 이유가 이것이다):
            grep -rnE 'insert into stores|pg_insert\\(StoreRow\\)|insert\\(stores\\)' \\
                 app scripts migrations --include=*.py --include=*.sh

        Args:
            name: 상호. 공백뿐이어도 그대로 받는다.
            address: 주소. 빈 문자열이 정상 입력이다(위 참조).
            store_type: 업종. 공백뿐이어도 그대로 받는다.
            now: 등록 시각.
        Returns:
            준비 중(ONBOARDING) 상태로 태어난 매장. 아직 저장되지 않았다.
        Raises:
            없음. 값 때문에 여기서 실패하는 경우는 만들지 않는다.
        """
        return cls(
            id=uuid7(),
            name=name,
            address=address,
            store_type=store_type,
            # 신규 매장의 지역은 빈 문자열로 시작한다 — 대시보드 생성 폼이 지역을 안 받고
            # 저장 컬럼이 NOT NULL 이다. 전에는 이 업무 규칙이 어댑터의 `region=""`
            # SQL 리터럴에 있었다. `register` 의 "값을 안 주면 빈 문자열" 과 같은 규칙이다.
            region="",
            status=StoreStatus.ONBOARDING,
            created_at=now,
            updated_at=now,
        )

    # ── 기본정보 수정 — 무엇을 바꿀 수 있는지는 시그니처가 말한다 ──────────
    #
    # 전에는 `MUTABLE_FIELDS`·`NON_CLEARABLE_FIELDS` 라는 문자열 튜플이 그 목록을 들고 있었고,
    # 저장소가 그것을 읽어 밖에서 온 dict 를 걸렀다 — 엔티티를 세우지 않은 채로. 목록을 따로
    # 들면 그 목록만 읽고 이 타입을 우회할 수 있다. 파라미터로 두면 우회할 자리가 없다.
    # (`Member.change_profile` 이 같은 모양이다)

    def change_profile(
        self,
        *,
        name: str | None = None,
        address: str | None = None,
        region: str | None = None,
        store_type: str | None = None,
        now: datetime,
    ) -> None:
        """매장 기본정보를 바꾼다. **여기 없는 필드는 이 경로로 못 바꾼다.**

        상태(`status`)가 파라미터에 없는 것이 곧 규칙이다 — 생애주기 전이는 `activate` 등
        전용 메서드가 지고, 부분수정과 섞이지 않는다.

        네 필드 모두 비울 수 없다 — 매장을 식별하는 최소 정보이기 때문이다. `None` 은
        "비우기"가 아니라 "이번에 안 바꿈"을 뜻한다. 비울 수 있는 필드(면적)는
        `change_floor_area` 로 갈라 뒀다.

        Args:
            name: 새 상호. 생략하면 안 바꾼다.
            address: 새 주소. 생략하면 안 바꾼다.
            region: 새 지역. 생략하면 안 바꾼다.
            store_type: 새 업종. 생략하면 안 바꾼다.
            now: 수정 시각.
        Raises:
            AppException: 준 값이 공백뿐이면 StoreErrorCode.STORE_PROFILE_FIELD_EMPTY.
                바뀌는 것이 하나도 없으면(빈 요청이거나 전부 같은 값)
                STORE_PROFILE_NOT_CHANGED.
        """
        requested = {
            "name": name,
            "address": address,
            "region": region,
            "store_type": store_type,
        }
        changed: dict[str, str] = {}
        for field, value in requested.items():
            if value is None:
                continue
            # 다듬기·빈 값·길이 검사는 생성과 같은 자리를 쓴다 — 한쪽만 느슨하면 그 경로로
            # 규칙을 어긴 값이 들어온다.
            trimmed = self._clean(field, value)
            if trimmed != getattr(self, field):
                changed[field] = trimmed

        if not changed:
            raise AppException(StoreErrorCode.STORE_PROFILE_NOT_CHANGED)

        for field, value in changed.items():
            setattr(self, field, value)
        self.updated_at = now

    def change_floor_area(self, area: Decimal | None, *, now: datetime) -> None:
        """영업 면적을 바꾼다. **비울 수 있다.**

        `change_profile` 과 갈라 둔 이유는 `None` 의 뜻이 반대이기 때문이다 — 거기서는
        "안 바꿈"이지만 여기서는 "모름으로 되돌림"이다. 면적은 아직 실측 전일 수 있어
        비어 있는 것이 정상 상태다.

        Args:
            area: 새 면적. `None` 이면 "모름"으로 비운다.
            now: 수정 시각.
        Raises:
            AppException: 0 이하면 StoreErrorCode.STORE_PROFILE_FIELD_EMPTY(면적은 양수다).
                값이 지금과 같으면 STORE_PROFILE_NOT_CHANGED.
        """
        if area is not None and area <= 0:
            raise AppException(StoreErrorCode.STORE_PROFILE_FIELD_EMPTY)
        if area == self.floor_area_m2:
            raise AppException(StoreErrorCode.STORE_PROFILE_NOT_CHANGED)
        self.floor_area_m2 = area
        self.updated_at = now

    # ── 영업시간·스케줄 교체 — U 슬롯의 mutate 자리 ────────────────────────
    #
    # 둘 다 **전체 교체(PUT semantics)** 다. 부분 병합이 아니다 — 전에는 저장소가
    # `values(business_hours=…)` / `values(schedule=…)` 로 통째로 덮었고, 그 계약을
    # 그대로 옮긴다.
    #
    # ⚠️ 두 필드는 **같은 개념의 두 벌**이다(위 `business_hours` 필드 주석 참조).
    # 정본은 `schedule` 이고, 둘을 잇는 코드는 없다. 그래서 메서드도 둘로 갈라 둔다 —
    # 한쪽을 바꿔도 다른 쪽은 안 움직인다는 사실이 시그니처에 드러나야 한다.
    # 합치려면 그건 이 전환이 아니라 정본 통일 작업이다.

    def change_business_hours(self, business_hours: dict[str, Any], *, now: datetime) -> None:
        """모바일 설정의 영업시간(`business_hours` JSONB)을 통째로 교체한다.

        **`schedule` 은 건드리지 않는다.** 제어가 읽는 정본은 그쪽이고 둘을 잇는 코드가
        없다는 것이 오늘의 상태다(필드 주석의 FIXME).

        "아무것도 안 바뀜"을 거부하지 않는다 — 오늘 이 경로는 같은 값을 다시 저장해도
        200 이고, 리팩터가 그 계약을 조이면 안 된다(04 §F).

        Args:
            business_hours: 검증·정규화를 마친 영업시간 dict. 형식 검증은 호출자
                (`UpdateStoreBusinessHoursUsecase`)가 이미 했다 — 여기서 다시 안 판다.
            now: 수정 시각.
        """
        self.business_hours = business_hours
        self.updated_at = now

    def change_schedule(self, schedule: StoreSchedule, *, now: datetime) -> None:
        """영업·제어 일정(`schedule` JSONB)을 통째로 교체한다(PUT semantics).

        **`business_hours` 는 건드리지 않는다** — 위와 대칭이다.

        불변식은 `StoreSchedule` 자신이 진다(구간 겹침·날짜 중복·온도 범위). 여기 오는
        값은 이미 그 검증을 통과한 인스턴스다.

        Args:
            schedule: 새 스케줄. 부분 병합이 아니라 통째 교체다.
            now: 수정 시각.
        """
        self.schedule = schedule
        self.updated_at = now

    # ── 상태 판정 — "이 상태에서 무엇이 되나"는 엔티티가 진다 ──────────────

    def is_controllable(self) -> bool:
        """제어 대상인가. 운영 중인 매장만 제어한다."""
        return self.status is StoreStatus.ACTIVE

    def is_connectable(self) -> bool:
        """신규 소속·연결 키를 받아도 되는 상태인가.

        준비 중(ONBOARDING)까지 허용한다 — 연결 키는 그 상태에서 발급·소비되고, 그래야 첫
        점주가 합류할 수 있다. 중지·보관 종료된 매장에는 새 사람을 붙이지 않는다.

        Returns:
            운영 중이거나 준비 중이면 True.
        """
        return self.status in (StoreStatus.ACTIVE, StoreStatus.ONBOARDING)

    def can_activate(self) -> bool:
        """운영 시작으로 갈 수 있나. 보관 종료된 매장은 되살리지 않는다."""
        return self.status in (StoreStatus.ONBOARDING, StoreStatus.INACTIVE)

    def can_deactivate(self) -> bool:
        """일시 중지로 갈 수 있나. 운영 중인 매장만 중지한다 — 아직 열지 않았거나 이미
        종료된 매장을 "중지"하는 것은 뜻이 없다."""
        return self.status is StoreStatus.ACTIVE

    def can_archive(self) -> bool:
        """보관 종료로 갈 수 있나. 이미 종료된 것을 다시 종료하지 않는다."""
        return self.status is not StoreStatus.ARCHIVED

    # ── 상태 전이 실행 — 판정과 같은 자리에 둔다 ──────────────────────────
    #
    # 전에는 `can_*` 판정만 있고 실행이 없어서, 저장소가 `values(status="ACTIVE")` 로 직접
    # 상태를 바꿨다(work order 완료 시 ONBOARDING → ACTIVE 승격). 그러면 "갈 수 있나"를
    # 아무도 묻지 않은 채 전이가 일어난다.
    #
    # ⚠️ **그 문장은 2026-08-02 까지 과거형이 아니었다.** 여기에 `activate` 를 놓고도
    # `postgres_work_order_repository.close` 는 계속 `stores` 를 직접 UPDATE 했고, 이
    # 주석만 먼저 과거형이 됐다. 지금은 `CompleteWorkOrderUsecase` 가 `StoreRepository`
    # 의 U 슬롯으로 이 메서드를 태운다 — 그 경로를 재는 그물은
    # `tests/integration/test_work_order_repository_db.py` 의 W5·W6·W10 이다.
    #
    # ⚠️ **`activate` 가 허용하는 범위와 그 경로가 실제로 승격하는 범위는 다르다.**
    # `can_activate()` 는 INACTIVE 도 허용하지만, 설치 완료는 ONBOARDING 만 올린다
    # (스펙 결정 — 호출부가 좁힌다). 여기를 넓히거나 좁힐 때 그 자리를 함께 봐라.

    def activate(self, *, now: datetime) -> None:
        """운영을 시작한다(준비 중·중지 → 운영 중).

        Args:
            now: 전이 시각.
        Raises:
            AppException: 보관 종료됐거나 이미 운영 중이면
                StoreErrorCode.STORE_STATUS_TRANSITION_FORBIDDEN. 보관 종료는 종착역이고,
                같은 상태로 다시 가는 것은 전이가 아니다.
        """
        if not self.can_activate():
            raise AppException(StoreErrorCode.STORE_STATUS_TRANSITION_FORBIDDEN)
        self.status = StoreStatus.ACTIVE
        self.updated_at = now

    def deactivate(self, *, now: datetime) -> None:
        """운영을 일시 중지한다. 되돌릴 수 있다(`activate`).

        Args:
            now: 전이 시각.
        Raises:
            AppException: 운영 중이 아니면 StoreErrorCode.STORE_STATUS_TRANSITION_FORBIDDEN.
        """
        if not self.can_deactivate():
            raise AppException(StoreErrorCode.STORE_STATUS_TRANSITION_FORBIDDEN)
        self.status = StoreStatus.INACTIVE
        self.updated_at = now

    def archive(self, *, now: datetime) -> None:
        """보관 종료한다. **되돌릴 수 없다** — `activate` 가 이 상태를 거부한다.

        Args:
            now: 전이 시각.
        Raises:
            AppException: 이미 보관 종료됐으면 StoreErrorCode.STORE_STATUS_TRANSITION_FORBIDDEN.
        """
        if not self.can_archive():
            raise AppException(StoreErrorCode.STORE_STATUS_TRANSITION_FORBIDDEN)
        self.status = StoreStatus.ARCHIVED
        self.updated_at = now
