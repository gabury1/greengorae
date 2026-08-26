"""domain · Entity — 존(매장 안의 한 공간).

에어컨 여러 대가 같은 공기를 다루는 한 덩어리다. 이름이 바뀌어도 같은 공간으로 남으므로
엔티티다. 제어 단위를 에어컨 1대에서 공간으로 옮기는 자리이고, 소속 에어컨을 이쪽이 품지
않는다 — 방향이 반대라 `aircons.zone_id` 가 존을 가리킨다(1:N. 한 에어컨은 두 존에 안
걸친다. 걸치면 같은 에어컨에 상충 명령이 두 번 나가고 아무도 못 잡는다).

**격리 가정** — 존끼리 열이 안 섞인다고 본다. 이 가정이 성립하면 존별 독립 제어가 되고
존↔에어컨 영향 계수 행렬이 필요 없다. 그 행렬(`aircon_zone_influence`)은 실제로 만들어졌다가
한 번도 안 쓰이고 `20260714_0001` 로 드롭됐다. 뒤집으려면 그 행렬을 되살려야 한다.
**이건 사실이 아니라 가정이다** — 벽 없는 공간을 존으로 가르면 한쪽 냉방이 옆 존 센서에
잡히고, 그때 존별 독립 제어는 서로를 밀어내는 두 루프가 된다.

**이 타입은 `AppException` 을 던지지 않는다.** 존 전용 에러코드(`ZoneErrorCode`)는 창구
슬라이스에서 섰지만, 그것을 드는 자리는 여기가 아니라 유즈케이스다 — 존의 실패는 대부분
다른 행(같은 매장의 다른 존, 남의 매장 에어컨)을 봐야 판정이 서서 한 인스턴스로 못 짓는다.
그래서 값 규칙은 채널 DTO·도메인 서비스가 지고, 전이는 멱등이다(근거는 `deactivate`
docstring).
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from uuid6 import uuid7

from app.core.domain.models.zone.enums.zone_status import ZoneStatus


class Zone(BaseModel):
    # 둘 다 pydantic 기본이 off다. 끄면 기본값과 대입이 검증을 건너뛴다.
    # 이 타입은 상태와 이름을 대입으로 바꾼다(`rename` · `deactivate`) — 끄면 그 대입이
    # 검증을 건너뛰어, 타입이 어긋난 값이 그대로 저장된다.
    model_config = ConfigDict(validate_default=True, validate_assignment=True)

    id: UUID
    store_id: UUID  # 매장 소속. 존은 매장을 넘지 않는다 — 옮기는 전이는 없다
    name: str  # 매장이 부르는 말 — "라운지" · "컴퓨터존"

    # 신규 존 초기 상태의 단일 진실원 — 팩토리가 이 값으로 태어나게 하고, 저장소는 엔티티가
    # 든 status 를 그대로 저장한다(`Aircon.status` 와 같은 계약).
    status: ZoneStatus = ZoneStatus.ACTIVE

    created_at: datetime
    updated_at: datetime

    # ── 생성 ────────────────────────────────────────────────────────────────

    @classmethod
    def provision(cls, *, store_id: UUID, name: str, now: datetime) -> Zone:
        """존을 연다. 바로 제어 대상으로 태어난다.

        식별자는 여기서 만든다 — uuid7 이라 시간순으로 정렬된다(레포 전 테이블 공통).
        앞뒤 공백은 `rename` 과 같은 자리에서 턴다: 생성만 다르게 다듬으면 같은 이름이
        만드는 경로에 따라 다른 글자로 저장돼 중복 판정이 갈린다.

        매장 실재·이름 충돌은 묻지 않는다 — 조회가 필요하거나 여러 행에 걸친다
        (`Aircon.register` 와 같은 경계). 이름 충돌은 저장 제약 `uq_zones_store_id_name`
        (`lower(name)` · `ACTIVE` 만)과 도메인 서비스가 함께 진다.

        Args:
            store_id: 소속 매장.
            name: 매장이 부르는 이름. 앞뒤 공백만 털고 길이·빈 값은 여기서 묻지 않는다.
            now: 생성 시각. `created_at`·`updated_at` 둘 다에 담긴다.
        Returns:
            ACTIVE 상태로 태어난 존. 아직 저장되지 않았다.
        Raises:
            없음. 값 때문에 여기서 실패하는 경우는 만들지 않는다 — 이 타입은 `AppException`
            을 던지지 않고(모듈 docstring), `ZoneErrorCode` 다섯 멤버에도 값 규칙 위반을
            말할 어휘가 없다(부재·이름 충돌·배정뿐이다). 그 상한을 지는 자리는 채널 DTO 다
            (`dashboard_request._clean_zone_name` · `_ZONE_NAME_MAX_LENGTH`).
        """
        return cls(
            id=uuid7(),
            store_id=store_id,
            name=name.strip(),
            status=ZoneStatus.ACTIVE,
            created_at=now,
            updated_at=now,
        )

    # ── 상태 판정 ─────────────────────────────────────────────────────────

    def is_controllable(self) -> bool:
        """자동제어가 이 존에 명령을 내려도 되는가 — 운영 중인 존만이다.

        `can_deactivate` 와 술어가 같지만 묻는 것이 다르다. 저쪽은 *"접는 전이가 서나"* 이고
        여기는 *"지금 제어 대상인가"* 다 — 접힘 어휘가 늘거나 제어에서만 빼야 하는 상태가
        생기는 날 둘은 갈라진다. 하나로 합쳐 두면 그날 어느 호출자가 어느 뜻으로 불렀는지
        코드에 안 남는다.

        판정이 어휘(`ZoneStatus`)가 아니라 엔티티에 있는 이유는 그 어휘 모듈 docstring 이
        적어 뒀다 — 존 갈래의 조회 투영은 `Zone` 을 통째로 실어 오므로 어디서든 이 메서드를
        부를 수 있고, 술어를 어휘에도 두면 같은 판정이 두 자리에 갈린다.
        `Store.is_controllable` 이 매장 축에서 같은 물음을 진다.
        """
        return self.status is ZoneStatus.ACTIVE

    def can_deactivate(self) -> bool:
        """접을 수 있나 — 운영 중인 존만이다. 이미 접힌 존을 또 접는 것은 전이가 아니다.

        판정만 하고 전이는 하지 않는다. `deactivate()` 가 이것을 물어 무동작을 가른다
        (`Store.can_deactivate` 와 같은 자리·같은 판정).

        여기서 지지 않는 것: **배정된 에어컨이 남아 있는가**. 그건 다른 테이블을 읽어야 답이
        나와서 한 인스턴스로 못 판정한다 — 필요해지면 응용층이 저장소에 묻는다.
        """
        return self.status is ZoneStatus.ACTIVE

    def can_activate(self) -> bool:
        """되살릴 수 있나 — 접힌 존만이다. 이미 운영 중인 존을 또 켜는 것은 전이가 아니다.

        `can_deactivate` 와 대칭이고 같은 이유로 판정만 진다. 접기와 달리 "정말 되살려도
        되나" 를 묻는 상위 조건은 없다 — 접힘은 매장이 그 공간을 단위로 안 쓰겠다고 말한
        것일 뿐이라, 되돌리는 데 다른 테이블을 읽을 일이 없다.
        """
        return self.status is ZoneStatus.INACTIVE

    # ── 상태 전이 — 판정과 같은 자리에 둔다 ────────────────────────────────
    #
    # **상태를 바꾸는 자리는 이 메서드들뿐이다.** 저장소가 `values(status="INACTIVE")` 로
    # 직접 UPDATE 하면 "갈 수 있나"를 아무도 묻지 않은 채 전이가 일어난다.

    def rename(self, name: str, *, now: datetime) -> None:
        """존 이름을 바꾼다. 앞뒤 공백을 털고, 값이 지금과 같으면 조용한 no-op 이다.

        `updated_at` 은 실제로 바뀔 때만 움직인다 — 안 바뀐 행의 수정 시각이 흐려지면
        "언제 바뀐 존인가"를 못 읽는다(`Aircon.change_profile` 과 같은 계약). "보냈는데 값이
        같다"는 오류가 아니라 정상 사용이다: 부분 PATCH 가 안 바뀐 이름을 함께 싣는다.

        **빈 이름·길이 상한을 여기서 묻지 않는다.** 이 타입은 `AppException` 을 던지지 않고
        (모듈 docstring), `ZoneErrorCode` 에도 그 거절을 말할 어휘가 없다 — 그래서 오늘 그
        상한을 지는 것은 채널 DTO 뿐이다(`dashboard_request._clean_zone_name` 이 빈 값·제어
        문자를, `_ZONE_NAME_MAX_LENGTH` 가 100 자를 422 로 막는다. 저장 컬럼이 `text` 라 DB
        도 안 막는다). 엔티티가 그 규칙을 가져오는 날 `Aircon._clean` 이 양식이고,
        **생성(`provision`)과 같은 자리를 쓴다** — 생성만 느슨하면 규칙을 어긴 존이
        태어나고 그 뒤 수정할 때마다 걸린다.

        Args:
            name: 새 이름.
            now: 전이 시각. 실제로 바뀔 때만 `updated_at` 에 담긴다.
        """
        cleaned = name.strip()
        if cleaned == self.name:
            return
        self.name = cleaned
        self.updated_at = now

    def deactivate(self, *, now: datetime) -> None:
        """존을 접는다. 되돌릴 수 있다 — 되살리는 전이는 바로 아래 `activate` 다.

        **멱등이다** — 이미 접힌 존을 또 접어도 조용히 지나간다. `Store.deactivate` 는 같은
        자리에서 409 를 내지만 여기서는 그러지 않는다: 이 타입은 `AppException` 을 던지지
        않고(모듈 docstring), `ZoneErrorCode` 다섯 멤버에도 "이미 접힌 존" 을 말할 어휘가
        없다. 남의 도메인 코드를 빌리면 응답 `code` 에 매장 어휘가 실린다.

        멱등이 임시방편만은 아니다 — `Device.retire`·`Hub.release_from_store` 가 같은 근거로
        멱등이다. 사람이 화면에서 누르는 동작이라 더블클릭·새로고침으로 같은 요청이 두 번
        오고, 그때 두 번째가 실패로 보이면 첫 번째가 안 먹은 줄 알고 또 누른다. 이 자리를
        거절로 바꾸려면 어휘를 하나 더하는 것만으로는 안 되고 그 재시도 경로를 함께 봐야 한다.

        **접힌 존을 제어에서 빼는 자리는 오늘 없다.** 이 메서드는 상태만 옮기고, 그 상태를
        읽어 제어 대상에서 빼는 경로는 아직 서지 않았다 — 자동제어가 여전히 에어컨 단위라
        존을 안 본다(`GetControlStatusUsecase` 모듈 docstring 의 어휘 정리 NOTE). 그 경로가
        서는 날 판정을 지는 것은 어휘가 아니라 엔티티나 그 경로다 — 어휘에 술어를 안 얹는
        근거는 `ZoneStatus` 모듈 docstring.

        Args:
            now: 전이 시각. 실제로 접힐 때만 `updated_at` 에 담긴다.
        """
        if not self.can_deactivate():
            return
        self.status = ZoneStatus.INACTIVE
        self.updated_at = now

    def activate(self, *, now: datetime) -> None:
        """접은 존을 되살린다. `deactivate` 의 짝이고 **같은 이유로 멱등**이다.

        이 전이가 `deactivate` 와 같은 판에 안 서고 창구 슬라이스에서 선 것은, 되살릴
        경로(PATCH `status`)가 그때 함께 열렸기 때문이다 — 점유자 없는 전이를 먼저 두면
        다음 사람이 그것을 집어들어 "언제 되살리나" 를 아무도 안 물은 채 쓴다.

        **되살리면 이름 충돌이 되살아난다.** 부분 UNIQUE `uq_zones_store_id_name` 이
        `ACTIVE` 만 검사하므로, 접힌 동안 같은 이름의 존이 새로 생겼으면 이 전이가 저장에서
        거부된다. 그 선판정은 창구가 진다(`UpdateZoneUsecase`) — 엔티티 한 인스턴스로는
        같은 매장의 다른 행을 못 본다.

        Args:
            now: 전이 시각. 실제로 되살아날 때만 `updated_at` 에 담긴다.
        """
        if not self.can_activate():
            return
        self.status = ZoneStatus.ACTIVE
        self.updated_at = now
