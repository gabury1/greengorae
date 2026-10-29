"""수신 프로세스의 조립 — 큐 어댑터 · 묶음 전송기 · 구독기를 잇는다."""

from app.common.config import Settings
from app.entrypoints.receiver.forwarder import ReportBatchForwarder
from app.entrypoints.receiver.subscriber import PahoReportSubscriber


def build(settings: Settings) -> tuple[PahoReportSubscriber, ReportBatchForwarder]:
    """설정에서 구독기와 전송기 한 쌍을 세운다. 다음 걸음에서 채운다."""
    raise NotImplementedError("receiver build is not wired yet")
