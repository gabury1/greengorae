"""adapters/outbound · PostgresRepository — `DeviceRepository` 포트의 Postgres 구현.

기기 대장(`devices`) 한 줄을 사람이 올린 그대로 넣고(`create`), 자연키·일련번호로 되찾고
(`find`·`find_by`·`find_all`), 잠가서 고치고(`update`), 잘못 올린 것을 지운다(`delete`).
돌려주는 것은 `Device` **엔티티**다 — 배치(매장·허브)까지 엮은 투영은 이 파일이 아니라
조회 구현이 질 자리다(포트 `find_all` docstring 의 NOTE).

- `DeviceRepository`(`ports/repositories/device_repository.py`)의 유일한 구현이다.
- **업무 판정을 하지 않는다.** 규칙은 위층이 이미 걸었고 여기는 Row ↔ 엔티티 변환과
  왕복만 한다. 표시 판정(허브·노드의 lazy 오프라인)은 이 타입에 아예 없다 —
  `devices` 에 런타임 상태 컬럼을 안 넣은 것이 설계다.
- 주요 협력자: container 소유의 단일 `sessionmaker`(주입) · `DeviceRow`(저장 매핑) ·
  `Device`/`MacAddress`/`DeviceType`(경계 타입).
- 오프라인 임계를 받지 않는다 — 세우는 엔티티에 `last_seen_at` 이 없어 쓸 자리가 없다.
  안 쓰는 인자를 계속 받으면 조립기가 그걸 넘기다 TypeError 로 터진다
  (`PostgresStoreRepository` 선례).

NOTE **R 슬롯이 `read_tx()` 로 주변 `UnitOfWork` 에 합류한다.** 허브·노드·에어컨 어댑터는
읽기에 `session_factory()` 를 직접 열어서, 그 세션이 닫히는 순간 락이 풀려
`for_update=True` 가 **오늘 아무것도 안 잠근다**(그 포트들의 NOTE). 이 파일은 반대쪽
선례(`postgres_store_repository`·`postgres_store_invitation_repository`)를 따른다 —
용도 전환이 `devices` 와 `nodes` 를 한 트랜잭션에서 바꿔야 하는 자리라, R 이 합류하지
않으면 그 판정이 남의 트랜잭션 밖에서 낡은 값을 읽는다. 읽기/쓰기 구분은 여전히 헬퍼
철자로 드러난다(`read_tx` 는 커밋하지 않는다).

NOTE **행 변환기를 `support/device_row_converters.py` 에 두지 않았다.** 그 모듈이 생긴
이유는 정본 저장소와 조회 구현이 파일 단위 독립성 계약 때문에 서로를 import 못 하는데
같은 행 모양을 같은 엔티티로 세우기 때문인데, `devices` 행을 세우는 자리는 오늘 이
파일 하나뿐이다. 공유가 없는 변환을 공유 모듈에 올리면 그 모듈이 "device 도메인 잡동사니"
가 된다 — 두 번째 소비자가 생기는 날 옮긴다.
"""

from __future__ import annotations

from typing import Callable, Optional

from sqlalchemy import delete, insert, select, update
from sqlalchemy.engine import RowMapping
from sqlalchemy.orm import Session, sessionmaker

from app.common.error import AppException, DeviceErrorCode
from app.core.adapters.outbound.persistence.orm.device import DeviceRow
from app.core.adapters.outbound.persistence.write_tx import read_tx, write_tx
from app.core.domain.models.device.device import Device
from app.core.domain.models.device.values.mac_address import MacAddress
from app.core.ports.repositories.device_repository import DeviceRepository


class PostgresDeviceRepository(DeviceRepository):
    """`DeviceRepository` 정본 6슬롯의 Postgres 구현 — 변환과 왕복만 한다.

    엔진 대신 container 소유의 단일 `sessionmaker` 를 주입받는다(다른 세션 저장소와 동형).
    메서드 하나 = `Session` 하나(open → commit/rollback → close). 쓰기 메서드는
    `write_tx()`(persistence/write_tx.py)로 열어 정상 종료 시 커밋하고, 읽기 메서드는
    `read_tx()` 로 연다 — 메서드가 어느 헬퍼를 쓰는지가 곧 그 메서드의 읽기/쓰기 구분이다.
    순수 CRUD·단건 SELECT 는 SQLAlchemy Core `select()`/`insert()`/`update()`/`delete()`
    표현식(ORM 엔티티 `__table__`)으로 수행한다 — raw SQL 은 없다. `pg_insert` 도 안 쓴다:
    이 테이블에는 upsert 경로가 없다(포트 docstring 의 "`announce` 슬롯이 없다").

    **공개 메서드는 포트 슬롯 여섯뿐이다.** 헬퍼는 전부 `_` 접두다 — 어댑터의 공개 메서드
    집합이 포트 슬롯 집합과 **등식**이라(`tests/unit/test_container_port_placement.py` 의
    `_assert_exactly`), 편의 메서드를 하나 공개하는 것만으로 그 등식이 깨진다.
    """

    def __init__(self, session_factory: sessionmaker[Session]):
        self.session_factory = session_factory

    # ------------------------------------------------------------------ #
    # Helpers                                                              #
    # ------------------------------------------------------------------ #

    @staticmethod
    def _device(row: RowMapping) -> Device:
        """행 → `Device` 정본 복원 — **저장값 그대로.**

        `mac_address`(text) 와 `device_type`(text) 은 값객체·어휘로 되접힌다. 그 접기가
        복원 경로에서 터지는 것은 **저장된 값이 계약을 벗어났다**는 뜻이라 막지 않는다 —
        관용으로 강하시키면 U 의 통짜 UPDATE 가 그 강하값을 되쓴다(`to_hub`/`to_node` 가
        표시 판정을 안 태우는 것과 같은 근거).
        """
        return Device(
            mac_address=row["mac_address"],
            device_type=row["device_type"],
            serial_no=row["serial_no"],
            model=row["model"],
            firmware_version=row["firmware_version"],
            note=row["note"],
            retired_at=row["retired_at"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    # ------------------------------------------------------------------ #
    # C                                                                    #
    # ------------------------------------------------------------------ #

    def create(self, device: Device) -> Device:
        devices = DeviceRow.__table__
        with write_tx(self.session_factory) as session:
            row = (
                session.execute(
                    insert(devices)
                    .values(
                        # PK 는 엔티티가 들고 온 자연키다 — `gen_random_uuid()` 로 만드는
                        # 자리가 아니라 하드웨어가 각인해 온 값이고, 표기는 `MacAddress`
                        # 가 canonical 로 접어 뒀다.
                        #
                        # 시각 둘은 **앱 시계**다(엔티티 값). clock 규약 §4 판정 셋이 전부
                        # 통과한다: (a) `devices` 의 어느 컬럼도 SQL 안에서 `func.now()` 와
                        # 직접 비교되지 않는다. (b) 이 컬럼을 정렬 키로 읽는 커서가 없다
                        # (아래 `find_all` 의 정렬은 단독 키다). (c) 다른 쓰기 경로가 같은
                        # 컬럼을 DB 시계로 찍지 않는다 — 이 파일의 C·U 가 `devices` 를 쓰는
                        # 운영 경로 전부다(백필 마이그레이션은 `hubs`/`nodes` 의 값을
                        # 그대로 옮겼고, 통합테스트 픽스처는 운영 경로가 아니다).
                        # `server_default now()` 는 그 픽스처처럼 시각을 안 주는 INSERT 를
                        # 위한 것이지 이 슬롯을 위한 것이 아니다.
                        mac_address=device.mac_address.value,
                        device_type=device.device_type.value,
                        serial_no=device.serial_no,
                        model=device.model,
                        firmware_version=device.firmware_version,
                        note=device.note,
                        retired_at=device.retired_at,
                        created_at=device.created_at,
                        updated_at=device.updated_at,
                    )
                    .returning(*devices.c)
                )
                .mappings()
                .first()
            )
        # 입력 엔티티가 아니라 RETURNING 행으로 재구성해 돌려준다(포트 docstring).
        return self._device(row)

    # ------------------------------------------------------------------ #
    # R                                                                    #
    # ------------------------------------------------------------------ #

    def find(self, *, mac_address: MacAddress, for_update: bool = False) -> Optional[Device]:
        devices = DeviceRow.__table__
        # 값객체를 저장 표기(text)로 푼다 — 바인딩되는 것은 언제나 canonical 문자열이다.
        statement = select(devices).where(devices.c.mac_address == mac_address.value)
        if for_update:
            # 고칠 셈으로 읽는 자리 — 커밋까지 이 행을 쥔다는 것이 포트 계약이다.
            # 아래가 `read_tx` 라 주변 `UnitOfWork` 안에서는 그 락이 실제로 유지된다
            # (모듈 docstring 의 NOTE). 매치하는 행이 없으면 잠기는 것도 없다.
            statement = statement.with_for_update()
        with read_tx(self.session_factory) as session:
            # `.first()` 가 아니라 `.one_or_none()` — 이 슬롯은 "단건"을 반환형(`| None`)
            # 으로 주장하고, 그 주장을 지지하는 것은 PK 유일성뿐이다. `.first()` 는 2행이
            # 나와도 첫 번째를 조용히 돌려주므로 주장이 깨져도 아무도 모른다.
            row = session.execute(statement).mappings().one_or_none()
        if row is None:
            return None
        return self._device(row)

    def find_by(self, *, serial_no: str, for_update: bool = False) -> Optional[Device]:
        devices = DeviceRow.__table__
        statement = select(devices).where(devices.c.serial_no == serial_no)
        if for_update:
            statement = statement.with_for_update()
        with read_tx(self.session_factory) as session:
            # `.one_or_none()` — `uq_devices_serial_no`(조건 없는 전면 유니크)가 단건을
            # 보장한다. 그 보장이 무너지는 날 `.first()` 는 두 행 중 아무거나 조용히
            # 돌려주고, 반환형의 `| None` 이 거짓말이 된다.
            row = session.execute(statement).mappings().one_or_none()
        if row is None:
            return None
        return self._device(row)

    def find_all(self) -> list[Device]:
        # 술어가 없다 — 대장 전체다. 경계도 선택 필터도 안 여는 근거는 포트 docstring.
        devices = DeviceRow.__table__
        with read_tx(self.session_factory) as session:
            # 정렬은 `created_at` 단독이다. 화면 순서는 목록 유즈케이스·조회 쪽이 정하고,
            # 이 슬롯은 "먼저 등록한 것이 먼저"라는 안정된 순서만 준다.
            rows = session.execute(select(devices).order_by(devices.c.created_at)).mappings().all()
        return [self._device(row) for row in rows]

    # ------------------------------------------------------------------ #
    # U                                                                    #
    # ------------------------------------------------------------------ #

    def update(self, *, mac_address: MacAddress, mutate: Callable[[Device], None]) -> Device:
        devices = DeviceRow.__table__
        with write_tx(self.session_factory) as session:
            # (1) 대상 행을 잠근다. **경계 술어가 없다** — 물건은 매장에 안 매달린다.
            #     락 술어는 PK 하나이고, 그것이 곧 아래 (4)의 UPDATE 술어다.
            locked = (
                session.execute(
                    select(devices).where(devices.c.mac_address == mac_address.value).with_for_update()
                )
                .mappings()
                .one_or_none()
            )
            if locked is None:
                raise AppException(DeviceErrorCode.DEVICE_NOT_FOUND)

            # (2) 잠근 행 → 엔티티 복원. 저장값 그대로.
            entity = self._device(locked)
            # (3) 호출자가 준 콜백(= 엔티티 메서드). 예외를 내면 아래 UPDATE 는
            #     발행되지 않고 write_tx 가 커밋 없이 끝나 롤백된다.
            mutate(entity)

            # (4) 통짜 UPDATE. `devices` 컬럼 9개 중 식별자(PK)를 뺀 8개를 전부 적는다.
            #     여기서 빠진 컬럼은 지워지는 게 아니라 **갱신이 조용히 유실**된다
            #     (복원은 하고 mutate 도 먹었는데 되쓰지 않으므로). 세 집합(테이블 컬럼 ·
            #     엔티티 필드 · 아래 `.values()` 키)이 어긋나는 순간은
            #     tests/unit/test_orm_conventions.py 의 드리프트 래칫이 잡는다.
            #
            #     NOTE **`mac_address` 는 여기 없다.** PK 라 SET 대상이 아니고(적는 순간
            #     갱신이 아니라 재식별이다), 도메인에도 그 전이가 없다(포트 docstring).
            #     `updated_at` 도 `func.now()` 가 아니라 엔티티 값이다 — 근거는 위 C 슬롯의
            #     clock 규약 문단이고, 그래서 `Device.retire(now=…)` 가 준 시각이 실제로
            #     저장에 도달한다.
            row = (
                session.execute(
                    update(devices)
                    .where(devices.c.mac_address == mac_address.value)
                    .values(
                        device_type=entity.device_type.value,
                        serial_no=entity.serial_no,
                        model=entity.model,
                        firmware_version=entity.firmware_version,
                        note=entity.note,
                        retired_at=entity.retired_at,
                        created_at=entity.created_at,
                        updated_at=entity.updated_at,
                    )
                    .returning(*devices.c)
                )
                .mappings()
                .first()
            )
            # (4-1) 오늘은 도달 불가다 — (1)의 락 술어와 (4)의 UPDATE 술어가 같은 PK 라
            #     락이 잡힌 행은 반드시 갱신된다. 그래도 막는 이유는 두 술어 중 한쪽만
            #     손대는 것이 실제로 일어나는 변경이기 때문이다. 그 순간 여기가 0행이 되고,
            #     방어가 없으면 (5)의 `_device(None)` 이 TypeError 로 터져 타입 있는 404 가
            #     무번역 500 으로 열화한다. 실패 모드를 열화시키지 않는 한 줄이다.
            if row is None:
                raise AppException(DeviceErrorCode.DEVICE_NOT_FOUND)
        # (5) 갱신된 행으로 재구성해 반환.
        return self._device(row)

    # ------------------------------------------------------------------ #
    # D                                                                    #
    # ------------------------------------------------------------------ #

    def delete(self, *, mac_address: MacAddress) -> None:
        devices = DeviceRow.__table__
        with write_tx(self.session_factory) as session:
            # 자식(배치 줄)을 안 치운다 — 배치가 있는 물건을 지우는 것 자체가 업무상
            # 금지라, 저장소가 치우면 그 금지를 조용히 뚫는다(포트 docstring).
            # 배치 줄이 남아 있으면 FK 가 막아 IntegrityError 로 시끄럽게 터진다.
            # 모듈 최상위 `delete`(SQLAlchemy Core)다 — 클래스 속성은 메서드 스코프에
            # 안 들어오므로 같은 이름의 이 슬롯과 섞이지 않는다(`AirconRepository.delete`
            # 가 같은 철자를 쓰는 선례).
            deleted = session.execute(
                delete(devices).where(devices.c.mac_address == mac_address.value)
            ).rowcount
            # 0행 삭제를 성공으로 접지 않는다 — 오타 MAC 을 지운 사람이 지운 줄 안다.
            if deleted == 0:
                raise AppException(DeviceErrorCode.DEVICE_NOT_FOUND)
