# 2026-06-06 DB 설계 미확정 테이블 정의 되돌리기

## 맥락

Greengorae backend 레포에서 `docs/database/web-app-db-design.md`를 수정하던 중, `comfort_feedback`과 `manual_controls` 두 테이블을 사용자 확인 없이 세부 정의까지 문서에 반영했다.

사용자는 이전에 "한번에 다 수정하지 말고 나한테 컨펌받고 수정해"라고 요청했다. 따라서 테이블 존재 여부와 상세 컬럼/제약/흐름은 대화로 단계별 확인을 받아야 했다.

## 현재 사용자 결정

사용자는 되돌림 선택지 중 1번을 선택했다.

1. 방금 추가한 `comfort_feedback`, `manual_controls` 정의 부분만 되돌리고, 테이블명/역할/컬럼을 다시 대화로 맞춘 뒤 반영

## 작업 기준

이번 작업은 사용자가 지적한 절차 위반을 바로잡기 위한 최소 되돌림이다. 되돌릴 범위는 방금 임의로 확정한 두 테이블 관련 변경으로 한정한다.

되돌릴 대상:

- 결론의 16개 테이블 문구를 14개 테이블로 복원
- 테이블 목록에서 `comfort_feedback`, `manual_controls` 제거
- 새로 삽입한 `comfort_feedback` 테이블 정의 전체 제거
- 새로 삽입한 `manual_controls` 테이블 정의 전체 제거
- Recent Events에서 두 테이블이 현재 원천 테이블이라고 확정한 문장을 다시 후보/추가 예정 표현으로 낮춤
- Coverage에서 두 기능이 현재 설계가 담는다고 추가한 bullet 제거
- Missing 목록에 수동 제어와 너무 더워요/추워요를 다시 추가
- Migration Order를 14개 테이블 기준으로 되돌림

건드리지 않을 대상:

- 이전에 합의된 `hubs.name`, `nodes.name`, `nodes.install_location`, `nodes.install_note`
- PIN 흐름 배제, `1 AC = 1 zone` 비강제 등 이미 사용자와 맞춘 결정
- Recent Events 파생 read model 문서 자체
- 다른 파일과 코드

## 다음 단계

되돌림 후 `git diff --check`로 문서 문법/공백 오류를 확인한다. 이후 테이블 설계는 `comfort_feedback`부터 역할과 필드 후보를 채팅으로 제시하고 사용자 확인을 받은 뒤 문서에 반영한다.
