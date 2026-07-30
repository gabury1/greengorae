"""매장 목록 조회 유스케이스 — 대시보드용 매장 요약 목록을 반환한다."""

from app.core.ports.queries.store_queries import StoreQueries


class ListStoresUsecase:
    def __init__(self, store_queries: StoreQueries):
        self.store_queries = store_queries

    def execute(self):
        """매장 요약 목록을 조회 포트에서 가져와 반환한다."""
        return self.store_queries.list_store_summaries()
