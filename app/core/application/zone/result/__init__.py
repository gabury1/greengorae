"""zone usecase 들이 돌려주는 Result 모음 — 파일 하나에 응답 모양 둘.

여기 오는 기준은 device 갈래와 같다: **돌려주는 usecase 가 둘 이상**이라 소유가 한
usecase 에 안 매인다. `ZoneResult` 는 생성·수정 둘이, `ZoneDetailResult` 는 목록·상세
둘이 돌려준다.

재수출하지 않는다 — 쓰는 쪽은 파일을 직접 가리킨다(`device/result/__init__.py` 와 같은
계약).
"""
