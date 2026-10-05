"""컨테이너 포트 배치(port placement) 계약 테스트.

WHY 이 파일이 있는가: `DeviceRepository` 를 `Aircon`/`Hub`/`Node` 셋으로 가르는 판(P0-1)의
    적대 검수가 **뮤테이션으로 실증한 사각지대**를 막는다. 두 뮤테이션 모두 전체 스위트가
    초록으로 통과했다:

      A. `container.py` 에서 세 저장소를 자리만 뒤섞음
         (`AirconService(hub_repo, …)` · `NodeService(aircon_repo, hub_repo, node_repo)`)
      B. `node_service` 가 `self.hub_repository.find(...)` 로 노드를 찾도록 바꿈

    둘 다 프로덕션에서는 첫 호출에 AttributeError 다. 못 잡은 이유가 둘이다 —
    (1) 레포·CI 어디에도 타입체커가 없다(게이트: lint-imports · ruff format · alembic · pytest),
    (2) `tests/conftest.py` 의 `FakeDeviceRepository` 가 세 포트를 한 클래스로 겸하고
        세 자리에 같은 인스턴스를 꽂아, 도메인 서비스 단위 테스트에서는 혼동이
        **원리적으로** 보이지 않는다.

    가르기 전에는 저장소가 하나라 이 버그 종류가 존재하지 않았다 — **분할이 새로 만든
    위험**이라 분할과 같은 판에서 그물을 친다.

무엇으로 잡나: 세 포트가 전부 `@runtime_checkable` 이라 `isinstance` 로 "만족하는가"를
    묻는다. 포트 파일들 자신이 docstring 에 "DI 배선 시 계약 위반 조기 발견용"이라 적어
    뒀는데 레포에 `isinstance` 호출이 0건이었다 — 그 의도를 여기서 처음 쓴다.
    NOTE **배타성은 `isinstance` 로 못 잰다(2026-08-02).** `HubRepository` 가 `release` 를
    잃으면서 그 슬롯 집합이 `NodeRepository` 의 부분집합이 됐고, 구조적 타이핑은 여분
    메서드를 안 보므로 노드 어댑터가 허브 포트도 만족한다. 그래서 배타성 판정만
    **슬롯 집합 등식**으로 올렸다(`_assert_exactly` docstring).

무엇을 안 잡나: 이 테스트는 **컨테이너 배선**만 본다. 도메인 서비스 안에서 잘못된
    속성으로 호출하는 것(뮤테이션 B)은 포트가 그 메서드를 안 가졌으므로 아래
    "배타성" 단언이 간접적으로만 막는다. 그쪽 직접 방어는 타입체커 도입이 정답이다.

DB 없이 돈다: `verify_ready()` 만 no-op 으로 막는다(`test_container_engine_singularity.py`
    와 같은 방식) — 격리 대상과 검증 대상이 겹치지 않게.
"""

from __future__ import annotations

import pytest

from app.common.config import Settings
from app.common.container import build_app_container
from app.core.adapters.outbound.persistence.postgres_schema_readiness import PostgresSchemaReadiness
from app.core.ports.repositories.aircon_repository import AirconRepository
from app.core.ports.repositories.device_repository import DeviceRepository
from app.core.ports.repositories.hub_repository import HubRepository
from app.core.ports.repositories.node_repository import NodeRepository


ALL_DEVICE_PORTS = (AirconRepository, HubRepository, NodeRepository)


@pytest.fixture
def container(monkeypatch):
    monkeypatch.setattr(PostgresSchemaReadiness, "verify_ready", lambda self: None)
    settings = Settings(
        database_url="postgresql+psycopg://u:p@localhost:5432/db",
        invite_code_hash_secret="test-invite-secret",
        jwt_secret_key="test-jwt-secret",
    )
    return build_app_container(settings)


def _port_slots(port) -> frozenset[str]:
    """포트가 선언한 슬롯 이름 — `Protocol` 이 `isinstance` 에 쓰는 그 집합이다."""
    return frozenset(getattr(port, "__protocol_attrs__", None) or _public_names(port))


def _public_names(owner) -> frozenset[str]:
    return frozenset(
        name for name in dir(owner) if not name.startswith("_") and callable(getattr(owner, name, None))
    )


def _assert_exactly(obj, expected, *, where: str) -> None:
    """`obj` 가 **정확히 `expected` 포트의 슬롯 집합**을 가졌는지 본다.

    "만족한다"만 보면 부족하다 — 한 클래스가 세 포트를 다 만족하도록 자라는 순간
    (fake 가 그렇다) 이 테스트가 조용히 무력해진다. **배타성까지** 못박아야
    자리를 뒤섞는 뮤테이션이 빨개진다.

    NOTE **그 배타성을 `isinstance` 만으로는 더 못 잰다(2026-08-02).** `HubRepository` 가
    `release` 를 잃으면서 그 슬롯 집합이 `NodeRepository` 의 **부분집합**이 됐고
    (`announce`·`find`·`find_by`·`find_all`·`update`), 구조적 타이핑은 여분 메서드를
    안 보므로 노드 어댑터가 허브 포트도 만족한다. 그 상태로 두면 `HubService` 에
    노드 저장소를 꽂는 뮤테이션이 그대로 통과한다 — 이 판에서 `HubService` 가 둘 다
    받게 됐으므로 실제로 일어날 수 있는 혼동이다.

    그래서 판정을 **집합 등식**으로 올린다: 어댑터의 공개 메서드 집합이 그 포트의 슬롯
    집합과 같아야 한다. 포함이 아니라 등식이라 부분집합 관계가 있어도 갈린다.
    """
    satisfied = isinstance(obj, expected)
    assert satisfied, f"{where}: {type(obj).__name__} 이 {expected.__name__} 을 만족하지 않는다"

    actual = _public_names(type(obj))
    for port in ALL_DEVICE_PORTS:
        slots = _port_slots(port)
        if port is expected:
            assert actual == slots, (
                f"{where}: {type(obj).__name__} 의 공개 메서드가 {port.__name__} 의 슬롯과 "
                f"다르다 — 남는 것 {sorted(actual - slots)}, 빠진 것 {sorted(slots - actual)}"
            )
        else:
            assert actual != slots, (
                f"{where}: {type(obj).__name__} 이 {port.__name__} 과 같은 슬롯 집합이다 — "
                f"자리를 뒤섞어도 안 걸리는 상태다"
            )


def test_device_ports_discriminate_each_other():
    """세 포트가 서로 배타적인지 먼저 확인한다 — 이 전제가 깨지면 아래 검사가 무의미하다."""
    from app.core.adapters.outbound.persistence.repositories.postgres_aircon_repository import (
        PostgresAirconRepository,
    )
    from app.core.adapters.outbound.persistence.repositories.postgres_hub_repository import (
        PostgresHubRepository,
    )
    from app.core.adapters.outbound.persistence.repositories.postgres_node_repository import (
        PostgresNodeRepository,
    )

    # 생성자 인자는 배타성 판정(메서드 집합)과 무관하다 — None 으로 세워도 된다.
    _assert_exactly(PostgresAirconRepository(None), AirconRepository, where="어댑터")
    _assert_exactly(PostgresHubRepository(None), HubRepository, where="어댑터")
    _assert_exactly(PostgresNodeRepository(None), NodeRepository, where="어댑터")


def test_domain_services_receive_the_right_device_ports(container):
    """도메인 서비스에 꽂힌 장치 포트가 제자리인지 — 뮤테이션 A 를 잡는 단언.

    `AppContainer` 는 장치 도메인 서비스를 직접 노출하지 않는다(usecase 안에 들어 있다).
    그래서 그것을 감싼 usecase 를 통해 닿는다 — 배선을 실제로 태워 확인한다는 뜻이라
    직접 노출보다 오히려 계약에 가깝다.
    """
    aircon_service = container.create_aircon_usecase.aircon_service
    hub_service = container.assign_hub_usecase.hub_service
    node_service = container.pair_nodes_with_aircon_usecase.node_service

    checks = [
        (aircon_service.aircon_repository, AirconRepository, "AirconService.aircon_repository"),
        # HubService 는 NodeRepository 를 **다시** 받는다(2026-08-02) — 해제 시 자식 노드를
        # 푸는 문장이 `NodeRepository.unpair_all` 로 돌아왔고, 소속 해제와 묶는 것은
        # `UnitOfWork` 다. 그 둘이 한 서비스에 함께 있으므로 자리를 뒤섞는 뮤테이션이
        # 여기서 실제로 가능하다 — 아래 두 줄이 그것을 잰다.
        (hub_service.hub_repository, HubRepository, "HubService.hub_repository"),
        (hub_service.node_repository, NodeRepository, "HubService.node_repository"),
        (node_service.node_repository, NodeRepository, "NodeService.node_repository"),
        (node_service.aircon_repository, AirconRepository, "NodeService.aircon_repository"),
        (node_service.hub_repository, HubRepository, "NodeService.hub_repository"),
        # ReportService 는 리딩에 적을 존을 노드가 물린 에어컨에서 읽는다. 엉뚱한 저장소가
        # 꽂혀도 존 조회 실패를 삼키고 존을 비워 저장하므로, 리딩마다 존이 조용히 빠질 뿐
        # 다른 테스트는 안 빨개진다 — 이 줄이 그 배선을 잰다.
        (
            container.report_service.aircon_repository,
            AirconRepository,
            "ReportService.aircon_repository",
        ),
    ]
    for obj, port, where in checks:
        _assert_exactly(obj, port, where=where)


def test_device_assignment_service_receives_the_right_ports(container):
    """MQTT 인바운드 경로(허브·노드 자동 등록)의 포트 배치.

    이 경로는 HTTP 테스트가 안 덮는다 — 잘못 꽂히면 첫 리포트에서 죽고,
    `report_service` 가 예외를 삼키므로 **센서 리딩이 조용히 유실**된다.
    """
    registration = container.report_service.device_assignment
    _assert_exactly(
        registration.hub_repository, HubRepository, where="DeviceAssignmentService.hub_repository"
    )
    _assert_exactly(
        registration.node_repository, NodeRepository, where="DeviceAssignmentService.node_repository"
    )
    # 대장 포트는 `announce` 게이트가 쓴다 — 잘못 꽂히면 게이트가 첫 리포트에서 죽고,
    # 그 죽음도 `report_service` 가 삼켜 **등록된 기기까지 통째로 안 올라온다.**
    #
    # `_assert_exactly` 를 안 쓰는 이유: 그 함수의 배타성 축은 `ALL_DEVICE_PORTS`(배치
    # 포트 셋)이고, 대장 포트는 그 축의 원소가 아니다 — 넣으면 세 배치 포트의 등식 판정이
    # 함께 흔들린다. 여기서 실제로 막아야 하는 혼동(허브·노드 저장소를 이 자리에 꽂기)은
    # 슬롯 집합이 갈려 있어(`create`·`delete` 유무) `isinstance` 만으로 걸린다.
    # 대장 포트는 `DeviceAssignmentService` 가 직접 안 쥐고 `RegistryGateService` 인스턴스에
    # 산다(허브 배정·노드 배정 두 창구가 같은 게이트 인스턴스를 공유한다) — 그래서
    # 이 자리에서 재는 것도 `registry_gate.device_repository` 로 한 단계 내려간다.
    assert isinstance(registration.registry_gate.device_repository, DeviceRepository), (
        "DeviceAssignmentService.registry_gate.device_repository: "
        f"{type(registration.registry_gate.device_repository).__name__} 이 DeviceRepository 를 "
        "만족하지 않는다"
    )


def test_registry_gate_service_is_the_same_instance_across_its_consumers(container):
    """`RegistryGateService` 인스턴스 하나를 자동등록·수동배치 두 창구가 공유하는가.

    각자 새로 만들면 같은 판정(대장 조회·거부 로그)이 두 벌로 갈려, 한쪽만 고치는
    사고가 조용히 통과한다 — 인스턴스가 하나라는 것 자체가 그 사고를 막는 계약이다.
    """
    from_report = container.report_service.device_assignment.registry_gate
    from_place = container.place_node_on_hub_usecase.node_placement_service.registry_gate
    from_unplace = container.unplace_node_from_hub_usecase.node_placement_service.registry_gate

    assert from_place is from_report, "PlaceNodeOnHubUsecase 쪽 RegistryGateService 가 다른 인스턴스다"
    assert from_unplace is from_report, "UnplaceNodeFromHubUsecase 쪽 RegistryGateService 가 다른 인스턴스다"


def test_hub_whitelist_service_is_the_same_instance_across_its_consumers(container):
    """`HubWhitelistService` 인스턴스 하나를 배치·해제·동기화·조회 넷이 공유하는가.

    한도(`limit_of`)·목록(`addresses_of`) 계산이 서비스마다 갈리면 같은 허브를 두고
    화면(get)과 실제 발행(place/unplace/sync)이 다른 답을 낼 수 있다.
    """
    place = container.place_node_on_hub_usecase
    unplace = container.unplace_node_from_hub_usecase
    sync = container.sync_hub_whitelist_usecase
    get = container.get_hub_whitelist_usecase

    reference = place.hub_whitelist_service
    assert unplace.hub_whitelist_service is reference
    assert sync.hub_whitelist_service is reference
    assert get.hub_whitelist_service is reference
    # `NodePlacementService` 도 같은 인스턴스를 받는다 — 배치 원자(attach)의 한도 판정
    # (`addresses_of`)이 usecase 쪽 계산과 갈리지 않아야 한다.
    assert place.node_placement_service.hub_whitelist_service is reference
    assert unplace.node_placement_service.hub_whitelist_service is reference
