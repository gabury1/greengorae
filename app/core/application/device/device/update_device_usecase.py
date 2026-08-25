"""application · Usecase — 관리자가 대장 한 줄을 부분 수정하거나 용도를 전환한다.

메모 넷(`serial_no`·`model`·`firmware_version`·`note`)의 부분 수정과 용도 전환
(`device_type`)이 **같은 창구**를 쓴다. 전용 동사(`/convert`)를 만들지 않은 것이 설계
결정이고(제약 C6), 대신 전환을 조용하지 않게 만드는 장치 셋을 이 유즈케이스가 진다 —
단독 전송 강제 · 응답의 `unpaired_from` · 별도 감사 이벤트.

- 밟는 순서: 보낸 키를 추린다 → **대상을 잠그기 전에** 거절할 것을 거절한다 → 갈래를
  가른다(메모 수정 / 용도 전환) → 감사 → 화면 계약으로 조립.
- 규칙을 맡기는 협력자: `Device.change`(메모 넷) · `Device.change_type`(허브 전환 거부) ·
  `Node.change_type`(페어링 해제) · `DeviceRegistrationService`(`serial_no` 충돌 판정) ·
  `DeviceRepository`(정본 U) · `NodeRepository`(정본 U) · `UnitOfWork`(전환의 트랜잭션
  경계와 제약 미루기).
- **전환에서만 트랜잭션을 연다.** 메모 수정은 정본 U 호출 하나라 경계가 필요 없다.
"""

from datetime import datetime
from typing import Callable, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.common.clock import utc_now
from app.common.error import AppException, DeviceErrorCode
from app.common.partial_update import NOT_SENT
from app.core.application.device.device.placement_conflict import placement_detail
from app.core.application.device.device_audit import emit_device_audit
from app.core.application.device.result.device_result import DeviceResult
from app.core.domain.models.auth.values.session import DashboardSession
from app.core.domain.models.device.enums.device_type import DeviceType
from app.core.domain.models.device.enums.node_type import NodeType
from app.core.domain.models.device.values.mac_address import MacAddress
from app.core.domain.services.device.device_registration_service import (
    DeviceRegistrationService,
)
from app.core.ports.queries.device_queries import DeviceQueries
from app.core.ports.repositories.device_repository import DeviceRepository
from app.core.ports.repositories.node_repository import NodeRepository
from app.core.ports.unit_of_work import UnitOfWork


class DeviceUpdatedResult(BaseModel):
    """수정된 대장 한 줄 + **이번 수정이 끊은 페어링**.

    `DeviceResult` 를 그대로 안 쓰고 한 겹 씌운 이유는 `unpaired_from` 이 물건의 속성이
    아니라 **이번 요청이 일으킨 사건**이라서다. 물건 안에 넣으면 등록 응답·목록 항목에도
    그 칸이 생기고, 거기서 늘 `null` 인 값이 "페어링이 없다"인지 "그런 사건이 없었다"인지
    구별되지 않는다. `device` 칸의 모양은 다른 창구와 글자까지 같다.

    돌려주는 유즈케이스가 이 파일 하나뿐이라 여기 산다(Result 규율의 "자리").
    """

    # 응답 본문 그 자체다 — 라우터가 이 타입을 그대로 통과시킨다.
    model_config = ConfigDict(frozen=True)

    device: DeviceResult
    # 용도 전환이 끊어 낸 에어컨. **전환이 아니면 언제나 `null`** 이고, 전환이어도 그 물건이
    # 어느 에어컨에도 안 붙어 있었으면 `null` 이다. 조용히 끊고 200 만 주면 사람이 모른다는
    # 것이 이 칸의 존재 이유다(설계 제약 C6).
    unpaired_from: Optional[UUID] = None


class UpdateDeviceUsecase:
    """기기 대장 부분 수정 유즈케이스 — 메모 수정과 용도 전환 둘을 진다."""

    def __init__(
        self,
        device_repository: DeviceRepository,
        node_repository: NodeRepository,
        device_queries: DeviceQueries,
        unit_of_work: UnitOfWork,
        device_registration: DeviceRegistrationService,
        clock: Callable[[], datetime] = utc_now,
    ):
        self.device_repository = device_repository
        self.node_repository = node_repository
        self.device_queries = device_queries
        self.unit_of_work = unit_of_work
        # `serial_no` 충돌 판정만 빌린다 — 등록 창구와 같은 코드·같은 안내를 내기 위해서다.
        self.device_registration = device_registration
        self.clock = clock

    def execute(
        self,
        *,
        admin: DashboardSession,
        mac_address: str,
        device_type: DeviceType = NOT_SENT,
        serial_no: str | None = NOT_SENT,
        model: str | None = NOT_SENT,
        firmware_version: str | None = NOT_SENT,
        note: str | None = NOT_SENT,
    ) -> DeviceUpdatedResult:
        """대장 한 줄의 일부를 고친다. `device_type` 을 보냈으면 그것은 용도 전환이다.

        1. 표식(`NOT_SENT`)이 아닌 키만 추린다 — 그것이 "이번에 보낸 키" 다.
        2. **대상을 잠그기 전에** 거절할 둘을 거절한다(빈 본문 · 전환을 섞어 보냄).
        3. 갈래를 가른다 — 메모 수정이면 정본 U 한 번, 용도 전환이면 두 테이블 한 트랜잭션.
        4. 감사를 남긴다. 전환은 `device_converted` 로 따로 남긴다.
        5. 화면 계약으로 옮겨 낸다.

        Args:
            admin: 고치는 관리자. `member_id` 가 감사에 실린다.
            mac_address: 대상 물건. 채널이 canonical 로 접어 넘긴다.
            device_type: 보내면 용도 전환이다. **단독 전송만** 받는다.
            serial_no, model, firmware_version, note: 메모 넷. 안 보내면 표식이 남아
                건너뛰고, `None` 을 보내면 비운다.

        Returns:
            수정된 물건과, 전환이 끊은 에어컨(없으면 `None`).

        Raises:
            AppException: 본문이 비면 INVALID_DEVICE_PAYLOAD(400), 전환을 다른 필드와
                섞어 보내면 DEVICE_TYPE_CHANGE_NOT_ALONE(400), 허브가 얽힌 전환이면
                DEVICE_TYPE_CHANGE_FORBIDDEN(400), 그 MAC 의 대장 줄이 없으면
                DEVICE_NOT_FOUND(404), 다른 물건이 그 `serial_no` 를 쓰고 있으면
                DEVICE_SERIAL_NO_TAKEN(409).
        """
        # 1 `None` 도 유효값(비움 요청)이라 생략은 표식으로만 구별된다.
        sent = {
            field: value
            for field, value in (
                ("device_type", device_type),
                ("serial_no", serial_no),
                ("model", model),
                ("firmware_version", firmware_version),
                ("note", note),
            )
            if value is not NOT_SENT
        }

        # 2 빈 요청 거부 — 대상 행을 잠그기 **전에** 걸어야 한다(`update_membership` 과 같은
        #   근거). 순서를 옮기면 없는 MAC 에 빈 본문을 보낼 때 400 이 404 로 바뀐다.
        if not sent:
            raise AppException(DeviceErrorCode.INVALID_DEVICE_PAYLOAD)
        # 전환은 단독 전송만 — 같은 이유로 여기가 잠그기 전이다.
        if "device_type" in sent and len(sent) > 1:
            raise AppException(DeviceErrorCode.DEVICE_TYPE_CHANGE_NOT_ALONE)

        mac = MacAddress.model_validate(mac_address)
        now = self.clock()

        # 3 갈래. 전환은 배치 줄까지 움직이므로 아예 다른 절차다.
        if "device_type" in sent:
            return self._convert(admin=admin, mac=mac, device_type=device_type, now=now)

        # 3-a 메모 수정. `serial_no` 만 UNIQUE 라 그 충돌을 미리 사람 말로 바꾼다.
        if "serial_no" in sent:
            self._ensure_serial_no_free(mac=mac, serial_no=sent["serial_no"])

        # 잠그고 → 엔티티로 복원하고 → `change` 를 먹이고 → 통짜로 되쓴다(정본 U 슬롯).
        # 대상 부재는 U 가 DEVICE_NOT_FOUND 로 던진다 — 별도 None 가드를 두지 않는다.
        device = self.device_repository.update(
            mac_address=mac, mutate=lambda entity: entity.change(now=now, **sent)
        )

        # 4 감사. **무엇을 바꿨는지**까지 남긴다 — "수정됨" 만으로는 사후 추적이 안 된다.
        emit_device_audit(
            event="device_updated",
            message="기기 대장 수정",
            admin=admin,
            mac_address=device.mac_address.value,
            device_type=device.device_type.value,
            changed=sorted(sent),
        )

        # 5 화면 모양으로 옮긴다. 배치 자리 둘은 안 넘긴다 — 이 창구는 대장만 읽는다.
        return DeviceUpdatedResult(device=DeviceResult.of(device))

    # ------------------------------------------------------------------ #
    # 내부                                                                 #
    # ------------------------------------------------------------------ #

    def _ensure_serial_no_free(self, *, mac: MacAddress, serial_no: Optional[str]) -> None:
        """대상이 있는지 먼저 보고, 충돌 판정은 `DeviceRegistrationService` 에 넘긴다.

        **존재 확인이 여기 남는 이유.** 없는 MAC 에 이미 남이 쓰는 일련번호를 보내면 순서에
        따라 404 와 409 가 갈리는데, 없는 것을 고치려는 요청의 첫 사실은 "그런 물건이 없다"
        다. 그 순서는 채널 어휘를 아는 이 창구의 결정이지 제약 판정의 일부가 아니다 —
        서비스로 올리면 존재 확인이 없는 등록 경로와 계약이 어긋난다.

        그 한 번의 조회 값을 들고 다니지 않는 것은 아래 정본 U 가 어차피 다시 잠그고 읽기
        때문이다 — 여기서 읽은 것으로 되쓰면 잠금 밖 값으로 UPDATE 하게 된다.

        `exclude` 로 대상 자신을 넘긴다. 안 넘기면 오타 한 글자를 고칠 때마다 자기가 이미
        쓰던 번호와 부딪혀 409 가 난다.

        NOTE **판정과 UPDATE 사이가 창이다.** 그 사이에 남이 같은 일련번호를 차지하면
        `uq_devices_serial_no` 가 번역 없이 터진다(등록 경로의 MAC 선검증과 같은 성질) —
        사람이 손으로 한 줄씩 고치는 창구라 그 창에 두 요청이 겹칠 일이 실질적으로 없다.
        """
        if serial_no is None:
            return
        if self.device_repository.find(mac_address=mac) is None:
            raise AppException(DeviceErrorCode.DEVICE_NOT_FOUND)
        self.device_registration.ensure_serial_no_free(serial_no, exclude=mac)

    def _convert(
        self,
        *,
        admin: DashboardSession,
        mac: MacAddress,
        device_type: DeviceType,
        now: datetime,
    ) -> DeviceUpdatedResult:
        """용도 전환 — **창고에 있는 물건만이다.**

        NOTE **배치된 기기는 전환하지 않는다**(2026-08-13 정정). 초안은 배치돼 있어도 허용했는데,
        그러면 **그 기기의 리포트가 통째로 죽는다**:

        1. 대장·배치 줄을 IR 로 바꾼다
        2. 그런데 현장의 펌웨어는 아직 SENSOR 다 — 전환하려면 다시 구워야 하고,
           구우려면 떼어와야 한다(OTA 가 없다)
        3. 다음 `announce` 가 `node_type` 을 **펌웨어가 보낸 값으로 덮어쓴다**
           (`postgres_node_repository.announce` 의 `on_conflict_do_update` 에 그 컬럼이 있다)
        4. 복합 FK 위반 → announce 가 터진다

        **즉 배치된 채 전환하는 상황은 성립하지 않는다.** 물리적으로 떼어와야 구울 수 있으니
        전환 시점엔 이미 배치가 풀려 있다. 삭제·폐기와 같은 규칙으로 접는다.

        **배치 줄을 블록 밖에서 읽는다.** `NodeRepository` 의 R 슬롯은 자기 세션을 열어
        주변 트랜잭션에 합류하지 않으므로(그 어댑터 NOTE), 블록 안에서 읽어도 남의 세션
        밖이다 — `UnitOfWork` docstring 이 적은 대로 밖에서 읽고 **값만** 들고 들어간다.

        NOTE **아래 배치 갱신 갈래는 위 게이트 때문에 평소 안 탄다 — 그래도 남긴다.**
        게이트와 트랜잭션 사이가 창이라, 그 사이에 `announce` 가 노드를 만들면 배치 줄이
        생긴 채로 들어온다. 그때 사본을 안 따라가면 커밋 시점 복합 FK 가 막아 주긴 하지만,
        따라갈 수 있으면 따라가는 편이 조용한 실패보다 낫다.
        """
        # **거절 순서가 안내를 정한다.** 허브 전환 불가는 영구 사실이고 배치돼 있음은 해제
        # 바뀔 수 있는 조건이라, 배치된 허브에 배치 이야기를 먼저 꺼내면 그것을 푼 뒤에도
        # 막히는 거짓 안내가 된다. 영구 사실을 먼저 건다.
        current = self.device_repository.find(mac_address=mac)
        if current is None:
            raise AppException(DeviceErrorCode.DEVICE_NOT_FOUND)
        if not current.can_change_type(device_type):
            raise AppException(DeviceErrorCode.DEVICE_TYPE_CHANGE_FORBIDDEN)

        deployed = self.device_queries.find_device_placement(mac_address=mac)
        if deployed is not None:
            raise AppException(
                DeviceErrorCode.DEVICE_DEPLOYED,
                detail=placement_detail(deployed, action="용도 전환"),
            )

        node = self.node_repository.find_by(mac_address=mac.value)
        unpaired_from = (
            node.aircon_id if node is not None and node.node_type.value != device_type.value else None
        )

        with self.unit_of_work as transaction:
            # 복합 FK 가 양방향이라 어느 쪽을 먼저 UPDATE 해도 그 순간 위반이다(제약 C6).
            # 커밋 시점 검사로 미룬 뒤 둘을 함께 바꾼다.
            transaction.defer_constraints()

            # 대장이 정본이다 — 여기서 허브 전환 거부도 함께 걸린다(`Device.change_type`).
            device = self.device_repository.update(
                mac_address=mac, mutate=lambda entity: entity.change_type(device_type, now=now)
            )
            if node is not None:
                # 사본을 따라오게 한다. 페어링 해제는 `Node.change_type` 안에서 일어난다 —
                # 슬롯 UNIQUE(에어컨당 타입별 한 자리) 규칙이 응용층으로 새지 않게.
                #
                # NOTE `NodeType(...)` 은 `HUB` 를 받으면 `ValueError` 로 터진다(무번역 500).
                # 여기 닿기 전에 위 `can_change_type` 게이트가 허브를 걸러서 도달하지 않는데,
                # **그 보호가 이 줄이 아니라 이 함수 앞부분에 있다.** 게이트를 옮기거나 이
                # 블록을 다른 자리로 뜯어 가면 그 순간 500 이 열린다.
                self.node_repository.update(
                    node.id,
                    lambda entity: entity.change_type(NodeType(device_type.value), now=now),
                )

        # 감사는 `device_converted` 로 따로 남긴다 — `changed=["device_type"]` 으로
        # 뭉뚱그리면 배치 줄과 페어링까지 움직인 사건이 메모 수정과 같은 줄로 읽힌다.
        emit_device_audit(
            event="device_converted",
            message="기기 용도 전환",
            admin=admin,
            mac_address=device.mac_address.value,
            device_type=device.device_type.value,
            unpaired_from=str(unpaired_from) if unpaired_from is not None else None,
        )
        return DeviceUpdatedResult(device=DeviceResult.of(device), unpaired_from=unpaired_from)
