"""store settings usecase 들이 돌려주는 Result 모음 — 클래스 하나에 파일 하나.

여기 오는 기준은 **돌려주는 usecase 가 둘 이상**이라는 것 하나다. 설정 화면은 조회 하나와
저장 둘이 같은 두 조각(영업시간·온도범위)을 다루므로, 그 둘이 여기 산다. 조회·저장이 각자
자기 봉투(`MobileSettingsResult`·`BusinessHoursUpdateResult`·`TemperatureRangeUpdateResult`)
를 갖고 그 안에 이것들을 품는다 — 봉투는 소비자가 하나뿐이라 각 usecase 파일에 남는다.

NOTE 공용 타입 창고가 아니다. 옮기는 이유는 공유가 아니라 **소유가 한 usecase 에 매이지
않아서**다. 한쪽에 두면 형제 usecase 들이 타입 하나 때문에 서로를 import 한다.
"""
