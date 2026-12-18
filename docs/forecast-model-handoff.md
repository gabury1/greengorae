# 최종 예측모델 scheduler 전달

원본 final reference의 코드와 weight는 [`packages/greengorae-forecast`](../packages/greengorae-forecast/README.md)에 있다. 해당 README의 설치 명령·실행 예제·입출력 계약부터 사용한다.

- 모델: `M-322100-2212-5.25`, 매장 A/센터별 3 seed, checkpoint 6개 포함.
- Python 3.12 / PyTorch 2.11.0 / NumPy 2.5.4, CPU inference.
- source와 원본 saved prediction 대조: package의 `verification.json` 및 replay fixture.
- `ForecastPredictor(site)`를 프로세스 초기화에서 한 번 만들고 `predict(request)`로 +5~30분 모든 sensor 온도를 받는다.
- `build_input`은 원실측/command 기록을 원 모델의 causal grid·feature로 변환한다. Site mapping·60분 이력 조회·외기 수집·결과 저장은 서버 adapter에서 연결한다.
- 원 실험 외기는 기상청 AWS였다. 외기가 없거나 10분보다 오래되면 임의 보충하지 않고 skip한다.
- P-D21 ③ 방향대로 rule-based judgement는 유지하고 예측값만 저장한다. 이번 전달은 PR #95의 scheduler 코드·DB schema·배포 설정을 수정하지 않는다.

별도 package이므로 scheduler feature branch에 이 전달 commit을 cherry-pick하거나 PR merge 후 가져올 수 있다. 루트 `pyproject.toml`과 `uv.lock`은 변경하지 않았으므로 현재 서버의 `uv sync`만 실행하면 설치되는 구조는 아니다. 서버 dependency 편입과 실시간 호출 활성화는 scheduler 연결 시 결정한다.

서버 루트의 기본 pytest 수집 범위는 `tests/`이며, 모델 테스트는 별도 CI `forecast package` job에서 독립 환경으로 실행한다. 두 suite 모두 CI gate다.
