# Mobile Feedback Slack Notification Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Persist mobile comfort feedback exactly as today, then independently post one Slack message per request to `#9-서비스-알림` without allowing Slack failures to affect the mobile API.

**Architecture:** Keep `CreateMobileFeedbackUsecase` and `comfort_feedback` unchanged. The router snapshots verified session data after the insert and schedules `NotifyMobileFeedbackUsecase` with FastAPI `BackgroundTasks`; that usecase calls a hexagonal `FeedbackNotifier` port backed by an `httpx` Slack adapter or a disabled no-op adapter when configuration is absent.

**Tech Stack:** Python 3.12, FastAPI/Starlette BackgroundTasks, httpx, Pydantic Settings, pytest, GitHub Actions, Slack Web API `chat.postMessage`.

---

## File structure

- Create `app/core/ports/feedback_notifier.py`: immutable notification payload and notifier contract.
- Create `app/core/adapters/outbound/slack_feedback_notifier.py`: Slack message formatting, sanitized Slack error, and HTTP transport; contains no application orchestration.
- Create `app/core/application/mobile/notify_mobile_feedback_usecase.py`: verified-session snapshot creation and failure isolation.
- Create `tests/unit/test_notify_mobile_feedback.py`: snapshot and failure-isolation tests.
- Create `tests/unit/test_slack_feedback_notifier.py`: payload, disabled path, and sanitized error tests.
- Modify `app/core/adapters/inbound/mobile_router.py`: schedule the notification only after persistence succeeds.
- Modify `tests/unit/test_mobile_feedback_router.py`: prove the background task runs once while the response contract stays unchanged.
- Modify `app/common/config.py`, `app/common/container.py`, `app/common/dependencies.py`, package `__init__.py` files: configuration and dependency wiring.
- Modify `.github/workflows/sync-production-env.yml`: propagate and verify the two existing GitHub production secrets without printing values.

### Task 1: Define the notification contract and application behavior

**Files:**
- Create: `tests/unit/test_notify_mobile_feedback.py`
- Create: `app/core/ports/feedback_notifier.py`
- Create: `app/core/application/mobile/notify_mobile_feedback_usecase.py`
- Modify: `app/core/application/mobile/__init__.py`
- Modify: `app/core/application/__init__.py`

- [ ] **Step 1: Write the failing application tests**

Create tests with a recording notifier and a failing notifier:

```python
from datetime import datetime, timezone
from uuid import UUID

from app.core.application.auth import CurrentSession
from app.core.application.mobile import NotifyMobileFeedbackUsecase
from app.core.domain.models import ComfortFeedback


class RecordingNotifier:
    def __init__(self):
        self.notifications = []

    def send(self, notification):
        self.notifications.append(notification)


class FailingNotifier:
    def send(self, notification):
        raise RuntimeError("secret-bearing transport failure must be isolated")


def feedback(feedback_type="TOO_HOT"):
    return ComfortFeedback(
        id=UUID("018ff6f2-7b4a-7000-8d84-54c93f5b8a66"),
        store_id=UUID("018ff6f2-7b4a-7000-8d84-54c93f5b8a68"),
        member_id=UUID("018ff6f2-7b4a-7000-8d84-54c93f5b8a67"),
        feedback_type=feedback_type,
        created_at=datetime(2026, 7, 10, 6, 42, tzinfo=timezone.utc),
    )


def test_snapshot_copies_verified_store_and_member_context():
    notifier = RecordingNotifier()
    usecase = NotifyMobileFeedbackUsecase(notifier)
    session = CurrentSession(
        member_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a67",
        store_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a68",
        store_role="owner",
        auth_me_data={
            "store": {"name": "강남점"},
            "member": {"display_name": "홍길동"},
        },
    )

    notification = usecase.snapshot(session, feedback())

    assert notification.store_name == "강남점"
    assert notification.member_display_name == "홍길동"
    assert notification.store_role == "owner"


def test_snapshot_falls_back_to_ids_when_names_are_blank():
    usecase = NotifyMobileFeedbackUsecase(RecordingNotifier())
    session = CurrentSession(
        member_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a67",
        store_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a68",
        store_role="staff",
        auth_me_data={"store": {"name": " "}, "member": {"display_name": ""}},
    )

    notification = usecase.snapshot(session, feedback())

    assert notification.store_name == session.store_id
    assert notification.member_display_name == session.member_id


def test_execute_isolates_notifier_failures(caplog):
    usecase = NotifyMobileFeedbackUsecase(FailingNotifier())
    notification = usecase.snapshot(
        CurrentSession("member-id", "store-id", "owner"),
        feedback(),
    )

    usecase.execute(notification)

    assert "Slack 모바일 피드백 알림 실패" in caplog.text
    assert "secret-bearing" not in caplog.text
```

- [ ] **Step 2: Run the tests and verify RED**

Run:

```bash
uv run pytest tests/unit/test_notify_mobile_feedback.py -q
```

Expected: collection fails because `NotifyMobileFeedbackUsecase` and `FeedbackNotification` do not exist.

- [ ] **Step 3: Add the port and minimal usecase**

Implement an immutable `FeedbackNotification`, `FeedbackNotifier` protocol, and a usecase with `snapshot()` plus exception-isolating `execute()`:

```python
@dataclass(frozen=True)
class FeedbackNotification:
    feedback_id: str
    feedback_type: str
    store_id: str
    store_name: str
    member_id: str
    member_display_name: str
    store_role: str
    created_at: datetime


class FeedbackNotifier(Protocol):
    def send(self, notification: FeedbackNotification) -> None: ...
```

`snapshot()` reads `session["store"]["name"]` and `session["member"]["display_name"]`, strips them, and falls back to IDs. `execute()` catches every exception, logs only `feedback_id`, `store_id`, and `type(exc).__name__`, and never logs exception text or traceback.

- [ ] **Step 4: Run the tests and verify GREEN**

Run:

```bash
uv run pytest tests/unit/test_notify_mobile_feedback.py -q
```

Expected: all tests pass.

### Task 2: Implement and test the Slack outbound adapter

**Files:**
- Create: `tests/unit/test_slack_feedback_notifier.py`
- Create: `app/core/adapters/outbound/slack_feedback_notifier.py`

- [ ] **Step 1: Write failing adapter tests**

Use `httpx.MockTransport` to assert:

```python
def test_slack_notifier_posts_hot_feedback_with_kst_timestamp():
    requests = []

    def handler(request: httpx.Request):
        requests.append(request)
        return httpx.Response(200, json={"ok": True, "ts": "1.2"})

    notifier = SlackFeedbackNotifier(
        token="test-bot-token",
        channel_id="C0BC35SMA4E",
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )

    notifier.send(notification("TOO_HOT"))

    payload = json.loads(requests[0].content)
    assert requests[0].url == "https://slack.com/api/chat.postMessage"
    assert requests[0].headers["authorization"] == "Bearer test-bot-token"
    assert payload["channel"] == "C0BC35SMA4E"
    assert "🔥 고객 피드백 · 더워요" in payload["text"]
    assert "2026-07-10 15:42 KST" in payload["text"]
```

Add parameterized assertions for `TOO_COLD` and `PAUSE_AUTOMATION`, a test that `DisabledFeedbackNotifier` makes no request, and error tests for timeout, non-2xx, invalid JSON, and Slack `{ok:false,error:"not_in_channel"}`. Assert each raised `SlackFeedbackNotificationError.code` is sanitized and never contains the token.

- [ ] **Step 2: Run the tests and verify RED**

Run:

```bash
uv run pytest tests/unit/test_slack_feedback_notifier.py -q
```

Expected: collection fails because the Slack adapter module does not exist.

- [ ] **Step 3: Add the minimal adapter**

Implement:

```python
SLACK_POST_MESSAGE_URL = "https://slack.com/api/chat.postMessage"
SEOUL = ZoneInfo("Asia/Seoul")

FEEDBACK_TITLES = {
    "TOO_HOT": "🔥 고객 피드백 · 더워요",
    "TOO_COLD": "🥶 고객 피드백 · 추워요",
    "PAUSE_AUTOMATION": "⏸️ 고객 요청 · 자동제어 중지",
}
```

`SlackFeedbackNotifier.send()` posts `{channel, text}` with a 5-second `httpx.Client` timeout. Convert transport failures into codes `timeout`, `network_error`, `http_<status>`, `invalid_json`, or Slack's short `error` field; raise them using `from None`. `DisabledFeedbackNotifier.send()` returns without I/O.

- [ ] **Step 4: Run the tests and verify GREEN**

Run:

```bash
uv run pytest tests/unit/test_slack_feedback_notifier.py -q
```

Expected: all adapter tests pass.

### Task 3: Schedule one background notification per successful mobile request

**Files:**
- Modify: `tests/unit/test_mobile_feedback_router.py`
- Modify: `app/core/adapters/inbound/mobile_router.py`
- Modify: `app/common/dependencies.py`

- [ ] **Step 1: Extend the router test and verify RED**

Add a fake notify usecase implementing `snapshot()` and `execute()`, override `get_notify_mobile_feedback_usecase`, and assert after the TestClient request:

```python
assert len(notify_usecase.snapshots) == 1
assert len(notify_usecase.executions) == 1
assert notify_usecase.executions[0].feedback_type == "TOO_HOT"
```

Keep the existing exact response-body assertion. Add a failing create usecase test and assert notification methods are never called when persistence raises.

Run:

```bash
uv run pytest tests/unit/test_mobile_feedback_router.py -q
```

Expected: dependency import or call-count assertion fails because the notification dependency is not wired.

- [ ] **Step 2: Wire FastAPI BackgroundTasks**

Update the endpoint shape:

```python
def create_mobile_feedback(
    request: FeedbackRequest,
    background_tasks: BackgroundTasks,
    session: CurrentSession = Depends(get_current_session),
    usecase: CreateMobileFeedbackUsecase = Depends(get_create_mobile_feedback_usecase),
    notify_usecase: NotifyMobileFeedbackUsecase = Depends(get_notify_mobile_feedback_usecase),
):
    feedback = usecase.execute(session, request)
    notification = notify_usecase.snapshot(session, feedback)
    background_tasks.add_task(notify_usecase.execute, notification)
    return success(...)
```

Add the typed dependency provider returning `container.notify_mobile_feedback_usecase`.

- [ ] **Step 3: Run router and existing feedback tests**

Run:

```bash
uv run pytest tests/unit/test_mobile_feedback_router.py tests/unit/test_mobile_feedback.py -q
```

Expected: all tests pass and the response contract is unchanged.

### Task 4: Wire settings, container, and production secret propagation

**Files:**
- Modify: `app/common/config.py`
- Modify: `app/common/container.py`
- Modify: `.github/workflows/sync-production-env.yml`
- Create: `tests/unit/test_slack_feedback_config.py`

- [ ] **Step 1: Write failing configuration tests**

```python
def test_slack_settings_use_tempio_prefixed_environment(monkeypatch):
    monkeypatch.setenv("TEMPIO_SLACK_BOT_TOKEN", "bot-token")
    monkeypatch.setenv("TEMPIO_SLACK_FEEDBACK_CHANNEL_ID", "C0BC35SMA4E")

    settings = Settings(_env_file=None)

    assert settings.slack_bot_token == "bot-token"
    assert settings.slack_feedback_channel_id == "C0BC35SMA4E"


def test_notifier_builder_disables_incomplete_configuration():
    notifier = _build_feedback_notifier(Settings(_env_file=None))

    assert isinstance(notifier, DisabledFeedbackNotifier)


def test_notifier_builder_enables_complete_configuration():
    notifier = _build_feedback_notifier(
        Settings(
            slack_bot_token="bot-token",
            slack_feedback_channel_id="C0BC35SMA4E",
            _env_file=None,
        )
    )

    assert isinstance(notifier, SlackFeedbackNotifier)
```

Run `uv run pytest tests/unit/test_slack_feedback_config.py -q`; expect an attribute failure.

- [ ] **Step 2: Add settings and container selection**

Add empty-string settings:

```python
slack_bot_token: str = ""
slack_feedback_channel_id: str = ""
```

Add a pure `_build_feedback_notifier(settings)` helper in `container.py`; construct `SlackFeedbackNotifier` only when both stripped settings are present, otherwise construct `DisabledFeedbackNotifier`. Call the helper from `build_app_container`, build `NotifyMobileFeedbackUsecase`, add it to `AppContainer`, and expose it through dependencies.

- [ ] **Step 3: Propagate the production secrets**

In `.github/workflows/sync-production-env.yml`, add both secret names to the job env, `required`, `values`, and post-restart verification loop:

```yaml
TEMPIO_SLACK_BOT_TOKEN: ${{ secrets.TEMPIO_SLACK_BOT_TOKEN }}
TEMPIO_SLACK_FEEDBACK_CHANNEL_ID: ${{ secrets.TEMPIO_SLACK_FEEDBACK_CHANNEL_ID }}
```

The verification loop prints only `KEY=SET` or `KEY=EMPTY`.

- [ ] **Step 4: Run focused tests and static checks**

```bash
uv run pytest tests/unit/test_slack_feedback_config.py tests/unit/test_notify_mobile_feedback.py tests/unit/test_slack_feedback_notifier.py tests/unit/test_mobile_feedback_router.py -q
uv run python -m compileall -q app
git diff --check
```

Expected: all commands succeed without warnings.

### Task 5: Full regression and authorized live local Slack verification

**Files:**
- No tracked file changes.

- [ ] **Step 1: Run the full test suite**

```bash
uv run pytest -q
```

Expected: all tests pass.

- [ ] **Step 2: Verify no secret entered tracked files**

```bash
if git grep -qE 'xoxb-[0-9A-Za-z-]{30,}'; then exit 1; fi
```

Expected: exit 0. Placeholder `xoxb-your-bot-token` is not matched.

- [ ] **Step 3: Run the local HTTP-to-real-Slack smoke**

Source `/Users/junhyeong/Documents/greengorae/landing/.env.local` only in the process environment, set `TEMPIO_SLACK_FEEDBACK_CHANNEL_ID=C0BC35SMA4E`, and create a temporary FastAPI TestClient with:

- the real `mobile_router`,
- a fake persistence usecase returning `ComfortFeedback`,
- a verified `CurrentSession` labelled `로컬 검증 매장` / `Codex 테스트`,
- the real `NotifyMobileFeedbackUsecase(SlackFeedbackNotifier(...))`.

POST `hot`, `cold`, and `pause`. Assert three unchanged HTTP 200 responses and no notifier exception. This intentionally sends three clearly labelled test messages to `#9-서비스-알림`, as authorized by the user's local-verification request.

- [ ] **Step 4: Report evidence without exposing secrets**

Report focused/full test counts, HTTP statuses for all three requests, Slack API acceptance, destination channel, and remaining limitation: the local smoke fakes only the already-tested DB insert while exercising the real router/background/notifier/Slack path.
