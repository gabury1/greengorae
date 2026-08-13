"""auth usecase 들이 돌려주는 Result 모음 — 발급 결과 한 파일.

`session_result.py` 하나뿐인데도 폴더인 것은 형제 갈래(`device`·`ops`·`membership`·
`member`·`store`)와 자리를 맞추기 위해서다. 세션 발급 결과는 소셜 로그인·매장 합류·
개발용 발급 셋이 함께 돌려주므로 한 usecase 에 매이지 않는다.

NOTE 재수출하지 않는다 — 쓰는 쪽은 `…auth.result.session_result` 를 직접 가리킨다.
"""
