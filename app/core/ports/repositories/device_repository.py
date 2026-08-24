"""ports · Repository — 기기 대장(`devices`) 한 줄의 등록·되찾기·수정·삭제 계약.

몸통은 비어 있다. 이 파일이 지는 것은 슬롯 여섯의 계약뿐이고, SQL 은 구현 어댑터
(`adapters/outbound/persistence/repositories/postgres_device_repository.py`)가 진다.

    C     create(device) -> Device
    R     find(*, mac_address, for_update=False) -> Device | None
    R     find_by(*, serial_no, for_update=False) -> Device | None
    R     find_all() -> list[Device]
    U     update(*, mac_address, mutate) -> Device
    D     delete(*, mac_address) -> None

- 향하는 상대는 우리 저장소다. **한 포트가 지는 엔티티는 물건(`Device`) 하나다** —
  배치(`hubs`/`nodes`)는 각자 포트를 이미 갖고 있고, 한 클래스에 담으면 표준 CRUD
  슬롯 이름이 부딪혀 슬롯화 자체가 성립하지 않는다.
- 트랜잭션 경계는 위층(`ports/unit_of_work.py` 의 `UnitOfWork`)이 열고, 락은 이 계약과
  그 구현이 진다.

## 정본 6슬롯을 전부 연다 — 이 레포에서 처음이다

허브는 C·D 를 비우고(생성 경로가 `announce` 뿐, 삭제 코드가 0건) 에어컨은 `find_by`·
`find_all` 을 비웠다. 대장은 반대다 — **물건은 사람이 손으로 올리고 고치고 지운다.**
등록(C)·재고 목록(R)·메모 수정(U)·오등록 회수(D)가 전부 사람의 창구라 빈 슬롯이 없다.

NOTE **오늘 `app/` 안의 호출자는 아직 0이다.** 창구(유즈케이스·라우터)는 다음 슬라이스가
들여온다 — 이 판은 계약과 구현을 먼저 세워 그 위에 창구를 얹게 한다. 그래서 여기서
"점유자 0인 슬롯을 선언하지 않는다"(허브 포트 docstring)와 부딪히는 것처럼 보이는데,
그 규율이 막는 것은 **아무도 안 쓸 슬롯**이지 아직 안 붙은 창구가 아니다. 여섯이 전부
설계문서의 API 표(등록·목록·수정·삭제·폐기)에 이름으로 대응한다.

## 매장 경계 인자가 없다

`devices` 에 `store_id` 컬럼이 **없다.** 물건은 배치보다 오래 살고, 창고에 있는 동안은
어느 매장에도 안 매달린다 — 매장은 배치 줄(`hubs.store_id`)이 지는 사실이다.
그래서 이 포트의 슬롯은 03 설계문서 규칙 4 의 부류(Store·Member·Membership·
RefreshToken·WorkOrder)에 하나 더 얹힌다: 죽은 `store_id` 를 "계약 통일"로 두면
*이 엔티티에 매장 경계가 있다* 는 거짓 신호가 된다.
그 부재를 재는 것은 산문이 아니라 래칫이다 —
`tests/unit/test_orm_conventions.py` 의 `_STORE_UNBOUND_FIND_ALL` 에 **이 파일과 구현
어댑터 둘 다** 등록돼 있고, 그 등록값이 `None`(경계 인자 자체가 없는 전역 목록)이다.

## 키가 자연키다 — `find`/`update`/`delete` 가 `MacAddress` 를 받는다

다른 포트의 R·U·D 는 서버가 채번한 `UUID` 를 받지만 이 테이블의 PK 는 하드웨어가 각인해
온 MAC 이다. 그래서 키 타입이 `str` 이 아니라 값객체(`MacAddress`)다 — 표기가 한 글자만
흔들려도(`aabbccddee01` / `AA:BB:CC:DD:EE:01`) 같은 물건이 두 줄로 갈리거나 조회가 조용히
0행이 된다. 값객체를 지나면 canonical 표기가 **타입으로** 보장되고, 형식이 깨진 값은
저장소가 아니라 그 값객체가 거부한다(`domain/models/device/values/mac_address.py`).
`find_by` 만 `str` 을 받는다 — 그 키(`serial_no`)는 제조사가 찍은 임의 문자열이라
정규화 규칙이 없다.

## `find` 과 `find_by` 가 서로 다른 키를 진다

  · `find(mac_address=)`  — PK(`pk_devices`). 대장의 정본 식별자다.
  · `find_by(serial_no=)` — `uq_devices_serial_no`(조건 없는 전면 유니크).

허브·노드에서는 PK 가 uuid 라 MAC 이 `find_by` 자리에 저장되지만, 여기서는 MAC 이 곧 PK 라
그 자리가 `find` 다. 두 슬롯이 같은 키를 지면 한쪽은 이름만 다른 사본이 된다.
근거를 확인했다는 서명은 `tests/unit/test_orm_conventions.py` 의
`_EXPECTED_FIND_BY_DEFS/CALLS` 재고 수로 남는다.

NOTE **`serial_no` 는 nullable 이라 `find_by(serial_no=None)` 은 아무 행도 안 맞는다.**
Postgres 의 UNIQUE 는 NULL 을 서로 다르게 보므로 미기재 행이 여럿 공존하는데,
`= NULL` 은 그 여럿 중 아무것도 매치하지 않는다 — 즉 "여러 행 중 아무거나"가 아니라
"항상 0행"이라 `| None` 이 거짓말이 되지는 않는다. 그래도 부르는 쪽이 미기재를 키로
넘기면 언제나 `None` 을 받으므로, 값이 있는 것만 이 슬롯에 넘겨야 한다.

## `announce` 슬롯이 없다 — 대장은 기기가 만들지 않는다

허브·노드 포트의 원자 `announce`(MAC 자연키 get-or-create)가 여기 없는 것은 누락이
아니라 이 판의 요점이다. **물건은 사람이 등록하고, `announce` 는 그 등록을 확인만
한다**(설계 결정 3.1·3.2). 여기에 upsert 를 열면 등록 안 된 MAC 이 전원만 꽂으면
대장에 저장되게 되어 게이트가 무의미해진다.
"""

from typing import Callable, Optional, Protocol, runtime_checkable

from app.core.domain.models.device.device import Device
from app.core.domain.models.device.values.mac_address import MacAddress


# runtime_checkable: 구조적 타이핑(덕 타이핑)이라 어댑터가 명시적 상속 없이도
# 이 계약을 만족하는지 isinstance로 런타임 검증 가능 — DI 배선 시 계약 위반 조기 발견용.
@runtime_checkable
class DeviceRepository(Protocol):
    # ------------------------------------------------------------------ #
    # C                                                                    #
    # ------------------------------------------------------------------ #

    def create(self, device: Device) -> Device:
        """이미 만들어진 대장 한 줄을 저장한다. **정본 C 다.**

        **식별자를 채번하지 않는다.** 다른 C 슬롯은 엔티티가 들고 온 `uuid7()` 를 그대로
        넣지만 여기서는 애초에 만들 것이 없다 — PK 가 하드웨어의 MAC 이라 `Device` 에
        `provision()` 류 팩토리 자체가 없다(그 엔티티 docstring). 시각 둘은 엔티티가 들고
        온 값(앱 시계)을 그대로 옮긴다.

        **값 검사는 이 계약에 없다.** 어떤 값을 품은 엔티티가 오든 그대로 저장한다 —
        표기 정규화·형식 거부는 `MacAddress` 가, 어휘는 `DeviceType` 이 이미 졌다.

        **반환은 입력 엔티티가 아니라 `RETURNING` 행으로 재구성한 것이다.** 오늘 두 값이
        갈릴 자리는 없지만(컬럼 타입이 전부 `text`/`timestamptz`), 저장이 값을 손대는 날
        응답이 그 사실을 따라가야 한다 — `AirconRepository.create` 의 `rated_kw` 반올림이
        그 실물 선례다.

        Raises:
            sqlalchemy.exc.IntegrityError: 제약 위반이 **번역 없이 그대로 전파**된다.
                실물은 둘이다 — 같은 MAC 재등록(`pk_devices`)과 `serial_no` 중복
                (`uq_devices_serial_no`). 둘 다 409 로 내보내야 하지만 그 번역은 여기가
                아니라 등록 유즈케이스가 진다: 전용 에러코드(설계 결정 Q1)를 카탈로그에
                더하는 것이 그 슬라이스의 몫이라, 이 판에서 코드 없이 번역하면 기존
                코드를 재활용하게 되고 그것은 Q1 이 명시적으로 금지한 것이다.
        """
        ...

    # ------------------------------------------------------------------ #
    # R                                                                    #
    # ------------------------------------------------------------------ #

    def find(self, *, mac_address: MacAddress, for_update: bool = False) -> Optional[Device]:
        """물건 하나를 자연키(MAC)로 찾는다. 없으면 `None`.

        **매장 경계 인자가 없다** — 이 엔티티는 매장에 안 매달린다(모듈 docstring).
        경계가 없으므로 인자 순서 규약(경계 → 식별자)이 걸리는 자리도 없지만, 인자는
        전부 키워드 전용으로 둔다: 키가 하나뿐인 지금은 차이가 없어도, `for_update` 가
        위치로 넘어갈 수 있게 두면 키 자리와 섞인다.

        **부재를 `None` 으로 말한다**(설계 결정 D10). 이 레포에는 두 규약이 공존한다 —
        `get_*_detail` 은 `None` 을 주고 라우터가 404 로 번역하고, `list_memberships` 는
        예외를 던진다. 기기 조회는 앞쪽과 결이 같다: 부르는 쪽이 "있으면 쓰고 없으면
        다른 말을 한다"이지 "없으면 그 자체가 실패"가 아니다. 특히 `announce` 게이트는
        부재가 **정상 판정 결과**(등록 안 된 기기다)라 예외로 받으면 흐름이 뒤집힌다.

        복원은 **저장값 그대로**다. 이 타입에는 표시 판정(허브·노드의 lazy 오프라인)이
        아예 없다 — `devices` 에 런타임 상태 컬럼을 안 넣은 것이 설계다(`status` ·
        `last_seen_at` 은 배치 줄이 진다).

        `for_update` — 세 축은 `StoreRepository.find` 와 같다:
          · **`True` 는 "고칠 셈으로 읽는다"는 뜻이다.** 읽은 값으로 판정해 곧 그 행을
            고칠 자리라면 켠다. 끄고 읽으면 두 문장 사이에 남이 그 행을 바꿀 수 있다.
          · **`UnitOfWork` 안에서만 뜻이 있다.** 밖에서 켜면 읽기 세션이 그 자리에서
            끝나며 락이 풀려, 잠근 적 없는 것과 같아진다. 경계를 여는 것은 usecase 다.
          · **켜면 안 고칠 행도 커밋까지 잠근다.** 판정이 거짓으로 나 쓰기를 안 해도 락은
            남는다 — 읽고 끝낼 자리에는 켜지 마라.

        NOTE **여기서는 그 두 번째 축이 실제로 산다.** 이 포트의 구현은 R 슬롯을
        `read_tx()` 로 열어 주변 `UnitOfWork` 세션에 **합류한다** — 허브·노드·에어컨
        어댑터가 자기 읽기 세션을 열어 `for_update` 가 오늘 아무것도 안 잠그는 것과
        갈리는 자리다(그 포트들의 NOTE). 근거와 선례는 어댑터 docstring 에 있다.

        NOTE **행이 아직 없는 갈래는 이 락으로 안 닫힌다.** 0행을 매치한
        `SELECT … FOR UPDATE` 는 아무것도 잠그지 않는다 — 없는 키를 잠근 뒤 다른 세션이
        같은 키를 INSERT 하면 그대로 통과한다. 처음 보는 MAC 의 동시 등록을 막는 것은
        이 인자가 아니라 PK(`pk_devices`)다.
        """
        ...

    def find_by(self, *, serial_no: str, for_update: bool = False) -> Optional[Device]:
        """제조 일련번호로 찾는다 — 등록·수정 때 중복을 사람에게 알리기 위한 자리.

        **이 슬롯은 "이 키엔 UNIQUE 제약이 있다"는 주장이다.** 근거는
        `uq_devices_serial_no` — 조건(`postgresql_where`) 없는 전면 유니크라
        `= :serial_no` 가 최대 1행을 보장한다. 그래서 구현은 `.first()` 가 아니라
        `.one_or_none()` 을 쓴다: 두 행이 나오면 그 주장이 무너진 날이므로 조용히 첫 행을
        돌려주면 안 된다.

        NOTE **컬럼이 nullable 이라는 단서가 붙는다** — 모듈 docstring 의 그 문단이 정본이다.
        미기재(`NULL`)는 여러 행이 공존하지만 `= NULL` 이 아무것도 안 맞아 조용한 오답이
        되지는 않는다. 값이 있는 것만 넘겨라.

        `for_update` — 세 축과 그 실효는 `find` 와 같다(그 docstring).

        NOTE **오늘 `app/` 안에 호출자가 0이다.** 수정 슬라이스의 `serial_no` 충돌 검사가
        이 슬롯의 첫 소비자가 된다(설계문서 "없는 MAC 404 · `serial_no` 충돌 409").
        """
        ...

    def find_all(self) -> list[Device]:
        """재고 목록 — 대장에 있는 물건 전부를 엔티티로 준다.

        **경계 인자가 없다.** 다른 `find_all` 은 `store_id` 를 경계로 받지만 물건은 매장에
        안 매달린다(모듈 docstring). 이 슬롯은 03 규칙 4 의 부류처럼 **원래 전역**이고,
        그 사실이 `_STORE_UNBOUND_FIND_ALL` 의 `None` 등록으로 서명돼 있다 — 경계를
        빠뜨려 fail-open 이 된 것이 아니다.

        **선택 필터를 하나도 안 열었다.** 설계문서의 목록 API 는 `device_type`·`deployed`·
        `retired` 셋으로 거르지만, 그 축들을 지금 여는 것은 점유자 0인 슬롯을 미리 파는
        것과 같은 함정이다(허브 포트 `find_all` docstring 의 "재 보고 안 연다"). 목록
        유즈케이스가 들어오는 슬라이스가 **그때 실제로 거르는 축만** 연다. 그때 선택
        필터의 기본값은 `UNSET` 이다 — `None` 은 그 자리에서 SQL NULL(`IS NULL`)이라
        뜻이 다르고, 둘을 겸하면 조용히 틀린 결과가 나온다
        (`ports/repositories/store_scope.py`).

        NOTE **`for_update` 는 여기 없다.** 허브 쪽과 같은 근거다 — 잠글 대상이 한 행이
        아니라 술어에 걸리는 전부이고, 술어가 아예 없는 이 슬롯을 켜면 **대장 전체**를
        커밋까지 쥔다. "고칠 셈으로 읽는다"가 성립하는 자리는 단건 R 슬롯
        (`find`·`find_by`)이다.

        NOTE **배치 정보(어느 매장·어느 허브)는 여기 안 실린다.** 목록 응답이 요구하는
        `store_id`·`store_name`(설계 결정 D9·Q2)은 `hubs`/`nodes`/`stores` 조인이라 어느
        업무 개념과도 1:1 이 아니다 — 그 투영은 조회 포트가 질 자리이고, 이 슬롯이 주는
        것은 **저장값 그대로의 엔티티**뿐이다.
        """
        ...

    # ------------------------------------------------------------------ #
    # U                                                                    #
    # ------------------------------------------------------------------ #

    def update(self, *, mac_address: MacAddress, mutate: Callable[[Device], None]) -> Device:
        """대상을 잠그고 → 엔티티로 복원해 → `mutate` 를 먹이고 → 통짜로 되쓴다.

        5단계:
          1. `SELECT … WHERE mac_address = :mac FOR UPDATE` — 0행이면 즉시
             DEVICE_NOT_FOUND. **경계 술어가 없다** — 이 엔티티는 매장에 안 매달린다.
          2. 잠근 행 → 엔티티 복원. **저장값 그대로.**
          3. `mutate(entity)`.
          4. 통짜 UPDATE + `RETURNING *`.
          5. 그 행으로 엔티티를 재구성해 반환.

        **한 슬롯이 메모 수정과 폐기를 함께 받는다.** 콜백이 각각 필드 대입(다음
        슬라이스의 수정 유즈케이스)과 `Device.retire(now=…)` 다 — 폐기가 전용 슬롯이
        아닌 이유는 그것이 컬럼 하나(`retired_at`)의 갱신이고, 되돌림(되살림)까지 같은
        모양이기 때문이다. 전용 동사를 파면 같은 통짜 UPDATE 가 두 벌이 된다.

        NOTE **`mac_address` 는 `mutate` 로도 못 바꾼다.** 도메인에 그 전이가 없고
        (`Device` 에 개명 메서드가 없다), PK 이자 `hubs`/`nodes` 의 FK 대상이라 바꾸면
        배치 줄이 따라오지 않는다. 오타 등록의 회수 경로는 D(삭제 후 재등록)다 — 오타
        기기는 announce 가 실제 MAC 으로 오므로 **언제나 미배치**라 그 삭제가 막히지
        않는다(설계문서 "MAC 오타 처리").

        NOTE **`device_type` 전환은 이 슬롯 혼자 못 끝낸다.** `nodes.node_type` 이 복합 FK
        `(mac_address, node_type) → devices (mac_address, device_type)` 로 같은 값을
        들고 있어, 어느 쪽을 먼저 UPDATE 해도 그 순간 위반이다. 두 테이블을 한 트랜잭션에
        묶고 `SET CONSTRAINTS … DEFERRED` 로 검사를 커밋 시점까지 미루는 것은 위층
        (`UnitOfWork` 를 여는 유즈케이스)의 몫이고, 이 슬롯은 그 안에서 `devices` 쪽 한
        줄만 진다.

        **`mutate` 계약 — 엔티티 메서드만 부른다.** 콜백이 도는 동안 1단계의 행 락이
        유지된다. 콜백 안에서 저장소를 조회하거나 MQTT 를 발행하면 그 왕복·네트워크
        시간만큼 락이 잡히고, 콜백이 자기 락을 더 잡으면 호출자별로 락 순서가 갈려
        데드락이 난다.

        반환형은 `-> Device` 고정이다(`Optional` 금지) — 부재는 None 이 아니라 예외로
        말한다. 잠그는 U 라 대상이 없으면 1단계가 0행이고 거기서 끝난다.

        Args:
            mac_address: 대상 물건. canonical 표기가 값객체로 보장된다.
            mutate: 잠근 행에서 복원한 엔티티를 받아 제자리에서 바꾸는 콜백.
        Returns:
            갱신된 행으로 재구성한 물건.
        Raises:
            AppException(DeviceErrorCode.DEVICE_NOT_FOUND): 그 MAC 의 대장 줄이 없을 때.
            sqlalchemy.exc.IntegrityError: `serial_no` 를 이미 쓰는 값으로 바꾸면
                `uq_devices_serial_no` 위반이 번역 없이 전파된다(C 슬롯과 같은 이유 —
                전용 에러코드가 다음 슬라이스에서 선다).
            그 밖: `mutate` 가 던진 도메인 예외는 그대로 올라가고, UPDATE 는 발행되지 않는다.
        """
        ...

    # ------------------------------------------------------------------ #
    # D                                                                    #
    # ------------------------------------------------------------------ #

    def delete(self, *, mac_address: MacAddress) -> None:
        """대장 한 줄을 지운다 — **잘못 등록한 물건의 회수 경로다.**

        폐기(`retired_at`)와 다르다. 폐기는 "있었던 물건이 수명을 다했다"라 이력이 남아야
        하고 되돌릴 수 있어야 하지만, 삭제는 "애초에 잘못 적었다"라 남을 이력이 없다.
        그래서 D 와 U 가 둘 다 열려 있고 서로를 대신하지 않는다.

        **자식을 정리하지 않는다.** `AirconRepository.delete` 가 노드 해제·제어 흔적
        정리를 자기 트랜잭션 안에 두는 것과 갈리는 자리다 — 거기서는 자식을 안 치우면
        FK 위반이 **번역 없는 500** 이 되지만, 여기서는 배치 줄이 있는 물건을 지우는 것
        자체가 업무상 금지다(설계 결정 Q3: 배치 줄이 있으면 409). 저장소가 자식을
        치우면 그 금지를 저장소가 조용히 뚫는 셈이고, "폐기 대신 삭제를 눌러 배치가
        사라지는" 사고가 열린다.
        → 배치 유무 판정은 위층이 먼저 하고, 여기 도달하는 것은 미배치 물건뿐이다.

        NOTE **그 판정과 이 삭제 사이가 창이다.** 그 사이에 announce 가 배치 줄을 만들면
        아래 FK 가 막아 `IntegrityError` 가 된다 — 조용히 배치를 지우는 것보다는 시끄러운
        실패가 낫다는 판단이다. 창을 닫으려면 판정이 이 슬롯 안으로 들어와야 하고, 그때는
        `409` 판정 규칙이 저장소로 내려온다.

        반환형은 `-> None` 이다. 에어컨 D 가 `-> int` 인 것은 해제된 노드 수가 그대로
        응답 본문(`unpaired_nodes`)이 되는 wire 계약이라서인데, 여기서는 셀 자식이 없다.

        Raises:
            AppException(DeviceErrorCode.DEVICE_NOT_FOUND): 그 MAC 의 대장 줄이 없을 때.
                **조용한 성공을 만들지 않는다** — 0행 삭제를 성공으로 접으면 오타 MAC 을
                지운 사람이 지운 줄 안다.
            sqlalchemy.exc.IntegrityError: 배치 줄이 그 MAC 을 가리키고 있을 때
                (`fk_hubs_mac_address_devices` · `fk_nodes_mac_address_devices` 와 종류
                복합 FK 둘). 위 NOTE 의 창에서만 도달한다.
        """
        ...
