import copy
import json
from pathlib import Path
import shutil
import subprocess
import sys

import numpy as np
import pytest

from greengorae_forecast import ForecastInputError, ForecastPredictor, build_input, encode_commands


def records(site="store_a"):
    nodes = ["store_a.hall", "store_a.kitchen"] if site == "store_a" else [f"center.s{k}" for k in range(1, 5)]
    origin = 1_700_000_000.
    observations = {node: [{"at_unix_s": origin+(k-12)*300-60, "temperature_c": 23+j+k*.01,
                           "board_id": f"board-{j}", "period_id": "period"} for k in range(13)] for j, node in enumerate(nodes)}
    commands = [{"sensor_id": node, "period_id": "period", "at_unix_s": origin-5000-j,
                 "power": 1, "temp": 24, "mode": 1, "fan": 2} for j, node in enumerate(nodes)]
    commands.append({"sensor_id": nodes[0], "period_id": "period", "at_unix_s": origin, "temp": 22})
    return dict(site=site, origin_unix_s=origin, observations=observations, commands=commands,
                weather={"at_unix_s": origin-60, "temperature_c": 18})


@pytest.mark.parametrize("site", ["store_a", "center"])
def test_raw_records_current_request_and_feature_clock(site):
    source = records(site)
    request = build_input(**source)
    assert np.asarray(request["history"]).shape == (13, len(request["sensor_ids"]))
    assert request["u_prev"][0][1] == 0
    assert request["u_new"][0][1] == pytest.approx(-.2)
    assert request["command_history"][-1][0][1] == 0
    assert request["u_new"][0][13] == 0
    result = ForecastPredictor(site).predict(request)
    assert result["mode"] == "shadow"
    assert len(result["temperature_c"]) == 6
    assert list(result["temperature_30min_c"]) == request["sensor_ids"]


def test_future_records_do_not_change_origin_input():
    source = records()
    expected = build_input(**source)
    source["observations"]["store_a.hall"].append({"at_unix_s": source["origin_unix_s"]+1,
        "temperature_c": 1000, "board_id": "changed", "period_id": "other"})
    source["commands"].append({"sensor_id": "store_a.hall", "period_id": "period",
        "at_unix_s": source["origin_unix_s"]+1, "temp": 99})
    assert build_input(**source) == expected


@pytest.mark.parametrize("change", ["board", "period", "missing_sensor", "missing_weather", "duplicate", "simultaneous"])
def test_raw_record_boundaries_are_rejected(change):
    source = records()
    if change == "board": source["observations"]["store_a.hall"][-1]["board_id"] = "new"
    elif change == "period": source["observations"]["store_a.hall"][-1]["period_id"] = "new"
    elif change == "missing_sensor": del source["observations"]["store_a.kitchen"]
    elif change == "missing_weather": source["weather"] = None
    elif change == "duplicate": source["observations"]["store_a.hall"].append(source["observations"]["store_a.hall"][-1])
    elif change == "simultaneous": source["commands"].append(copy.deepcopy(source["commands"][-1]))
    with pytest.raises(ForecastInputError):
        build_input(**source)


def test_unknown_commands_stay_unknown_and_encoder_matches_contract():
    source = records()
    source["commands"] = []
    request = build_input(**source)
    assert not np.asarray(request["command_history"]).any()
    assert not np.asarray(request["u_new"]).any()
    x = encode_commands([[1, 26, 4, 3], [np.nan]*4], [[940]*4, [np.nan]*4], 1000)
    np.testing.assert_array_equal(x[0, :12], np.array([1, .2, 1, 1, 0, 1, 1, 0, 0, 0, 1, 1], np.float32))
    np.testing.assert_allclose(x[0, 12:], np.log(2)/np.log(1441), atol=1e-7)
    assert not x[1].any()


def test_corrupted_checkpoint_rejected_before_loading(tmp_path):
    import greengorae_forecast
    artifact = Path(greengorae_forecast.__file__).parent/"artifacts"
    shutil.copytree(artifact, tmp_path/"artifacts")
    checkpoint = tmp_path/"artifacts/store_a/seed-11.pt"
    content = bytearray(checkpoint.read_bytes())
    content[-1] ^= 1
    checkpoint.write_bytes(content)
    with pytest.raises(ValueError, match="checksum"):
        ForecastPredictor("store_a", artifacts_dir=tmp_path/"artifacts")


def test_predict_is_repeatable_and_does_not_mutate_input():
    request = build_input(**records())
    before = copy.deepcopy(request)
    predictor = ForecastPredictor("store_a")
    first = predictor.predict(request)
    assert predictor.predict(request) == first
    assert request == before


def test_cli_json_and_error_exit(tmp_path):
    request = build_input(**records())
    path = tmp_path/"request.json"
    path.write_text(json.dumps(request))
    run = subprocess.run([sys.executable, "-m", "greengorae_forecast", str(path)], capture_output=True, text=True)
    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout)["temperature_30min_c"]
    request.pop("outdoor")
    path.write_text(json.dumps(request))
    run = subprocess.run([sys.executable, "-m", "greengorae_forecast", str(path)], capture_output=True, text=True)
    assert run.returncode == 2 and json.loads(run.stderr)["status"] == "skipped"


def test_inconsistent_repeated_raw_observation_rejected():
    request = build_input(**records())
    request["history_time"][1][0] = request["history_time"][0][0]
    with pytest.raises(ForecastInputError, match="identical"):
        ForecastPredictor("store_a").predict(request)


def test_shadow_failure_is_observable_and_does_not_escape(caplog):
    import asyncio
    import importlib.util
    path = Path(__file__).parents[1]/"examples/shadow_scheduler.py"
    spec = importlib.util.spec_from_file_location("shadow_example", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    class FailedPredictor:
        site = "store_a"
        def predict(self, request):
            raise RuntimeError("synthetic prediction failure")
    assert asyncio.run(module.run_shadow(FailedPredictor(), {})) is None
    assert "forecast_shadow_skipped" in caplog.text
    assert "synthetic prediction failure" in caplog.text
