"""Run from the repository root with an installed greengorae-forecast package."""
import asyncio
import json
import logging
from pathlib import Path

import torch

from greengorae_forecast import ForecastPredictor

logger = logging.getLogger(__name__)


async def run_shadow(predictor, request):
    try:
        result = await asyncio.to_thread(predictor.predict, request)
    except Exception as exc:
        # An optional prediction must not abort the existing rule-based schedule.
        logger.warning("forecast_shadow_skipped site=%s reason=%s", predictor.site, str(exc))
        return None
    logger.info("forecast_shadow_result %s", json.dumps(result, ensure_ascii=False, allow_nan=False))
    return result


async def demo():
    torch.set_num_threads(1)
    logging.basicConfig(level=logging.INFO)
    for site in ["store_a", "center"]:
        predictor = ForecastPredictor(site)
        request = json.loads((Path(__file__).parent/f"{site}.json").read_text())
        await run_shadow(predictor, request)


if __name__ == "__main__":
    asyncio.run(demo())
