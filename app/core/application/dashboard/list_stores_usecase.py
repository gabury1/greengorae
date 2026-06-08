from app.core.ports.repository import SensorRepository


class ListStoresUsecase:
    def __init__(self, repo: SensorRepository):
        self.repo = repo

    def execute(self):
        return self.repo.list_dashboard_store_summaries()
