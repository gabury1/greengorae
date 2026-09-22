"""ports · Contract — 허브 해제 한 건이 **남긴 것**."""

from dataclasses import dataclass


@dataclass(frozen=True)
class HubUnassignment:
    """`HubService.unassign` 이 해제하면서 확보한 값 — 감사가 물어야 하는 두 가지.

    **MAC 이 여기 실리는 이유가 이 타입의 존재 이유다.** 해제 뒤에는 그 허브를 이 매장
    술어로 다시 못 찾으므로, 감사에 실을 MAC 을 부르는 쪽이 따로 읽으면 같은 행을 두 번
    읽고 같은 404 규칙을 두 모양으로 적게 된다. 경계 판정을 하며 이미 읽은 서비스가 그
    값을 함께 돌려주면 그 두 번째 읽기가 통째로 사라진다.

    `tuple` 이 아닌 이유: 부르는 쪽이 위치로 풀면 칸이 하나 늘 때 조용히 어긋난다.
    """

    hub_mac: str  # 뗀 허브의 MAC. 감사에 실린다 — 해제 뒤에는 이 매장에서 못 찾는다
    unpaired_nodes: int  # 딸려 배정이 풀린 노드 수. 라우터가 응답 본문에 싣는 숫자다
