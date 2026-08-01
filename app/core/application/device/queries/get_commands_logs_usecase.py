"""대시보드 '명령 로그' 조회 유스케이스."""

from app.core.ports.repositories.device_command_repository import DeviceCommandRepository


class GetCommandsLogsUsecase:
    """대시보드 '명령 로그'를 커서 페이지네이션으로 조회하는 유스케이스."""

    def __init__(self, device_command_repository: DeviceCommandRepository):
        self.device_command_repository = device_command_repository

    def execute(self, store_id: str, limit: int, cursor: str | None):
        """매장의 명령 로그를 조회한다. 매장이 없으면 도메인 에러를 던진다."""
        # 매장이 없으면 저장소가 도메인 에러를 던진다. 로그가 없는 경우는 빈 목록으로 온다.
        return self.device_command_repository.find_all(store_id=store_id, limit=limit, cursor=cursor)
