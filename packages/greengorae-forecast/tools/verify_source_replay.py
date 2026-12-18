"""Full saved-prediction replay audit; needs original research artifacts, never runtime."""
import argparse
import json
import platform
from pathlib import Path
import time

import numpy as np
import torch

from greengorae_forecast import ForecastPredictor
from greengorae_forecast.inputs import validate


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("assets", type=Path)
    parser.add_argument("--output", type=Path, default=Path("verification.json"))
    args = parser.parse_args()
    torch.set_num_threads(1)
    report = {"platform": f"{platform.system()} {platform.machine()}",
              "python": platform.python_version(), "torch": torch.__version__, "numpy": np.__version__,
              "threads": torch.get_num_threads(), "retrained": False, "sites": []}
    for site in ["store_a", "center"]:
        root = args.assets/"forecast-horizons-2026-11-04"
        original = args.assets/"trend-input-study-2026-11-04"
        catalog = json.loads((root/f"{site}-catalog.json").read_text())
        group = next(g for g in catalog["groups"] if g["id"] == "Tmulti|Event|M1|F1|direct|trend")
        with np.load(root/"data"/f"{site}.npz") as z:
            data = dict(z)
        common = np.load(original/"data"/f"{site}-common.npz")["common"]
        expected = np.load(root/group["prediction_file"])["prediction"][:, :, :6].astype(float)
        start = time.perf_counter()
        predictor = ForecastPredictor(site)
        load_ms = (time.perf_counter()-start)*1000
        maximum_raw = maximum_gain = maximum_trend = maximum_seed = 0.
        latencies = []
        indices = np.flatnonzero(common)
        for i in indices:
            request = {"site": site, "origin_unix_s": float(data["origin"][i]), "sensor_ids": catalog["nodes"]}
            for key in ["history", "history_time", "command_history", "u_prev", "u_new", "outdoor", "weather_time"]:
                request[key] = data[key][i].tolist()
            features = validate(request, site)
            maximum_trend = max(maximum_trend, float(np.max(abs(features["trend_features"]-data["trend_features"][i]))))
            start = time.perf_counter()
            prediction = predictor.predict(request)
            latencies.append((time.perf_counter()-start)*1000)
            raw = expected[:, i].mean(axis=0)
            calibrated = data["history"][i, -1]+5.25*(raw-data["history"][i, -1])
            maximum_raw = max(maximum_raw, float(np.max(abs(np.asarray(prediction["raw_temperature_c"])-raw))))
            maximum_gain = max(maximum_gain, float(np.max(abs(np.asarray(prediction["temperature_c"])-calibrated))))
            batch = {k: torch.tensor(v[None], dtype=torch.float32) for k, v in features.items()}
            with torch.inference_mode():
                actual = np.stack([m(batch)[0].numpy() for m in predictor.models])
            maximum_seed = max(maximum_seed, float(np.max(abs(actual-expected[:, i]))))
        assert maximum_raw < 3e-5 and maximum_gain < 2e-4 and maximum_seed < 3e-5
        assert maximum_trend < 1e-7
        record = {"site": site, "origins_checked": len(indices), "sensors": len(catalog["nodes"]),
                  "horizons_checked": [5, 10, 15, 20, 25, 30], "max_raw_difference_c": maximum_raw,
                  "max_gain525_difference_c": maximum_gain, "max_seed_difference_c": maximum_seed,
                  "max_trend_feature_difference": maximum_trend, "load_ms": load_ms,
                  "warm_median_ms": float(np.median(latencies[1:])), "warm_p95_ms": float(np.percentile(latencies[1:], 95))}
        report["sites"].append(record)
        print(json.dumps(record), flush=True)
    report["corruption_control"] = "Unit test corrupts a checkpoint byte and verifies checksum rejection before torch.load"
    report["scope"] = "Exact reference replay and CPU timing on the stated host; not target Linux/arm64 deployment or prospective accuracy"
    args.output.write_text(json.dumps(report, indent=2)+"\n")


if __name__ == "__main__":
    main()
