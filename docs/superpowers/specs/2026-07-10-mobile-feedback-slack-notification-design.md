# 모바일 피드백 Slack 알림 — 설계 스펙

- 날짜: 2026-07-10
- 범위: tempio-server 모바일 피드백 저장 후 Slack 운영 알림
- 알림 대상: Slack `#9-서비스-알림`

## 배경

모바일 앱의 `더워요`, `추워요`, `자동제어 중지` 요청은 이미 `POST /api/v1/mobile/feedback`을 통해 `comfort_feedback`에 매장·회원 범위로 각각 저장된다. 현재는 저장 직후 `mobile_feedback` audit 로그만 남고 운영 Slack 알림은 없다.

과거 `greengorae/landing`은 Incoming Webhook과 기존 Slack bot의 `chat.postMessage` 경로를 모두 지원하며, bot token 경로로 실제 채널 수신을 검증했다. 이번 기능은 새 Slack 앱이나 새 Webhook을 만들지 않고 그 기존 bot을 재사용한다.

## 확정 요구사항

| 항목 | 결정 |
|---|---|
| Slack 발송 주체 | 기존 landing Slack bot 재사용 |
| 대상 채널 | `#9-서비스-알림` |
| 전송 API | Slack Web API `chat.postMessage` |
| 중복 정책 | 버튼 입력마다 알림 1건, 합치거나 제한하지 않음 |
| 실행 방식 | 피드백 저장 성공 후 FastAPI background task |
| 장애 격리 | Slack 실패가 피드백 저장·API 성공 응답·자동제어에 영향 없음 |
| DB 변경 | 없음 |
| 앱 요청 변경 | 없음 (`hot`, `cold`, `pause` 유지) |

## 보안 전제

- 대화에 노출된 기존 bot token은 사용하지 않고 Slack 앱 소유자가 회전한다.
- 회전된 token은 GitHub production environment secret `TEMPIO_SLACK_BOT_TOKEN`으로만 저장한다.
- 대상 채널의 실제 Slack channel ID는 `TEMPIO_SLACK_FEEDBACK_CHANNEL_ID`로 저장한다. 코드와 설정에는 `#9-서비스-알림`이라는 이름을 식별자로 사용하지 않는다.
- token, Authorization header, Slack 응답 전문은 애플리케이션 로그에 남기지 않는다.
- 기존 bot을 `#9-서비스-알림` 채널에 먼저 초대한다. 별도 `chat:write.public` 권한은 추가하지 않는다.
- 로컬 `.env`, 문서, 테스트 fixture, Git 이력에는 실제 token을 기록하지 않는다.

## 아키텍처

### 기존 저장 경로

```text
mobile_router
  -> CreateMobileFeedbackUsecase
  -> SensorRepository.create_comfort_feedback
  -> comfort_feedback INSERT
  -> API success response
```

기존 저장 경로와 응답 계약은 유지한다.

> **추기(2026-07-22)**: 위 그림의 `SensorRepository.create_comfort_feedback`은 **현재 코드와 다르다.** 그 계약은 `FeedbackRepository.create_comfort_feedback`(구현체 `PostgresFeedbackRepository`)로 옮겨졌고, `CreateMobileFeedbackUsecase`는 이제 그 포트를 주입받는다. INSERT 되는 테이블(`comfort_feedback`)과 응답 계약은 그대로다. **위 그림은 그 시점의 설계 기록이므로 고쳐 쓰지 않고 여기 추기로 남긴다.**

### 추가 알림 경로

```text
피드백 INSERT 성공
  -> immutable 알림 입력 생성
  -> FastAPI BackgroundTasks 등록
  -> NotifyMobileFeedbackUsecase
  -> FeedbackNotifier port
  -> SlackFeedbackNotifier adapter
  -> Slack chat.postMessage
```

HTTP router는 FastAPI background task 등록만 담당한다. Slack 요청 생성·전송·오류 해석은 outbound adapter에 두고, 모바일 피드백 생성 usecase에는 Slack SDK나 HTTP 세부사항을 넣지 않는다.

## 구성요소

### `FeedbackNotification`

백그라운드 작업에 넘길 불변 입력이다.

- `feedback_id`
- `feedback_type`: `TOO_HOT`, `TOO_COLD`, `PAUSE_AUTOMATION`
- `store_id`
- `store_name`
- `member_id`
- `member_display_name`
- `store_role`
- `created_at`

매장명과 요청자 정보는 앱이 보내는 값이 아니라 인증 과정에서 DB로 재검증한 `CurrentSession` 데이터에서 복사한다. background task에는 세션 객체 자체가 아니라 위 값으로 만든 snapshot을 넘긴다.

### `FeedbackNotifier` port

application 계층이 외부 알림 수단에 기대하는 단일 계약이다.

```python
def send(self, notification: FeedbackNotification) -> None: ...
```

### `SlackFeedbackNotifier`

- `httpx.Client`를 주입받을 수 있게 해 네트워크 없이 단위 테스트한다.
- `POST https://slack.com/api/chat.postMessage`를 호출한다.
- `Authorization: Bearer <token>`과 JSON `{channel, text}`를 전송한다.
- 연결·timeout·HTTP 오류와 Slack JSON `ok: false`를 실패로 판정한다.
- timeout은 5초 이하로 제한한다.
- 로그에는 `feedback_id`, `store_id`, Slack 오류 코드만 남기며 token과 응답 전문은 제외한다.

### `DisabledFeedbackNotifier`

token 또는 channel ID가 미설정된 local/test 환경에서는 외부 요청 없이 종료한다. 앱 기동 자체는 막지 않되, production env 동기화 workflow에서는 두 secret을 필수값으로 검증한다.

### `NotifyMobileFeedbackUsecase`

notifier 호출을 감싸고 모든 Slack 전송 예외를 잡아 구조화 오류 로그로 남긴다. 예외를 다시 router로 전달하지 않으므로 background task 실패가 이미 완료된 앱 응답에 영향을 주지 않는다.

## 메시지 계약

각 요청은 별도 메시지로 보낸다.

```text
🔥 고객 피드백 · 더워요
매장: 강남점
요청자: 홍길동 (owner)
요청 시각: 2026-07-10 15:42 KST
매장 ID: 019...
피드백 ID: 019...
```

- `TOO_HOT`: `🔥 고객 피드백 · 더워요`
- `TOO_COLD`: `🥶 고객 피드백 · 추워요`
- `PAUSE_AUTOMATION`: `⏸️ 고객 요청 · 자동제어 중지`
- 표시 시각은 DB가 생성한 `created_at`을 `Asia/Seoul`로 변환한다.
- display name이 비어 있으면 `member_id`를 표시한다.
- store name이 비어 있을 수는 없지만 방어적으로 `store_id`를 대체 표시한다.
- 온도값은 이번 범위에 포함하지 않는다. 현재 API는 클라이언트 센서값을 거부하며, 최신 서버 센서를 추가 조회하면 알림 경로의 결합과 지연이 커지기 때문이다.

## 라우터 동작과 장애 의미

1. 기존 usecase로 피드백을 DB에 저장한다.
2. 반환된 `ComfortFeedback`과 검증된 세션 데이터로 `FeedbackNotification`을 만든다.
3. `BackgroundTasks.add_task()`로 알림 usecase를 등록한다.
4. 기존 `200` response envelope를 그대로 반환한다.

DB 저장이 실패하면 Slack 알림을 등록하지 않는다. DB 저장이 성공한 뒤 프로세스가 즉시 종료되면 background task 알림은 유실될 수 있다. 이번 범위에서는 Slack이 보조 운영 채널이고 DB가 source of truth이므로 이 위험을 수용하며, outbox·worker·재시도 테이블은 추가하지 않는다.

## 설정 및 배포

`Settings`에 다음 값을 추가한다.

```text
TEMPIO_SLACK_BOT_TOKEN
TEMPIO_SLACK_FEEDBACK_CHANNEL_ID
```

`.github/workflows/sync-production-env.yml`은 두 GitHub production secrets를:

1. workflow env로 읽고,
2. required secret 목록에서 검증하고,
3. EC2 `server.env`에 렌더하고,
4. 재기동 후 컨테이너에서 값이 `SET`인지 이름만 확인한다.

검증 로그에는 실제 값을 출력하지 않는다.

## 테스트

### application unit

- 세 피드백 타입이 각각 올바른 제목으로 매핑된다.
- 매장명·요청자·KST 시각·두 ID가 메시지 입력에 포함된다.
- display name이 비어 있을 때 member ID로 대체한다.
- notifier 예외가 usecase 밖으로 전파되지 않고 오류 로그가 남는다.

### adapter unit

- endpoint, Bearer header, channel ID, text payload가 정확하다.
- HTTP timeout/네트워크 오류, non-2xx, `ok: false`를 실패로 처리한다.
- token이 예외 문자열과 로그 payload에 포함되지 않는다.
- disabled notifier는 네트워크를 호출하지 않는다.

### router unit

- DB 저장 성공 후 background task가 1회 실행된다.
- `hot`, `cold`, `pause` 요청마다 각각 알림 1건이 예약된다.
- 기존 성공 response body는 변하지 않는다.
- 저장 실패 시 알림이 예약되지 않는다.

### 검증

- 관련 unit tests
- 전체 `pytest`
- `python -m compileall app`
- 회전된 production secret 설정 후 `#9-서비스-알림` 테스트 메시지 1건 수신 확인
- 실제 모바일 요청 3종을 각각 1회 보내 메시지 3건과 `comfort_feedback` 3건을 대조

## 범위 밖

- 새 Slack 앱 또는 Incoming Webhook 생성
- 알림 재시도·outbox·별도 worker
- 같은 매장 반복 요청의 집계·rate limit
- 최신 실내온도 조회
- Slack 메시지 수정·삭제·스레드 묶기
- Slack 실패 상태를 `comfort_feedback`에 기록
