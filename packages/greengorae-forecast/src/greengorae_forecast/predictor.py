import hashlib
import json
from pathlib import Path

import numpy as np
import torch

from .inputs import ForecastInputError, SENSORS, validate
from .model import ReferenceModel


class ForecastPredictor:
    """Load once per site/process and reuse for read-only CPU inference."""

    def __init__(self, site, *, artifacts_dir=None):
        if site not in SENSORS:
            raise ForecastInputError(f"Unsupported trained site: {site}")
        self.site = site
        root = Path(artifacts_dir) if artifacts_dir is not None else Path(__file__).parent/"artifacts"
        self.manifest = json.loads((root/"manifest.json").read_text())
        if self.manifest["model_id"] != "M-322100-2212-5.25" or self.manifest["output_gain"] != 5.25:
            raise ValueError("Manifest is not the confirmed reference model")
        config = self.manifest["sites"][site]
        if config["sensor_ids"] != SENSORS[site] or [c["seed"] for c in config["checkpoints"]] != [11, 23, 37]:
            raise ValueError("Unexpected sensor or seed ordering in manifest")
        self.models = []
        self.checkpoint_hashes = []
        for record in config["checkpoints"]:
            path = root/record["file"]
            if path.resolve().parent != (root/site).resolve():
                raise ValueError("Checkpoint must be inside its site artifact directory")
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            if digest != record["sha256"]:
                raise ValueError(f"Checkpoint checksum mismatch: {path.name}")
            checkpoint = torch.load(path, map_location="cpu", weights_only=True)
            info = checkpoint["info"]
            expected = {"site": site, "sensors": len(SENSORS[site]), "kind": "M1", "feature": "F1",
                        "method": "direct", "loss": "trend", "seed": record["seed"]}
            if any(info.get(k) != v for k, v in expected.items()):
                raise ValueError("Checkpoint identity differs from the reference contract")
            model = ReferenceModel(len(SENSORS[site]))
            model.load_state_dict(checkpoint["state"], strict=True)
            model.prepare()
            self.models.append(model)
            self.checkpoint_hashes.append(digest)

    def predict(self, request):
        values = validate(request, self.site)
        batch = {k: torch.tensor(v[None], dtype=torch.float32) for k, v in values.items()}
        with torch.inference_mode():
            seeds = np.stack([model(batch)[0].numpy().copy() for model in self.models]).astype(float)
        if not np.isfinite(seeds).all():
            raise ValueError("Non-finite model output; skip this forecast")
        raw = seeds.mean(axis=0)
        anchor = values["history"][-1]
        temperature = anchor+5.25*(raw-anchor)
        calibrated_seeds = anchor+5.25*(seeds-anchor)
        horizons = [5, 10, 15, 20, 25, 30]
        origin = float(request["origin_unix_s"])
        return {"schema_version": 1, "model_id": self.manifest["model_id"], "site": self.site,
                "origin_unix_s": origin, "sensor_ids": list(SENSORS[self.site]), "horizons_minutes": horizons,
                "target_unix_s": [origin+h*60 for h in horizons], "output_gain": 5.25,
                "raw_temperature_c": raw.tolist(), "temperature_c": temperature.tolist(),
                "seed_min_c": calibrated_seeds.min(axis=0).tolist(), "seed_max_c": calibrated_seeds.max(axis=0).tolist(),
                "temperature_30min_c": dict(zip(SENSORS[self.site], temperature[-1].tolist())),
                "checkpoint_sha256": list(self.checkpoint_hashes), "mode": "shadow"}
