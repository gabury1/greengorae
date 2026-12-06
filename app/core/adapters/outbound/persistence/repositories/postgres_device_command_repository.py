"""PostgresDeviceCommandRepository — DeviceCommandRepository 포트의 Postgres 구현."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Callable, Optional, Sequence

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy import literal, tuple_, exists, func, insert, select, update
from sqlalchemy.engine import RowMapping
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from uuid import UUID


from app.common.error import AppException, DeviceErrorCode, StoreErrorCode
from app.core.adapters.outbound.persistence.orm.control import (
    DeviceCommandRow,
)
from app.core.adapters.outbound.persistence.orm.device import AirconRow, HubRow
from app.core.adapters.outbound.persistence.orm.store import StoreRow
from app.core.adapters.outbound.persistence.write_tx import write_tx
from app.core.domain.models.device.device_command import DeviceCommand
from app.core.domain.models.device.enums.command_source import CommandSource
from app.core.domain.models.device.enums.command_status import CommandStatus
from app.core.domain.models.device.enums.command_type import CommandType
from app.core.ports.repositories.store_scope import ANY_STORE, UNSET, AnyStore, Unset
from app.core.ports.repositories.device_command_log_repository import DeviceCommandLogRepository
from app.core.ports.repositories.device_command_repository import DeviceCommandRepository, SettledCommand

logger = logging.getLogger(__name__)


class PostgresDeviceCommandRepository(DeviceCommandRepository, DeviceCommandLogRepository):
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        command_ttl_seconds: int = 600,
    ):
        self.session_factory = session_factory
        self.command_ttl_seconds = command_ttl_seconds

    def find(self, command_id: UUID, *, for_update: bool = False) -> Optional[DeviceCommand]:
        """id 한 칸 조건으로 행 하나. 없으면 `None`. `for_update` 계약은 포트 docstring 이 진다."""
        device_commands = DeviceCommandRow.__table__
        statement = select(device_commands).where(device_commands.c.id == command_id)
        if for_update:
            statement = statement.with_for_update()
        with self.session_factory() as session:
            row = session.execute(statement).mappings().first()
        if row is None:
            return None
        return self._command(row)

    def has_newer(self, command: DeviceCommand) -> bool:
        """같은 대상 칸 · 같은 종류 · 정렬 키가 더 뒤인 행이 하나라도 있나. 포트 docstring 참조."""
        device_commands = DeviceCommandRow.__table__
        target = DeviceCommand.TARGET_BY_TYPE[command.command_type]
        statement = select(
            exists().where(
                device_commands.c[target] == getattr(command, target),
                device_commands.c.command_type == command.command_type,
                tuple_(device_commands.c.created_at, device_commands.c.id)
                > tuple_(literal(command.created_at), literal(command.id)),
            )
        )
        with self.session_factory() as session:
            return bool(session.execute(statement).scalar_one())

    def find_many(self, command_ids: Sequence[UUID]) -> list[DeviceCommand]:
        """id 묶음 한 문장. 포트 docstring 참조."""
        if not command_ids:
            return []
        device_commands = DeviceCommandRow.__table__
        statement = select(device_commands).where(device_commands.c.id.in_(list(command_ids)))
        with self.session_factory() as session:
            rows = session.execute(statement).mappings().all()
        return [self._command(row) for row in rows]

    def mark_sent_many(self, command_ids: Sequence[UUID], *, now: datetime) -> int:
        """PENDING 만 SENT 로 바꾸는 UPDATE 한 문장. 포트 docstring 참조."""
        if not command_ids:
            return 0
        device_commands = DeviceCommandRow.__table__
        statement = (
            update(device_commands)
            .where(
                device_commands.c.id.in_(list(command_ids)),
                device_commands.c.status == CommandStatus.PENDING,
            )
            .values(status=CommandStatus.SENT, sent_at=now)
        )
        with write_tx(self.session_factory) as session:
            return session.execute(statement).rowcount

    def find_open(self, *, hub_id: UUID, command_type: CommandType) -> list[DeviceCommand]:
        """허브 · 종류 · 저장 상태 세 칸 조건. 포트 docstring 참조."""
        device_commands = DeviceCommandRow.__table__
        statement = select(device_commands).where(
            device_commands.c.hub_id == hub_id,
            device_commands.c.command_type == command_type,
            device_commands.c.status.in_([CommandStatus.PENDING, CommandStatus.SENT]),
        )
        with self.session_factory() as session:
            rows = session.execute(statement).mappings().all()
        return [self._command(row) for row in rows]

    def find_latest(self, *, hub_mac: str, cmd_id: int, for_update: bool = False) -> Optional[DeviceCommand]:
        """(허브 MAC, 명령 번호) → 살아 있는 명령 하나. 없으면 `None`. 인덱스 `ix_device_commands_hub_cmd_id`.

        `mqtt_cmd_id` 가 1~65535 순환이라 같은 짝의 옛 행이 남아 있다 — `.one_or_none()` 이
        아니라 **최신순 첫 행**을 준다. "끝난 명령은 못 바꾼다"를 여기 술어로 만들지
        않는다: 그건 도메인 규칙이라 엔티티가 진다(포트 docstring).

        `for_update` 는 포트 docstring 이 계약을 진다. 잠기는 것은 **`device_commands` 의
        그 한 행뿐**이다 — 허브는 WHERE 안의 스칼라 서브쿼리라 락 대상이 아니다.
        """
        device_commands = DeviceCommandRow.__table__
        hubs = HubRow.__table__
        statement = (
            select(device_commands)
            .where(
                device_commands.c.hub_id
                == select(hubs.c.id).where(hubs.c.mac_address == hub_mac).scalar_subquery(),
                device_commands.c.cmd_id == cmd_id,
            )
            .order_by(device_commands.c.created_at.desc())
            .limit(1)
        )
        if for_update:
            # 고칠 셈으로 읽는 자리 — 커밋까지 이 행을 쥔다(포트 docstring). 매치하는 행이
            # 없으면 잠기는 것도 없다: 아직 없는 명령의 발행 경합은 이것으로 안 막힌다.
            statement = statement.with_for_update()
        with self.session_factory() as session:
            row = session.execute(statement).mappings().first()
        if row is None:
            return None
        return self._command(row)

    def find_all(
        self,
        *,
        store_id: str | AnyStore,
        hub_id: UUID | Unset = UNSET,
        limit: int = 50,
        after: tuple[datetime, str] | Unset = UNSET,
    ) -> list[DeviceCommand]:
        """명령을 최신순으로. **저장값 그대로** — 만료 표시 판정은 엔티티가 진다.

        SQL 은 행만 뽑는다. 여기서 `case(… expires_at < now() → 'EXPIRED')` 로 표시 상태를
        만들면 만료 경계가 `DeviceCommand.effective_status` 와 이 문장 두 곳에 생긴다.
        """
        stores = StoreRow.__table__
        device_commands = DeviceCommandRow.__table__
        aircons = AirconRow.__table__

        if store_id is ANY_STORE:
            # 매장 경계 없이 고른다(허브 명령 로그). 에어컨이 없는 설정 명령도 담긴다.
            statement = select(device_commands)
        else:
            # 매장 경계는 조인으로 진다 — `store_id` 칸은 기록 순간의 사실이고 옛 행은 비어 있다.
            # 「매장 → 에어컨 → 명령」으로 `ix_device_commands_aircon_created_at` 을 타 그 매장
            # 에어컨들의 명령만 읽는다. 설정 · 화이트리스트 명령은 `aircon_id` 가 없어 일부러
            # 안 잡힌다 — 그 명령은 허브 명령 로그(`store_id=ANY_STORE, hub_id=`)로 본다.
            statement = (
                select(device_commands)
                .select_from(aircons.join(device_commands, device_commands.c.aircon_id == aircons.c.id))
                .where(aircons.c.store_id == store_id)
            )
        if hub_id is not UNSET:
            statement = statement.where(device_commands.c.hub_id == hub_id)
        if after is not UNSET:
            # keyset — 지점보다 **과거**인 행만. 정렬이 둘 다 DESC 라 단일 튜플 비교로 성립한다.
            statement = statement.where(
                tuple_(device_commands.c.created_at, device_commands.c.id)
                < tuple_(literal(after[0]), literal(UUID(after[1])))
            )
        statement = statement.order_by(
            device_commands.c.created_at.desc(), device_commands.c.id.desc()
        ).limit(limit)

        with self.session_factory() as session:
            if store_id is not ANY_STORE:
                store_exists = session.execute(select(exists().where(stores.c.id == store_id))).scalar_one()
                if not store_exists:
                    raise AppException(StoreErrorCode.STORE_NOT_FOUND)
            rows = session.execute(statement).mappings().all()
        return [self._command(row) for row in rows]

    def latest_cmd_ids(self, hub_macs: Sequence[str]) -> dict[str, int]:
        """허브마다 가장 최근 행의 번호. `DISTINCT ON (hub_id) … ORDER BY hub_id, created_at DESC` 한 문장.

        번호 칸이 빈 행(① 채우기 전에 번호가 없던 옛 행)은 뺀다. 키가 없을 때만 도는 조회라
        인덱스를 더하지 않는다.
        """
        if not hub_macs:
            return {}
        device_commands = DeviceCommandRow.__table__
        hubs = HubRow.__table__
        statement = (
            select(hubs.c.mac_address, device_commands.c.cmd_id)
            .select_from(device_commands.join(hubs, device_commands.c.hub_id == hubs.c.id))
            .where(hubs.c.mac_address.in_(list(hub_macs)), device_commands.c.cmd_id.is_not(None))
            .distinct(device_commands.c.hub_id)
            .order_by(
                device_commands.c.hub_id, device_commands.c.created_at.desc(), device_commands.c.id.desc()
            )
        )
        with self.session_factory() as session:
            return {mac: cmd_id for mac, cmd_id in session.execute(statement).all()}

    def create(self, command: DeviceCommand) -> DeviceCommand:
        """명령 한 행을 만든다 — **엔티티가 정한 값을 그대로 넣는다.**

        `node_id`·`hub_id` 를 재조회 값으로 덮지 않는다. 엔티티를 받으면서 그 필드를 안
        믿으면 저장소가 대상을 조용히 재라우팅하게 된다.

        대상이 없거나 방금 사라졌으면 FK 위반이 나고 그것을 도메인 예외로 번역한다 —
        호출자(`ManualControlUsecase`)는 그 앞에서 이미 같은 코드로 존재를 확인한다.
        INSERT 앞의 재조회로는 그 창이 안 닫힌다(별도 세션이라 원자가 아니다). 실제로
        잘못된 쓰기를 막는 것은 FK 제약이다.

        NOTE `expires_at` 은 **DB 시계 기준 TTL** 이라 엔티티 값을 안 쓴다(clock 규약 §6).
        `created_at` 도 `server_default now()` 를 받는다. 그 둘이 이 슬롯이 일부러 안 넣는
        컬럼이고, 등록부(`_CANON_CRUD_ADAPTERS` 의 여섯째 칸)가 그 선언을 스키마에 맞댄다.
        """
        device_commands = DeviceCommandRow.__table__
        try:
            with write_tx(self.session_factory) as session:
                inserted = session.execute(
                    insert(device_commands)
                    .values(
                        # `id`·`command_type`·`source`·`status` 는 엔티티가 들고 온다
                        # (`DeviceCommand.issue` — uuid7 발급 + 저장 제약 셋의 사전 검증).
                        id=command.id,
                        aircon_id=command.aircon_id,
                        node_id=command.node_id,
                        hub_id=command.hub_id,
                        member_id=command.member_id,
                        command_type=command.command_type,
                        payload=command.payload,
                        source=command.source,
                        status=command.status,
                        # 갓 발행된 명령엔 없는 값들이지만 **명시한다** — 통짜 생성이라
                        # 빠진 컬럼은 "DB 가 정한다"는 뜻이 되고, 이 셋은 그렇지 않다.
                        sent_at=command.sent_at,
                        acked_at=command.acked_at,
                        error_message=command.error_message,
                        cmd_id=command.cmd_id,
                        tick_at=command.tick_at,
                        store_id=command.store_id,
                        # NOTE **DB 시계다.** 만료 표시가 조회 시점에 `expires_at` 으로
                        # 판정되는데 그 비교 상대가 DB 시계라, 발행을 앱 시계로 찍으면
                        # skew 만큼 TTL 이 늘거나 준다. 같은 행의 `created_at` 도
                        # `server_default now()` 라 한 행 안에서 두 시계가 갈린다.
                        # `tests/integration/test_dashboard_command_expiry_db.py` 가
                        # |expires_at - (created_at + TTL)| < 2s 로 그 관계를 잰다.
                        expires_at=func.now()
                        + func.make_interval(0, 0, 0, 0, 0, 0, self.command_ttl_seconds),
                    )
                    .returning(*device_commands.c)
                )
                row = inserted.mappings().first()
                assert row is not None, "방금 넣은 명령 행을 같은 트랜잭션에서 못 읽었다"
        except IntegrityError as exc:
            # 타겟(에어컨/노드/허브)이 없거나 방금 사라졌다 — 막는 것은 DB(FK)이고
            # 여기서는 번역만 한다.
            raise AppException(DeviceErrorCode.DASHBOARD_AIRCON_NOT_FOUND) from exc

        # 저장된 행으로 재구성한다 — DB 가 정한 값(`expires_at`·`created_at`)이 실려 온다.
        return self._command(row)

    def create_many(self, commands: Sequence[DeviceCommand]) -> list[DeviceCommand]:
        """여러 행을 `INSERT … VALUES (…), (…) RETURNING` 한 문장으로 넣는다. 칸 · 시계는 `create` 와 같다."""
        if not commands:
            return []
        device_commands = DeviceCommandRow.__table__
        expires_at = func.now() + func.make_interval(0, 0, 0, 0, 0, 0, self.command_ttl_seconds)
        try:
            with write_tx(self.session_factory) as session:
                rows = (
                    session.execute(
                        insert(device_commands)
                        .values(
                            [
                                {
                                    "id": command.id,
                                    "aircon_id": command.aircon_id,
                                    "node_id": command.node_id,
                                    "hub_id": command.hub_id,
                                    "member_id": command.member_id,
                                    "command_type": command.command_type,
                                    "payload": command.payload,
                                    "source": command.source,
                                    "status": command.status,
                                    "sent_at": command.sent_at,
                                    "acked_at": command.acked_at,
                                    "error_message": command.error_message,
                                    "cmd_id": command.cmd_id,
                                    "tick_at": command.tick_at,
                                    "store_id": command.store_id,
                                    "expires_at": expires_at,
                                }
                                for command in commands
                            ]
                        )
                        .returning(*device_commands.c)
                    )
                    .mappings()
                    .all()
                )
        except IntegrityError as exc:
            raise AppException(DeviceErrorCode.DASHBOARD_AIRCON_NOT_FOUND) from exc
        return [self._command(row) for row in rows]

    def add_settled_many(self, commands: Sequence[DeviceCommand]) -> int:
        """`INSERT … ON CONFLICT (id, created_at) DO NOTHING` 한 문장. 시각은 엔티티 값 그대로다.

        대상이 사라져 외래 키에 걸리면 묶음 전체가 들어가지 않으므로 한 행씩 다시 넣고, 그래도 안 되는
        행은 로그만 남기고 넘긴다. 끝난 기록 하나 때문에 내려보내기 전체가 멈추면 안 된다.
        """
        if not commands:
            return 0
        try:
            return self._insert_settled(commands)
        except IntegrityError:
            logger.warning("끝난 명령 묶음이 외래 키에 걸려 한 건씩 다시 넣는다: %d건", len(commands))
        added = 0
        for command in commands:
            try:
                added += self._insert_settled([command])
            except IntegrityError:
                logger.warning("대상이 없어 끝난 명령을 넣지 못하고 넘긴다: command_id=%s", command.id)
        return added

    def _insert_settled(self, commands: Sequence[DeviceCommand]) -> int:
        """칸 전부를 엔티티 값으로 넣고 새로 들어간 행 수를 준다. `hub_mac` · `decision_id` 는 칸이 없다."""
        device_commands = DeviceCommandRow.__table__
        statement = (
            pg_insert(device_commands)
            .values(
                [
                    {
                        "id": command.id,
                        "aircon_id": command.aircon_id,
                        "node_id": command.node_id,
                        "hub_id": command.hub_id,
                        "member_id": command.member_id,
                        "command_type": command.command_type,
                        "payload": command.payload,
                        "source": command.source,
                        "status": command.status,
                        "created_at": command.created_at,
                        "sent_at": command.sent_at,
                        "acked_at": command.acked_at,
                        "expires_at": command.expires_at,
                        "error_message": command.error_message,
                        "cmd_id": command.cmd_id,
                        "tick_at": command.tick_at,
                        "store_id": command.store_id,
                    }
                    for command in commands
                ]
            )
            .on_conflict_do_nothing(index_elements=["id", "created_at"])
            .returning(device_commands.c.id)
        )
        with write_tx(self.session_factory) as session:
            return len(session.execute(statement).all())

    def find_scheduled_since(self, *, aircon_ids: Sequence[UUID], tick_at: datetime) -> list[DeviceCommand]:
        """`aircon_id IN (…) AND tick_at >= :tick_at` 한 문장. 포트 docstring 참조."""
        if not aircon_ids:
            return []
        device_commands = DeviceCommandRow.__table__
        statement = select(device_commands).where(
            device_commands.c.aircon_id.in_(list(aircon_ids)),
            device_commands.c.tick_at >= tick_at,
        )
        with self.session_factory() as session:
            rows = session.execute(statement).mappings().all()
        return [self._command(row) for row in rows]

    def find_unsent(self, *, created_after: datetime, created_before: datetime) -> list[DeviceCommand]:
        """PENDING 부분 인덱스(`ix_device_commands_pending_created_at`)를 타는 한 문장. 포트 docstring 참조.

        `status = 'PENDING'` 은 바인드 파라미터가 아니라 문장에 값으로 적는다. 제네릭 플랜은 값을
        모른 채 세워지므로, 파라미터로 내보내면 부분 인덱스의 조건과 맞는지 못 가려 인덱스를 못 탄다.
        """
        device_commands = DeviceCommandRow.__table__
        statement = select(device_commands).where(
            device_commands.c.status == literal(CommandStatus.PENDING.value, literal_execute=True),
            device_commands.c.source != CommandSource.AUTO,
            device_commands.c.created_at >= created_after,
            device_commands.c.created_at < created_before,
        )
        with self.session_factory() as session:
            rows = session.execute(statement).mappings().all()
        return [self._command(row) for row in rows]

    def read_settled(self, *, limit: int) -> list[SettledCommand]:
        """DB 에서는 끝난 명령이 이미 제자리에 있어 내려보낼 것이 없다."""
        return []

    def forget_settled(self, receipts: Sequence[str]) -> None:
        """내려보낼 것이 없으므로 지울 것도 없다."""

    def find_overdue(self, *, expired_before: datetime, limit: int) -> list[DeviceCommand]:
        """DB 에서는 만료를 조회 시점의 판정(`effective_status`)이 맡아 따로 고를 것이 없다."""
        return []

    @staticmethod
    def _command(row: RowMapping) -> DeviceCommand:
        """행 → 엔티티. **저장값 그대로, 엄격하게.**

        관용(깨진 `payload` JSONB → 빈 dict 강하)을 여기 두면 안 된다. U 가 통짜 UPDATE 라
        그 빈 값이 되쓰여 **명령 본문이 영구 소실**된다. 파싱 실패는 그대로 올린다.

        `decision_id` 는 `device_commands` 에 **컬럼이 없다** — 엔티티에만 있는 필드라
        복원할 값이 없고, 아래 통짜 UPDATE 의 `.values()` 에도 안 들어간다.
        """
        return DeviceCommand.model_validate(dict(row))

    def update(self, command_id: UUID, mutate: Callable[[DeviceCommand], None]) -> DeviceCommand:
        """비관적 락 5단계. 무엇이 옳은지는 엔티티가 판정한다.

        상태를 `.values(status="FAILED", …)` 로 직접 덮지 않는다 — 갈 수 있는 전이인지는
        `DeviceCommand.fail`/`mark_sent`/`mark_acked` 가 판정하고, 거절하면 아래 UPDATE 가
        발행되지 않는다. DB 는 그 방어를 대신 안 걸어 준다: `ck_device_commands_acked_at`
        은 `status != 'ACKED'` 면 무조건 통과라 `acked_at` 이 남은 `FAILED` 행도 통과한다.
        """
        device_commands = DeviceCommandRow.__table__
        with write_tx(self.session_factory) as session:
            # (1) 대상 행을 잠근다. 매장 경계 arm 은 없다 — `device_commands` 는 매장에
            #     매달린 테이블이 아니고(`store_id` 는 기록 순간의 사실일 뿐 경계가 아니다)
            #     경계는 발행 시점에 호출부가 이미 쳤다.
            locked = (
                session.execute(
                    select(device_commands).where(device_commands.c.id == command_id).with_for_update()
                )
                .mappings()
                .one_or_none()
            )
            if locked is None:
                raise AppException(DeviceErrorCode.COMMAND_NOT_FOUND)

            # (2) 잠근 행 → 엔티티 복원. 저장값 그대로.
            entity = self._command(locked)

            # (3) 호출자가 준 콜백. 갈 수 없는 전이면 여기서 예외가 나고 아래 UPDATE 는
            #     발행되지 않는다 — `write_tx` 가 커밋 없이 끝나 롤백된다.
            mutate(entity)

            # (4) 저장 시점 불변식 없음 — 이 엔티티의 규칙은 전부 한 행으로 판정된다.

            # (5) 통짜 UPDATE + RETURNING. `device_commands` 17컬럼 중 기본 키 둘(`id` · `created_at`)을 뺀 15개를
            #     전부 적는다. 여기서 빠진 컬럼은 지워지는 게 아니라 **갱신이 조용히 유실**된다.
            #     시각 둘(`sent_at`·`acked_at`)은 잠근 행에서 복원한 값을 그대로
            #     되쓴다 — 값이 안 바뀌므로 DB 시계/앱 시계 판정이 달라지지 않는다.
            row = (
                session.execute(
                    update(device_commands)
                    .where(device_commands.c.id == command_id)
                    .values(
                        aircon_id=entity.aircon_id,
                        node_id=entity.node_id,
                        hub_id=entity.hub_id,
                        member_id=entity.member_id,
                        command_type=entity.command_type.value,
                        payload=entity.payload,
                        source=entity.source.value,
                        status=entity.status.value,
                        sent_at=entity.sent_at,
                        acked_at=entity.acked_at,
                        expires_at=entity.expires_at,
                        error_message=entity.error_message,
                        cmd_id=entity.cmd_id,
                        tick_at=entity.tick_at,
                        store_id=entity.store_id,
                    )
                    .returning(*device_commands.c)
                )
                .mappings()
                .first()
            )
            # (5-1) 오늘은 도달 불가다 — (1)의 락 술어와 (5)의 UPDATE 술어가 같은 `id` 라
            #     잠긴 행은 반드시 갱신된다. 그래도 막는 이유는 두 술어 중 한쪽만 손대는
            #     변경이 실제로 일어나기 때문이다.
            if row is None:
                raise AppException(DeviceErrorCode.COMMAND_NOT_FOUND)
        # (6) 갱신된 행으로 재구성해 반환. 저장값 그대로다.
        return self._command(row)
