"""스케줄러 · 예측 모델 시험 끼움 — 자동 큐에 넣기 전에 매장마다 온도 예측 모델을 한 번 돌리고 「돌았다」만 남긴다.

예측 결과는 판정에도 발송에도 쓰지 않는다. 운영 스케줄러 안에서 모델이 실제로 뜨고 도는지, 한 번에
얼마나 걸리는지만 관측 로그로 본다. 입력은 진짜 매장 데이터가 아니라 예측 패키지의 예제 입력을 지금
시각으로 옮긴 것이고, 매장 id 로 매장 A · 센터 모델을 번갈아 고른다. 모델이 터져도 큐 넣기는 그대로 한다.

켜고 끄기는 환경 변수 `TEMPIO_SCHEDULER_FORECAST` 하나다(참이면 감싼다, 기본 끔). `Settings` 에 넣지
않았다 — 떼어 낼 때 이 파일 · `build.py` 의 두 줄 · Dockerfile 의 설치 줄만 지우면 되게 한다.
꺼져 있으면 torch · `greengorae_forecast` 는 import 되지 않는다(모델을 처음 로드할 때 늦게 부른다).
"""

import asyncio
import json
import logging
import os
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Protocol
from uuid import UUID

from app.common.clock import utc_now
from app.core.ports.contracts.control_job import ScheduledControlJob
from app.core.ports.contracts.queue_job import QueueJob
from app.core.ports.external.job_queue import JobQueue
from app.core.ports.repositories.device_command_repository import DeviceCommandRepository

logger = logging.getLogger(__name__)

FLAG_ENV = "TEMPIO_SCHEDULER_FORECAST"

# 외기 대체값(°C). 외기 수집 어댑터가 없어 이 시험 끼움이 정해 넣는 값이다 — 예측값을 믿을 근거가 아니다.
SCHEDULER_FORECAST_STAND_IN_OUTDOOR_C = 25.0

# 매장 id 를 2 로 나눈 나머지로 고른다. 예측 패키지의 모델 이름이지 매장이 아니다.
SITES = ("store_a", "center")

EXAMPLES_DIR = Path(__file__).resolve().parents[3] / "packages" / "greengorae-forecast" / "examples"


def forecast_enabled() -> bool:
    """`TEMPIO_SCHEDULER_FORECAST` 가 참(`1` · `true` · `yes` · `on`)인가. 없거나 다른 값이면 끔이다."""
    return os.environ.get(FLAG_ENV, "").strip().lower() in {"1", "true", "yes", "on"}


def wrap_auto_queue(job_queue: JobQueue, device_command_repo: DeviceCommandRepository) -> JobQueue:
    """플래그가 켜져 있으면 자동 큐를 감싼 큐로 돌려준다. 꺼져 있으면 받은 큐 그대로다."""
    if not forecast_enabled():
        return job_queue
    return ForecastingJobQueue(job_queue, device_command_repo, ForecastModel())


class _Model(Protocol):
    def site_for(self, store_id: UUID) -> str: ...

    def predict(self, store_id: UUID, now: datetime) -> dict[str, Any]: ...


class ForecastModel:
    """예측 패키지의 `ForecastPredictor` 두 벌(매장 A · 센터)을 쥔다. 처음 `predict` 할 때 한 번만 로드한다.

    로드가 실패하면 쥐지 않고 예외를 올린다 — 다음 부름에서 다시 로드한다.
    """

    def __init__(self, examples_dir: Path = EXAMPLES_DIR) -> None:
        self.examples_dir = examples_dir
        self.loaded: dict[str, tuple[Any, dict[str, Any]]] | None = None
        self.lock = threading.Lock()

    def site_for(self, store_id: UUID) -> str:
        """매장 id 로 모델(site)을 고른다."""
        return SITES[store_id.int % len(SITES)]

    def predict(self, store_id: UUID, now: datetime) -> dict[str, Any]:
        """그 매장 몫의 모델을 예제 입력으로 한 번 돌린다. 입력 시각은 `now` 로 옮긴다.

        Raises:
            로드 · 입력 검사 · 예측이 실패하면 그 예외.
        """
        site = self.site_for(store_id)
        predictor, example = self.load()[site]
        return predictor.predict(shift_example(example, now.timestamp()))

    def load(self) -> dict[str, tuple[Any, dict[str, Any]]]:
        """두 모델과 예제 입력을 처음 한 번만 올린다."""
        with self.lock:
            if self.loaded is None:
                import torch
                from greengorae_forecast import ForecastPredictor

                torch.set_num_threads(1)
                self.loaded = {
                    site: (
                        ForecastPredictor(site),
                        json.loads((self.examples_dir / f"{site}.json").read_text()),
                    )
                    for site in SITES
                }
            return self.loaded


def shift_example(example: dict[str, Any], origin: float) -> dict[str, Any]:
    """예제 입력을 `origin` 시각의 입력으로 옮긴다.

    예제의 `history_time` 은 예제 origin 기준 절대 시각이라, 같은 차이만큼 밀어 origin 과의 간격을
    그대로 둔다(패키지 검사 — history 가 grid 보다 미래가 아니고 600초 안 — 를 그대로 통과한다).
    외기는 관측 시각을 origin 으로, 값을 대체값으로 채운다.
    """
    shift = origin - float(example["origin_unix_s"])
    return {
        **example,
        "origin_unix_s": origin,
        "history_time": [[t + shift for t in row] for row in example["history_time"]],
        "outdoor": SCHEDULER_FORECAST_STAND_IN_OUTDOOR_C,
        "weather_time": origin,
    }


class ForecastingJobQueue(JobQueue):
    """자동 큐를 한 겹 감싼다. 자동 명령 묶음이면 그 매장들에 모델을 한 번씩 돌린 뒤 안쪽 큐에 넣는다.

    매장은 `command_ids` 를 장부에서 한 번에 읽어 모은다. 장부 조회나 모델이 실패해도 로그만 남기고
    넣기는 그대로 한다. 걸린 시간은 모델 한 번이고, 프로세스의 첫 부름은 로드 시간까지 든다.
    """

    def __init__(
        self,
        inner: JobQueue,
        device_command_repo: DeviceCommandRepository,
        model: _Model,
        *,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self.inner = inner
        self.device_command_repo = device_command_repo
        self.model = model
        self.clock = clock

    async def enqueue(self, job: QueueJob) -> None:
        """자동 명령 묶음이면 예측을 먼저 돌리고, 어느 작업이든 안쪽 큐에 넣는다.

        Raises:
            안쪽 큐가 던진 예외만 올린다.
        """
        if isinstance(job, ScheduledControlJob):
            await self._forecast(job)
        await self.inner.enqueue(job)

    async def _forecast(self, job: ScheduledControlJob) -> None:
        where = {"tick_at": job.tick_at.isoformat(), "k": job.k, "part": job.part}
        try:
            commands = self.device_command_repo.find_many(job.command_ids)
        except Exception:
            self._observe_failure("find_commands", **where)
            return
        store_ids = list(dict.fromkeys(c.store_id for c in commands if c.store_id is not None))
        now = self.clock()
        for store_id in store_ids:
            site = self.model.site_for(store_id)
            started = time.perf_counter()
            try:
                await asyncio.to_thread(self.model.predict, store_id, now)
            except Exception:
                self._observe_failure("predict", store_id=str(store_id), site=site, **where)
                continue
            elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
            logger.info(
                "스케줄러 예측 모델이 한 매장 몫을 돌았다",
                extra={
                    "_obs": {
                        "event": "scheduler_forecast_ran",
                        "log_group": "control",
                        "payload": {
                            "store_id": str(store_id),
                            "site": site,
                            "elapsed_ms": elapsed_ms,
                            **where,
                        },
                    }
                },
            )

    @staticmethod
    def _observe_failure(phase: str, **payload) -> None:
        logger.exception(
            "스케줄러 예측 모델이 실패했다 — 큐 넣기는 그대로 한다",
            extra={
                "_obs": {
                    "event": "scheduler_forecast_failed",
                    "log_group": "control",
                    "payload": {"phase": phase, **payload},
                }
            },
        )
