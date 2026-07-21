"""매장 목록 조회 유스케이스 — 대시보드용 매장 요약 목록을 반환한다."""

from app.core.ports.repositories.repository import SensorRepository


class ListStoresUsecase:
    def __init__(self, repo: SensorRepository):
        self.repo = repo

    def execute(self):
        """매장 요약 목록을 저장소에서 조회해 반환한다."""
        return self.repo.list_store_summaries()
