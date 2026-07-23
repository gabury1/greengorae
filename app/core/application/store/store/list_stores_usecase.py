"""매장 목록 조회 유스케이스 — 대시보드용 매장 요약 목록을 반환한다."""

from app.core.ports.repositories.store_repository import StoreRepository


class ListStoresUsecase:
    def __init__(self, store_repository: StoreRepository):
        self.store_repository = store_repository

    def execute(self):
        """매장 요약 목록을 저장소에서 조회해 반환한다."""
        return self.store_repository.list_store_summaries()
