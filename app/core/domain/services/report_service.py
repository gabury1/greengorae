from app.core.ports.models import SensorReport
from app.core.ports.repository import SensorRepository


class ReportService:
    """센서 리포트 도메인 서비스. MQTT 리포트 저장 및 조회를 담당한다."""

    def __init__(self, repo: SensorRepository):
        self.repo = repo

    def process_report(self, report: SensorReport):
        """MQTT에서 수신한 센서 리포트를 DB에 저장한다."""
        self.repo.save_report(report)

    def get_history(self, limit: int = 100):
        """최근 센서 리포트 이력을 조회한다."""
        return self.repo.get_reports(limit)

    def get_latest_hub(self):
        """가장 최근 허브 리포트를 반환한다."""
        return self.repo.get_latest_report()

    def get_latest_sensors(self):
        """노드별 최신 센서 데이터를 반환한다."""
        return self.repo.get_latest_by_node()
