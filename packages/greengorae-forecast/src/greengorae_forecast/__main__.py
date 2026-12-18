import argparse
import json
from pathlib import Path
import sys

import torch

from . import ForecastPredictor


def main():
    parser = argparse.ArgumentParser(description="Frozen GreenGorae shadow forecast; no network or control actions")
    parser.add_argument("input", type=Path, help="Encoded request JSON, e.g. examples/store_a.json")
    args = parser.parse_args()
    torch.set_num_threads(1)
    try:
        request = json.loads(args.input.read_text())
        result = ForecastPredictor(request["site"]).predict(request)
    except (ValueError, KeyError, OSError) as exc:
        print(json.dumps({"status": "skipped", "reason": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
