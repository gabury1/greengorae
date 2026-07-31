"""컨테이너 포트 배치(port placement) 계약 테스트.

WHY 이 파일이 있는가: `DeviceRepository` 를 `Aircon`/`Hub`/`Node` 셋으로 가르는 판(P0-1)의
    적대 검수가 **뮤테이션으로 실증한 사각지대**를 막는다. 두 뮤테이션 모두 전체 스위트가
    초록으로 통과했다:

      A. `container.py` 에서 세 저장소를 자리만 뒤섞음
         (`AirconService(hub_repo, …)` · `NodeService(aircon_repo, hub_repo, node_repo)`)
      B. `node_service` 가 `self.hub_repository.find_node(...)` 를 부르도록 바꿈

    둘 다 프로덕션에서는 첫 호출에 AttributeError 다. 못 잡은 이유가 둘이다 —
    (1) 레포·CI 어디에도 타입체커가 없다(게이트: lint-imports · ruff format · alembic · pytest),
    (2) `tests/conftest.py` 의 `FakeDeviceRepository` 가 세 포트를 한 클래스로 겸하고
        세 자리에 같은 인스턴스를 꽂아, 도메인 서비스 단위 테스트에서는 혼동이
        **원리적으로** 보이지 않는다.

    가르기 전에는 저장소가 하나라 이 버그 종류가 존재하지 않았다 — **분할이 새로 만든
    위험**이라 분할과 같은 판에서 그물을 친다.

무엇으로 잡나: 세 포트가 전부 `@runtime_checkable` 이고 메서드 집합이 겹치지 않아
    `isinstance` 로 완전히 판별된다. 포트 파일들 자신이 docstring 에 "DI 배선 시 계약
    위반 조기 발견용"이라 적어 뒀는데 레포에 `isinstance` 호출이 0건이었다 — 그 의도를
    여기서 처음 쓴다.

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


def _assert_exactly(obj, expected, *, where: str) -> None:
    """`obj` 가 `expected` 포트만 만족하고 나머지 장치 포트는 만족하지 않는지 본다.

    "만족한다"만 보면 부족하다 — 한 클래스가 세 포트를 다 만족하도록 자라는 순간
    (fake 가 그렇다) 이 테스트가 조용히 무력해진다. **배타성까지** 못박아야
    자리를 뒤섞는 뮤테이션이 빨개진다.
    """
    for port in ALL_DEVICE_PORTS:
        satisfied = isinstance(obj, port)
        if port is expected:
            assert satisfied, f"{where}: {type(obj).__name__} 이 {port.__name__} 을 만족하지 않는다"
        else:
            assert not satisfied, (
                f"{where}: {type(obj).__name__} 이 {port.__name__} 도 만족한다 — "
                f"자리를 뒤섞어도 안 걸리는 상태다"
            )


def test_device_ports_discriminate_each_other():
    """세 포트가 서로 배타적인지 먼저 확인한다 — 이 전제가 깨지면 아래 검사가 무의미하다."""
    from app.core.adapters.outbound.persistence.postgres_aircon_repository import (
        PostgresAirconRepository,
    )
    from app.core.adapters.outbound.persistence.postgres_hub_repository import PostgresHubRepository
    from app.core.adapters.outbound.persistence.postgres_node_repository import PostgresNodeRepository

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
    aircon_service = container.create_aircon_usecase._aircon_service
    hub_service = container.register_hub_usecase._hub_service
    node_service = container.pair_nodes_with_aircon_usecase._node_service

    checks = [
        (aircon_service.aircon_repository, AirconRepository, "AirconService.aircon_repository"),
        # HubService 는 NodeRepository 를 더 이상 받지 않는다 — 해제 시 자식 노드를 푸는
        # 문장이 원자 `HubRepository.release` 안으로 들어갔다.
        (hub_service.hub_repository, HubRepository, "HubService.hub_repository"),
        (node_service.node_repository, NodeRepository, "NodeService.node_repository"),
        (node_service.aircon_repository, AirconRepository, "NodeService.aircon_repository"),
        (node_service.hub_repository, HubRepository, "NodeService.hub_repository"),
    ]
    for obj, port, where in checks:
        _assert_exactly(obj, port, where=where)


def test_device_registration_service_receives_the_right_ports(container):
    """MQTT 인바운드 경로(허브·노드 자동 등록)의 포트 배치.

    이 경로는 HTTP 테스트가 안 덮는다 — 잘못 꽂히면 첫 리포트에서 죽고,
    `report_service` 가 예외를 삼키므로 **센서 리딩이 조용히 유실**된다.
    """
    registration = container.report_service._device_registration
    _assert_exactly(
        registration.hub_repository, HubRepository, where="DeviceRegistrationService.hub_repository"
    )
    _assert_exactly(
        registration.node_repository, NodeRepository, where="DeviceRegistrationService.node_repository"
    )
