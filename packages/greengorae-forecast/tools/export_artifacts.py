"""Copy the selected artifacts; run only with access to the original experiment tree."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil

import numpy as np


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("assets", type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    destination = root / "src/greengorae_forecast/artifacts"
    forecast = args.assets / "forecast-horizons-2026-11-04"
    original = args.assets / "trend-input-study-2026-11-04"
    manifest = {
        "schema_version": 1,
        "model_id": "M-322100-2212-5.25",
        "original_group": "Tmulti|Event|M1|F1|direct|trend",
        "output_gain": 5.25,
        "step_minutes": 5,
        "trained_horizons_minutes": [5, 10, 15, 20, 25, 30],
        "runtime_versions": {"python": "3.12", "torch": "2.11.0", "numpy": "2.5.4"},
        "scope": "Frozen bounded-sigmoid-rate reference; shadow forecasting, no controller",
        "sites": {},
        "source_sha256": {},
    }
    fixtures = []
    for site in ["store_a", "center"]:
        catalog = json.loads((forecast / f"{site}-catalog.json").read_text())
        group = next(g for g in catalog["groups"] if g["id"] == manifest["original_group"])
        records = []
        for seed, run in zip(group["seeds"], group["runs"]):
            source = original / "checkpoints" / site / f"{run}.pt"
            out = destination / site / f"seed-{seed}.pt"
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, out)
            records.append({"seed": seed, "file": f"{site}/seed-{seed}.pt", "source_run": run,
                            "sha256": digest(out), "bytes": out.stat().st_size})
        manifest["sites"][site] = {"sensor_ids": catalog["nodes"], "checkpoints": records}
        with np.load(forecast / "data" / f"{site}.npz") as z:
            data = dict(z)
        common = np.load(original / "data" / f"{site}-common.npz")["common"]
        prediction = np.load(forecast / group["prediction_file"])["prediction"][:, :, :6]
        for split in [0, 1, 2]:
            indices = np.flatnonzero(common & (data["split"] == split))
            chosen = np.unique(indices[[0, len(indices)//2, -1]])
            for index in chosen:
                request = {"site": site, "origin_unix_s": float(data["origin"][index]),
                           "sensor_ids": catalog["nodes"]}
                for key in ["history", "history_time", "command_history", "u_prev", "u_new", "outdoor", "weather_time"]:
                    request[key] = data[key][index].tolist()
                raw = prediction[:, index].astype(float).mean(axis=0)
                anchor = data["history"][index, -1].astype(float)
                calibrated = anchor + 5.25 * (raw-anchor)
                fixtures.append({"site": site, "source_index": int(index), "split": int(split),
                    "request": request, "expected_raw": raw.tolist(),
                    "expected_temperature": calibrated.tolist(),
                    "expected_seeds_raw": prediction[:, index].astype(float).tolist()})
        example = next(f for f in fixtures if f["site"] == site and f["split"] == 2)
        (root / "examples" / f"{site}.json").write_text(json.dumps(example["request"], indent=2)+"\n")
        for path in [forecast / f"{site}-catalog.json", forecast / "data" / f"{site}.npz",
                     original / "data" / f"{site}-common.npz", forecast / group["prediction_file"]]:
            manifest["source_sha256"][str(path.relative_to(args.assets))] = digest(path)
    for relative in ["command-event-study-2026-11-03/models.py", "command-event-study-2026-11-03/event_data.py",
                     "trend-loss-retrain-2026-11-04/models.py", "trend-input-study-2026-11-04/models.py",
                     "trend-input-study-2026-11-04/trend_features.py", "forecast-horizons-2026-11-04/rollout.py",
                     "forecast-horizons-2026-11-04/hyperparameters.json"]:
        manifest["source_sha256"][relative] = digest(args.assets / relative)
    (destination / "manifest.json").write_text(json.dumps(manifest, indent=2)+"\n")
    (root / "tests/fixtures/replay.json").write_text(json.dumps(fixtures, indent=2)+"\n")
    print(f"Copied 6 frozen checkpoints and {len(fixtures)} source-prediction replay cases")


if __name__ == "__main__":
    main()
