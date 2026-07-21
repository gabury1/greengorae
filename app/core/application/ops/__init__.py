# ══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case (패키지 취합 지점)   [폴더: application/ops]
# 왜 이 레이어인가: ops 유스케이스들(작업지시 생성/취소/완료/조회/목록)을 한 데
#   모아 재노출하는 패키지 진입점. 자기 로직은 없고 오직 application 계층의
#   유스케이스 클래스들을 import·__all__로 공개하는 파사드 역할이라, 취합 대상이
#   모두 Use Case이므로 이 파일도 Application 레이어에 속한다.
# 의존 규칙: application → ports·domain 만 참조. 어댑터·fastapi·sqlalchemy 직접 import 금지.
# 경계 점검: ✅ 5개 import 전부 같은 application/ops 하위 유스케이스만 참조 —
#   어댑터/프레임워크/인프라를 끌어오지 않아 안→바깥 역참조 없음.
# ═══════════════════════════════════════════════════════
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
