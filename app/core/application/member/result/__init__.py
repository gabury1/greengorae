"""member usecase 들이 돌려주는 Result 모음 — 클래스 하나에 파일 하나.

여기 오는 기준은 **돌려주는 usecase 가 둘 이상**이라는 것 하나다. 하나뿐이면 그 usecase
파일 안에 산다(`MemberListResult` 가 그렇다 — 목록 하나만 돌려준다).

⚠️ 공용 타입 창고가 아니다. 옮기는 이유는 공유가 아니라 **소유가 한 usecase 에 매이지
않아서**다. 전에는 `MemberDetailResult` 가 `get_member_usecase.py` 에 살았고, 그래서 수정·정지·목록
usecase 가 타입 하나 때문에 조회 usecase 를 import 했다 — 조회가 그들의 협력자처럼 보였다.
"""
