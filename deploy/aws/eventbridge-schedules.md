# EventBridge 스케줄 — 계산 시작 신호를 SQS 에 넣는다

5분마다 계산 시작 신호(`trigger`) 한 통을 `schedule_trigger` 큐에 넣는 EventBridge Scheduler 스케줄이다.
스케줄러 워커(`app.entrypoints.scheduler`)가 그 신호를 버킷 작업 `buckets` 개로 펼치고, 버킷마다 명령을 기록해
자동 명령 큐에 넣는다. 보내는 것은 제어 워커다.

로컬 · 개발은 이 스케줄이 없다. 앱 안 틱(`TEMPIO_EMBEDDED_TICK_SCHEDULER`, 기본 켜짐)이 같은 신호를 넣는다.

## 스케줄 한 벌

| 칸 | 값 | 왜 |
|---|---|---|
| 이름 | `greengorae-schedule-trigger` | 큐 이름과 같게 둔다 |
| 식 | `cron(0/5 * * * ? *)` · 시간대 `UTC` | `rate(5 minutes)` 는 스케줄을 만든 시각부터 세어 5분 경계(:00 · :05 …)에 서지 않는다. 신호의 `tick_at` 은 경계 시각이어야 같은 신호 두 번이 같은 틱이 된다 |
| 유연한 시간 창 | `OFF` | 경계 시각에 바로 넣는다 |
| 대상 | `schedule_trigger` 큐(SQS) ARN | |
| 입력 | 아래 JSON | `<aws.scheduler.scheduled-time>` 은 그 회차의 예정 시각(UTC `Z`)으로 바뀐다. 경계 시각 그대로다 |
| 재시도 | 이벤트 최대 나이 300초 · 최대 3번 | 한 주기(300초)를 넘은 신호는 스케줄러가 어차피 버린다(`schedule_trigger_stale`) |
| 실행 역할 | `sqs:SendMessage` 를 그 큐 하나에만 | |

```json
{"version": 1, "kind": "trigger", "tick_at": "<aws.scheduler.scheduled-time>", "buckets": 1}
```

## 만들기

```bash
aws scheduler create-schedule \
  --name greengorae-schedule-trigger \
  --schedule-expression 'cron(0/5 * * * ? *)' \
  --schedule-expression-timezone UTC \
  --flexible-time-window '{"Mode": "OFF"}' \
  --target '{
    "Arn": "<schedule_trigger 큐 ARN>",
    "RoleArn": "<실행 역할 ARN>",
    "Input": "{\"version\":1,\"kind\":\"trigger\",\"tick_at\":\"<aws.scheduler.scheduled-time>\",\"buckets\":1}",
    "RetryPolicy": {"MaximumEventAgeInSeconds": 300, "MaximumRetryAttempts": 3}
  }'
```

## 버킷 수 바꾸기

입력의 `buckets` 만 고친다(`aws scheduler update-schedule`, 나머지 칸도 같이 다시 준다). 코드와 DB 는 버킷 수를
모르므로 배포 없이 다음 회차부터 바뀐다. 매장은 `abs(hashtext(id::text)::bigint) % buckets = k` 로 나뉜다.

## 앱 안 틱 끄기

이 스케줄을 켠 뒤에만 앱의 `TEMPIO_EMBEDDED_TICK_SCHEDULER=false` 로 앱 안 틱을 끈다. 둘이 같이 돌면 같은 경계에
신호가 두 통 들어가지만, 버킷 계산이 같은 틱의 명령을 다시 만들지 않아 명령은 하나다. 반대로 둘 다 꺼지면
시간표 명령이 하나도 안 나간다.

## 함께 둘 것

1분 와치독 신호 스케줄은 와치독 워커가 더한다. 같은 모양으로 이 문서에 적는다.
