"""store schedule usecase 들이 돌려주는 Result 모음 — 클래스 하나에 파일 하나.

여기 오는 기준은 **돌려주는 usecase 가 둘 이상**이라는 것 하나다. `StoreScheduleResult` 가
그렇다 — 조회(`GetStoreScheduleUsecase`)와 저장(`SaveStoreScheduleUsecase`)이 같은 모양을
돌려준다. 저장은 "저장된 결과"를 조회와 같은 본문으로 되돌려주기 때문이다.

NOTE 공용 타입 창고가 아니다. 옮기는 이유는 공유가 아니라 **소유가 한 usecase 에 매이지
않아서**다. 한쪽 usecase 파일에 두면 다른 쪽이 타입 하나 때문에 그 파일을 import 하게 되고,
조회가 저장의 협력자처럼 보인다.
"""
