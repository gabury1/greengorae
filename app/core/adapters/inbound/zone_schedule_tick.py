"""adapters/inbound · 시간 트리거 — 벽시계 경계마다 존 시간표 발사를 한 번 깨운다.

`MqttSubscriber` 가 브로커의 메시지를 기다리는 자리라면 여기는 **시계**를 기다린다.
둘 다 바깥 사건을 안으로 들여보내는 구동 어댑터이고, 안에서 무엇이 일어나는지는 모른다 —
매장 순회·존 판정·IR 발행은 전부 `DispatchZoneScheduleUsecase` 가 진다.
이 파일이 지는 것은 **언제 깨우나** 하나뿐이다.

**경계에 정렬한다.** 전환점은 사람이 적은 벽시계 값(`07:00` · `16:00`)이라, 기동 시각을
기준으로 5분을 세면 매번 `07:02:13` 같은 자리에서 깨어나 전환이 최대 한 주기만큼 늦고
그 지연이 재기동마다 달라진다. 경계에 붙이면 지연이 늘 같은 모양이다.

**자고 나서 일한다 — 기동하자마자 한 번 돌지 않는다.** 첫 틱이 다음 경계에 서므로 그 창은
언제나 온전한 한 주기이고, 기동 중에 지나간 전환점도 그 창 안에 있으면 함께 나간다.
반대로 한 경계 안에서 두 번 기동해도 각 프로세스가 보는 창은 경계로 잘려 있어 같은
전환점을 두 번 쏘지 않는다.

NOTE **틱이 돈다고 IR 이 나가는 것은 아니다.** 발사에는 매장·존 상태와 시간표·운영 모드
넷이 다 서야 하고, 그 사슬과 오늘의 실측은 `DispatchZoneScheduleUsecase` 모듈 docstring 에
있다. 로그에 `zone_schedule_tick` 은 찍히는데 명령이 0이면 거기부터 본다.

NOTE **틱을 건너뛰는 것을 따라잡지 않는다.** 한 번 도는 데 한 주기보다 오래 걸리면 그
다음 경계는 지나가 버리고, 그 사이의 전환점은 영영 안 나간다. 유즈케이스가 *"직전 창"* 만
보기 때문이고 그것이 재단언하지 않기로 한 결정의 대가다(그 파일 모듈 docstring).
"""

import asyncio
import logging
from datetime import UTC, datetime

from app.core.application.control.dispatch_zone_schedule_usecase import (
    DispatchZoneScheduleUsecase,
)

logger = logging.getLogger(__name__)


class ZoneScheduleTick:
    def __init__(self, usecase: DispatchZoneScheduleUsecase, interval_seconds: int):
        self.usecase = usecase
        self.interval_seconds = interval_seconds

    async def run(self) -> None:
        """경계마다 한 번씩 깨어나 발사를 시킨다. 취소될 때까지 안 멈춘다.

        한 번이 터져도 루프는 산다 — 틱이 죽으면 그 매장의 시간표가 통째로 멈추는데,
        그 사실이 다음 경계까지 아무 데도 안 나타난다. `asyncio.CancelledError` 는
        `Exception` 이 아니라 여기 안 걸리고, lifespan 의 취소가 그대로 관통한다.
        """
        logger.info(
            "존 시간표 틱 시작",
            extra={
                "_obs": {
                    "event": "zone_schedule_tick_started",
                    "log_group": "system",
                    "payload": {"interval_seconds": self.interval_seconds},
                }
            },
        )
        while True:
            await asyncio.sleep(self._seconds_until_next_boundary(datetime.now(UTC)))
            try:
                await self._tick()
            except Exception:
                logger.exception("존 시간표 틱이 실패했다 — 다음 경계에 다시 돈다")

    async def _tick(self) -> None:
        """한 번 돌린다 — 결과를 세어 로그에 싣는다.

        `run` 의 루프에서 갈라 둔 이유는 `MqttSubscriber._handle_message` 와 같다:
        타이머 없이 위임만 단위 테스트하기 위해서다.
        """
        result = await self.usecase.execute()
        logger.info(
            "존 시간표 틱 완료",
            extra={
                "_obs": {
                    "event": "zone_schedule_tick_complete",
                    "log_group": "control",
                    "payload": {
                        "window_start": result.window_start.isoformat(),
                        "window_end": result.window_end.isoformat(),
                        "zones_examined": result.zones_examined,
                        "switches_found": result.switches_found,
                        "zones_skipped_manual": result.zones_skipped_manual,
                        "commands_published": result.commands_published,
                        "commands_failed": result.commands_failed,
                        "aircons_unreachable": result.aircons_unreachable,
                    },
                }
            },
        )

    def _seconds_until_next_boundary(self, now: datetime) -> float:
        """다음 경계까지 남은 초 — **경계 정각이면 0 이 아니라 한 주기**다.

        0 을 내면 같은 경계에서 곧바로 다시 깨어나 한 창을 두 번 보게 되고, 시계가 그 초에
        머무는 동안 루프가 쉬지 않는다. 나머지가 0 일 때 `주기 - 0` 이 이미 한 주기라
        갈래를 따로 두지 않는다 — 옛 판본에는 `if remainder else` 갈래가 있었는데 두 갈래가
        같은 값을 내는 죽은 조건이었다(2026-08-26 뮤테이션에서 드러났다).
        """
        return self.interval_seconds - now.timestamp() % self.interval_seconds
