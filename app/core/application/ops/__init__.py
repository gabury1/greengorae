"""ops(작업지시) 유스케이스 공개 파사드.

목적: application.ops 하위의 개별 유스케이스 모듈들을 패키지 최상위에서
바로 import할 수 있도록 재노출하는 취합 지점.
핵심책임: 유스케이스 클래스 심볼을 __all__로 명시해 공개 API 표면을 고정.
주요 협력자: 같은 패키지의 CancelWorkOrderUsecase / CompleteWorkOrderUsecase /
CreateWorkOrderUsecase / GetWorkOrderDetailUsecase / ListWorkOrdersUsecase.
(포트·도메인은 각 유스케이스 모듈이 직접 다루며, 이 파일은 배선만 담당.)
"""

from app.core.application.ops.cancel_work_order_usecase import CancelWorkOrderUsecase
from app.core.application.ops.complete_work_order_usecase import CompleteWorkOrderUsecase
from app.core.application.ops.create_work_order_usecase import CreateWorkOrderUsecase
from app.core.application.ops.get_work_order_detail_usecase import GetWorkOrderDetailUsecase
from app.core.application.ops.list_work_orders_usecase import ListWorkOrdersUsecase

# __all__: `from ...ops import *` 시 공개 심볼을 이 5개로 한정 — 내부 모듈 경로가
# 밖으로 새지 않게 공개 표면을 고정하는 계약.
__all__ = [
    "CancelWorkOrderUsecase",
    "CompleteWorkOrderUsecase",
    "CreateWorkOrderUsecase",
    "GetWorkOrderDetailUsecase",
    "ListWorkOrdersUsecase",
]
