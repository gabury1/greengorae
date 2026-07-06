import logging
from datetime import datetime, timezone

from app.core.application.control.auto_control_usecase import AutoControlUsecase
from app.core.application.dashboard.list_stores_usecase import ListStoresUsecase

logger = logging.getLogger(__name__)


class ScheduledAutoControlUsecase:
    """자동제어 전매장 1패스 오케스트레이션(매장선택·순회·매장별 예외격리·외기 fallback 주입).

    기존 ControlScheduler.run_once에 있던 application 로직을 application 레이어로 분리한 것.
    타이머(주기·sleep)는 adapters/inbound/control_scheduler.py가 소유한다.
    계약: run_all_stores는 CancelledError 외에는 예외를 던지지 않는다(데몬 안 죽음).

    파일럿 게이트(TG-156): store_allowlist가 주어지면 그 매장만 제어한다.
    None/빈값이면 전매장(기존 동작 유지 — 무회귀). 서버 기동 즉시 전매장 제어되는
    것을 막고 제어 범위를 파일럿 매장으로 좁히기 위한 config 레벨 killswitch.
    """
    def __init__(self, list_stores_usecase: ListStoresUsecase,
                 auto_control_usecase: AutoControlUsecase, ambient_fallback: float,
                 store_allowlist: list[str] | None = None):
        self.list_stores_usecase = list_stores_usecase
        self.auto_control_usecase = auto_control_usecase
        self.ambient_fallback = ambient_fallback
        # 정규화: str·strip·공백제거. 결과가 비면 None(=전매장, 게이트 미적용).
        allowset = {str(s).strip() for s in (store_allowlist or []) if str(s).strip()}
        self.store_allowlist: set[str] | None = allowset or None

    async def run_all_stores(self, now: datetime | None = None) -> None:
        """전 매장 1패스. now=None이면 tick당 1회 datetime.now(UTC) 캡처."""
        # tick당 1회 시각 캡처 — 매장마다 다른 시각 쓰지 않도록
        tick_now = now if now is not None else datetime.now(timezone.utc)
        # 외측: 매장목록 조회 + 순회 전체(어떤 에러든 삼키고 다음 주기로).
        try:
            summaries = self.list_stores_usecase.execute()
            # 파일럿 게이트: allowlist 설정 시 대상 매장만 남긴다.
            if self.store_allowlist is not None:
                total = len(summaries)
                summaries = [s for s in summaries if str(s.id) in self.store_allowlist]
                logger.info(
                    "🚪 파일럿 게이트 적용: allowlist %d개 → 제어 대상 %d/%d 매장",
                    len(self.store_allowlist), len(summaries), total,
                )
            logger.info("🏬 대상 매장 %d개", len(summaries))
            for summary in summaries:
                # 내측: 매장 1개(str 변환 포함). 한 매장 터져도 다음 계속.
                try:
                    store_id = str(summary.id)
                    result = await self.auto_control_usecase.run_cycle(
                        store_id=store_id,
                        ambient_temperature=self.ambient_fallback,
                        now=tick_now,
                    )
                    logger.info("🔄 control cycle store=%s -> %s", store_id, result.status)
                except Exception as exc:
                    logger.exception(
                        "❌ control cycle 실패 store=%s", summary.id,
                        extra={"_obs": {
                            "event": "control_loop_failed",
                            "log_group": "control",
                            "payload": {
                                "tick_id": tick_now.isoformat(),
                                "phase": "store_cycle",
                                "store_id": str(summary.id),
                                "error_type": type(exc).__name__,
                            },
                        }},
                    )
        except Exception as exc:
            logger.exception(
                "❌ control loop 반복 실패",
                extra={"_obs": {
                    "event": "control_loop_failed",
                    "log_group": "control",
                    "payload": {
                        "tick_id": tick_now.isoformat(),
                        "phase": "list_stores",
                        "error_type": type(exc).__name__,
                    },
                }},
            )
