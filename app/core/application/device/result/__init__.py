"""device usecase 들이 돌려주는 Result 모음 — 클래스 하나에 파일 하나.

여기 오는 기준은 **돌려주는 usecase 가 둘 이상**이라는 것 하나다.
`CommandIssuedResult` 는 set-interval·set-protocol·허브 리셋·노드 리셋 넷이,
`AirconDetailResult` 는 에어컨 등록·수정 둘이, `HubDetailResult` 는 허브 등록·목록·
미할당목록 셋이, `DeviceResult` 는 대장 등록·재고목록 둘이 돌려준다.

NOTE 공용 타입 창고가 아니다. 옮기는 이유는 공유가 아니라 **소유가 한 usecase 에 매이지
않아서**다. 한쪽에 두면 형제 usecase 들이 타입 하나 때문에 서로를 import 한다.
재수출하지 않는다 — 쓰는 쪽은 각 파일을 직접 가리킨다.
"""
