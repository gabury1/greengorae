# EventBridge 스케줄 — 계산 시작 신호와 와치독 점검을 SQS 에 넣는다

EventBridge Scheduler 스케줄 둘이다.

| 스케줄 | 넣는 것 | 받는 워커 |
|---|---|---|
| `greengorae-schedule-trigger` | 5분마다 계산 시작 신호(`trigger`) 한 통 → `schedule_trigger` 큐 | 스케줄러 워커(`app.entrypoints.scheduler`)가 버킷 작업 `buckets` 개로 펼치고, 버킷마다 명령을 기록해 자동 명령 큐에 넣는다 |
| `greengorae-watchdog-check` | 1분마다 점검(`watchdog`) 한 통 → `watchdog_check` 큐 | 와치독 워커(`app.entrypoints.watchdog`)가 기록만 되고 안 나간 명령을 수동 명령 큐에 다시 넣는다 |

보내는 것은 둘 다 제어 워커다. 로컬 · 개발은 이 스케줄이 없다. 앱 안 틱(`TEMPIO_EMBEDDED_TICK_SCHEDULER`, 기본
켜짐)이 같은 신호와 점검을 넣는다.

## 계산 시작 신호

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

버킷 수는 입력의 `buckets` 만 고친다(`aws scheduler update-schedule`, 나머지 칸도 같이 다시 준다). 코드와 DB 는
버킷 수를 모르므로 배포 없이 다음 회차부터 바뀐다. 매장은 `abs(hashtext(id::text)::bigint) % buckets = k` 로 나뉜다.

## 와치독 점검

| 칸 | 값 | 왜 |
|---|---|---|
| 이름 | `greengorae-watchdog-check` | 큐 이름과 같게 둔다 |
| 식 | `cron(* * * * ? *)` · 시간대 `UTC` | 앱 안 와치독 틱과 같은 1분 경계에 선다. 점검은 거르는 키가 아니라 기준 시각이라 `rate(1 minute)` 여도 동작은 같다 |
| 유연한 시간 창 | `OFF` | |
| 대상 | `watchdog_check` 큐(SQS) ARN | |
| 입력 | 아래 JSON | `at` 이 점검 기준 시각이다. 와치독은 `at` 보다 60초 먼저, 명령 유효 시간 안에 기록된 PENDING 을 고른다 |
| 재시도 | 이벤트 최대 나이 120초 · 최대 3번 | 두 주기(120초)를 넘은 점검은 와치독이 어차피 건너뛴다(`watchdog_job_stale`) |
| 실행 역할 | `sqs:SendMessage` 를 그 큐 하나에만 | |

```json
{"version": 1, "kind": "watchdog", "at": "<aws.scheduler.scheduled-time>"}
```

```bash
aws scheduler create-schedule \
  --name greengorae-watchdog-check \
  --schedule-expression 'cron(* * * * ? *)' \
  --schedule-expression-timezone UTC \
  --flexible-time-window '{"Mode": "OFF"}' \
  --target '{
    "Arn": "<watchdog_check 큐 ARN>",
    "RoleArn": "<실행 역할 ARN>",
    "Input": "{\"version\":1,\"kind\":\"watchdog\",\"at\":\"<aws.scheduler.scheduled-time>\"}",
    "RetryPolicy": {"MaximumEventAgeInSeconds": 120, "MaximumRetryAttempts": 3}
  }'
```

## 앱 안 틱 끄기

두 스케줄을 다 켠 뒤에만 앱의 `TEMPIO_EMBEDDED_TICK_SCHEDULER=false` 로 앱 안 틱(존 시간표 · 와치독)을 끈다.

| 상태 | 무슨 일이 생기나 |
|---|---|
| 스케줄과 앱 안 틱이 같이 돈다 | 같은 경계에 신호 · 점검이 두 통씩 들어간다. 버킷 계산은 같은 틱의 명령을 다시 만들지 않고, 같은 명령이 두 번 다시 들어가도 제어 워커는 PENDING 일 때만 보내 명령은 한 번 나간다 |
| 둘 다 꺼졌다 | 시간표 명령이 하나도 안 나가고, 큐에 못 넣은 명령을 메우는 것도 멈춘다 |
