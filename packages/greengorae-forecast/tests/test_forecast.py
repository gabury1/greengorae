import copy
import json
from pathlib import Path

import numpy as np
import pytest

from greengorae_forecast import ForecastInputError, ForecastPredictor

CASES = json.loads((Path(__file__).parent / "fixtures/replay.json").read_text())


@pytest.fixture(scope="module", params=["store_a", "center"])
def predictor(request):
    return ForecastPredictor(request.param)


def test_saved_reference_predictions(predictor):
    for case in CASES:
        if case["site"] != predictor.site:
            continue
        result = predictor.predict(case["request"])
        assert result["model_id"] == "M-322100-2212-5.25"
        assert result["sensor_ids"] == case["request"]["sensor_ids"]
        assert result["horizons_minutes"] == [5, 10, 15, 20, 25, 30]
        np.testing.assert_allclose(result["raw_temperature_c"], case["expected_raw"], atol=3e-5, rtol=0)
        np.testing.assert_allclose(result["temperature_c"], case["expected_temperature"], atol=2e-4, rtol=0)
        expected_times = case["request"]["origin_unix_s"] + np.arange(1, 7)*300
        np.testing.assert_array_equal(result["target_unix_s"], expected_times)


@pytest.mark.parametrize("change", ["sensor_order", "future_history", "stale_history", "future_weather", "stale_weather", "missing_weather", "nan", "shape"])
def test_invalid_inputs_are_rejected(predictor, change):
    request = copy.deepcopy(next(c["request"] for c in CASES if c["site"] == predictor.site))
    if change == "sensor_order": request["sensor_ids"].reverse()
    elif change == "future_history": request["history_time"][-1][0] = request["origin_unix_s"] + 1
    elif change == "stale_history": request["history_time"][-1][0] = request["origin_unix_s"] - 601
    elif change == "future_weather": request["weather_time"] = request["origin_unix_s"] + 1
    elif change == "stale_weather": request["weather_time"] = request["origin_unix_s"] - 601
    elif change == "missing_weather": del request["outdoor"]
    elif change == "nan": request["history"][0][0] = float("nan")
    elif change == "shape": request["history"].pop()
    with pytest.raises(ForecastInputError):
        predictor.predict(request)


def test_unknown_site_is_rejected():
    with pytest.raises(ForecastInputError):
        ForecastPredictor("new-store")
