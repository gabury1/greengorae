"""설치 작업서 종료(완료/취소)가 공유하는 조율 조각.

완료와 취소는 **작업서 전이 + 상세 재조회**가 같고 **매장 승격 여부**가 다르다. 전에는
그 공통부를 저장소 원자 하나(`WorkOrderRepository.close(id, outcome=…)`)가 들고 있었다 —
갈라 두면 공통부가 두 벌이 되어 한쪽만 고쳐지기 때문이라는 근거였다. 그 근거는 지금도
참이라 공통부를 여기 모은다. 달라진 것은 **어디에 모으는가**다: 트랜잭션 경계가
`UnitOfWork` 로 올라오면서 그 자리가 어댑터일 필요가 없어졌다.

여기 있는 것은 조율 조각뿐이고 판정은 없다 — 닫을 수 있나는 `WorkOrder` 가,
운영 시작으로 갈 수 있나는 `Store` 가 답한다.
"""

from datetime import datetime
from typing import Optional
from uuid import UUID

from app.common.error import AppException, OpsErrorCode
from app.core.domain.models.store.enums.store_status import StoreStatus
from app.core.domain.models.store.store import Store
from app.core.ports.contracts.work_order import WorkOrderCloseResultView
from app.core.ports.queries.work_order_queries import WorkOrderQueries
from app.core.ports.repositories.store_repository import StoreRepository


def close_result(
    work_order_id: UUID,
    *,
    work_order_queries: WorkOrderQueries,
    store_status: Optional[str],
) -> WorkOrderCloseResultView:
    """응답 투영을 **같은 트랜잭션 안에서** 읽어 결과 뷰를 만든다.

    `UnitOfWork` 안에서 불려야 한다 — `PostgresWorkOrderQueries.get_work_order_detail`
    이 `read_tx()` 로 주변 세션에 합류하므로, 여기서 읽는 것은 방금 쓴(아직 커밋 전)
    상태다. 커밋 뒤로 미루면 "상태는 바뀌었는데 응답이 500" 경로가 열린다(구
    `close` 가 상세를 자기 트랜잭션에서 읽던 이유가 그것이고, 그 이유만 옮겨왔다).

    ⚠️ 반환 뷰의 `outcome`/`store_status` 는 wire 다(`dashboard_complete_work_order.json`).
    `outcome` 은 여기서 항상 `"OK"` 다 — 실패 두 갈래는 예외로 나간다. 구 계약도
    실질은 같았다(저장소가 `NOT_FOUND`/`ALREADY_CLOSED` 를 돌려주면 유스케이스가 그
    자리에서 같은 코드의 예외로 바꿨고, 그 두 문자열은 응답에 실린 적이 없다).
    그래서 `WorkOrderCloseResultView` 의 Literal 은 **모양 그대로 둔다.**

    Raises:
        AppException(OpsErrorCode.WORK_ORDER_NOT_FOUND): 투영이 비면. 방금 잠그고 갱신한
            행이라 오늘 도달 불가다 — 매장 조인이 끊긴 경우뿐이고, 그때는 블록이
            롤백되어 전이도 함께 되돌아간다(전에는 커밋 뒤 `assert` 라 상태만 바뀌고
            500 이 나갔다).
    """
    detail = work_order_queries.get_work_order_detail(work_order_id)
    if detail is None:
        raise AppException(OpsErrorCode.WORK_ORDER_NOT_FOUND)
    return WorkOrderCloseResultView(outcome="OK", work_order=detail, store_status=store_status)


def is_promoted_by_install(store: Store) -> bool:
    """설치 완료가 승격시키는 매장인가 — **준비 중(ONBOARDING)만**이다.

    ⚠️ `Store.can_activate()` 보다 **좁다**. 엔티티는 INACTIVE 도 운영 시작으로 갈 수
    있다고 답하지만, 설치 완료는 중지된 매장을 되살리는 사건이 아니다(스펙 결정 —
    구 어댑터의 `if locked_status == "ONBOARDING"` 이 같은 좁힘이었고, 그 리터럴
    비교를 정본 enum 으로 바꾼 것이 이 함수다).
    ⚠️ 반대 방향의 어긋남도 여기서 접힌다: 이미 ACTIVE 인 매장에 `activate()` 를 부르면
    엔티티는 `STORE_STATUS_TRANSITION_FORBIDDEN` 을 올리는데, 완료는 그 경우 **조용한
    무동작 + 현재 상태 반환**이 계약이다(멱등 승격, wire 의 `store_status`).
    그래서 호출부는 이 질문이 참일 때만 전이를 태운다.
    """
    return store.status is StoreStatus.ONBOARDING


def promote_store_on_install(store: Store, *, now: datetime) -> None:
    """승격 대상이면 `Store.activate` 를 태운다 — 잠긴 행 위에서 다시 묻는다.

    `StoreRepository.update` 의 `mutate` 콜백으로 쓰인다. 같은 질문을 `promote_store`
    에서도 한 번 하는데(그쪽은 "이 슬롯을 부를 값이 있나"), 여기 다시 있는 이유는
    **그 판정이 락 안에서 나야** 하기 때문이다 — 그쪽의 `find` 는 잠그지 않는다.
    """
    if not is_promoted_by_install(store):
        return
    store.activate(now=now)


def promote_store(store_id: UUID, *, stores: StoreRepository, now: datetime) -> Optional[str]:
    """설치 완료에 딸린 매장 승격. 반환은 wire 의 `store_status` 다.

    `UnitOfWork` 안에서, **작업서 행을 잠근 뒤에** 불려야 한다 — 잠그는 순서는
    work_orders → stores 로 유지한다(구 `close` 가 그 순서였고, 반대로 잡는 경로가
    생기면 교착이 열린다).

    승격 대상이 아니면 U 슬롯을 **아예 안 부른다.** 그 슬롯이 통짜 UPDATE 라 부르는
    것만으로 `stores.updated_at` 이 움직이기 때문이다. 대상이면 부르고, 그때는
    `updated_at` 도 함께 움직인다 — 전에는 `values(status="ACTIVE")` 한 컬럼만 써서
    **승격이 일어나도 매장 `updated_at` 이 안 움직였다.**

    ⚠️ 승격을 건너뛰는 갈래의 `store_status` 는 **잠그지 않은 읽기**에서 온다. 구
    `close` 는 그 자리도 `FOR UPDATE` 였다 — 쓰지 않는 행을 잠가 커밋까지 남의 쓰기를
    막던 것이고, 바뀐 것은 그 표시값이 관측 시점의 값이라는 점이다. 쓰는 갈래는
    그대로 U 슬롯의 락 안에서 판정·갱신한다.

    Returns:
        승격 후(또는 승격 없이 관측한) 매장 상태 문자열. 매장이 없으면 `None` —
        구 `close` 의 `select(...).scalar()` 가 같은 답을 냈다.
    """
    store = stores.find(store_id)
    if store is None:
        return None
    if is_promoted_by_install(store):
        store = stores.update(store.id, lambda s: promote_store_on_install(s, now=now))
    return store.status.value
