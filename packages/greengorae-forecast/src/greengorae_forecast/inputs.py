"""Causal window validation and raw-record conversion; no DB or weather client."""
import numpy as np

from .features import calendar, trends

SENSORS = {"store_a": ["store_a.hall", "store_a.kitchen"],
           "center": ["center.s1", "center.s2", "center.s3", "center.s4"]}
FIELDS = ["power", "temp", "mode", "fan"]


class ForecastInputError(ValueError):
    """The caller should record a skipped forecast, not substitute fabricated data."""


def finite_array(value, shape, name):
    try:
        result = np.asarray(value, dtype=np.float64)
    except (TypeError, ValueError) as exc:
        raise ForecastInputError(f"{name}: numeric values required") from exc
    if result.shape != shape or not np.isfinite(result).all():
        raise ForecastInputError(f"{name}: expected finite shape {shape}, got {result.shape}")
    return result


def validate(request, site):
    required = {"site", "sensor_ids", "origin_unix_s", "history", "history_time", "command_history", "u_prev", "u_new", "outdoor", "weather_time"}
    if not isinstance(request, dict) or set(request) != required:
        raise ForecastInputError(f"Request must contain exactly: {sorted(required)}")
    if request["site"] != site or request["sensor_ids"] != SENSORS[site]:
        raise ForecastInputError(f"Expected site {site} and sensor order {SENSORS[site]}")
    n = len(SENSORS[site])
    origin = float(finite_array(request["origin_unix_s"], (), "origin_unix_s"))
    history = finite_array(request["history"], (13, n), "history")
    times = finite_array(request["history_time"], (13, n), "history_time")
    grid = origin+np.arange(-12, 1)[:, None]*300
    ages = grid-times
    if np.any(ages < -1e-7) or np.any(ages > 600+1e-7) or np.any(times[-1] >= origin):
        raise ForecastInputError("History must be causal at every grid, strictly before origin, and at most 600 seconds old")
    if np.any(np.diff(times, axis=0) < 0):
        raise ForecastInputError("History source timestamps must be nondecreasing")
    if np.any((np.diff(times, axis=0) == 0) & (np.diff(history, axis=0) != 0)):
        raise ForecastInputError("Repeated source timestamps must have identical observed temperatures")
    weather_time = float(finite_array(request["weather_time"], (), "weather_time"))
    outdoor = float(finite_array(request["outdoor"], (), "outdoor"))
    if not 0 <= origin-weather_time <= 600:
        raise ForecastInputError("Weather must be observed at/before origin and no more than 600 seconds old")
    encoded = {}
    for name, shape in [("command_history", (13, n, 16)), ("u_prev", (n, 16)), ("u_new", (n, 16))]:
        value = finite_array(request[name], shape, name)
        if not np.isin(value[..., [2, 3, 4, 5, 6, 7, 8, 9, 10, 11]], [0, 1]).all() or np.any(value[..., 12:] < 0):
            raise ForecastInputError(f"{name}: invalid command flags or ages")
        encoded[name] = value
    return {"history": history, "history_age": ages/60, "outdoor": np.asarray(outdoor),
            "trend_features": trends(history, times, origin), "calendar": calendar(origin), **encoded}


def encode_commands(values, updated_at, at_unix_s):
    values = np.asarray(values, dtype=float)
    updated_at = np.asarray(updated_at, dtype=float)
    known = np.isfinite(values)
    encoded = np.zeros((len(values), 16), np.float32)
    encoded[:, 0] = np.nan_to_num(values[:, 0])
    encoded[:, 1] = np.nan_to_num((values[:, 1]-24)/10)
    encoded[:, 2:4] = known[:, :2]
    encoded[:, 4] = values[:, 2] == 1
    encoded[:, 5] = values[:, 2] == 4
    encoded[:, 6] = known[:, 2]
    for k in range(4):
        encoded[:, 7+k] = values[:, 3] == k
    encoded[:, 11] = known[:, 3]
    encoded[:, 12:] = np.where(known, np.log1p(np.maximum(0, at_unix_s-updated_at)/60)/np.log(1441), 0)
    return encoded


def build_input(*, site, origin_unix_s, observations, commands, weather):
    """Convert historical records to the exact training-time feature contract.

    Future observation/command records are ignored. Unknown command fields remain
    unknown; absent weather or history is an error. Period ids must represent the
    caller's approved operation/installation boundaries, not invented intervals.
    """
    if site not in SENSORS:
        raise ForecastInputError(f"Unsupported trained site: {site}")
    nodes = SENSORS[site]
    try:
        origin = float(finite_array(origin_unix_s, (), "origin_unix_s"))
        if set(observations) != set(nodes):
            raise ForecastInputError(f"Provide all and only {nodes}")
        grid = origin+np.arange(-12, 1)*300
        histories, timestamps = [], []
        periods = set()
        for sensor in nodes:
            records = sorted((r for r in observations[sensor] if float(r["at_unix_s"]) < origin), key=lambda r: r["at_unix_s"])
            if not records:
                raise ForecastInputError(f"No pre-origin observations for {sensor}")
            record_times = np.array([float(r["at_unix_s"]) for r in records])
            if len(np.unique(record_times)) != len(record_times):
                raise ForecastInputError(f"Duplicate observation timestamps for {sensor}; resolve upstream")
            indices = np.searchsorted(record_times, grid, side="right")-1
            if np.any(indices < 0):
                raise ForecastInputError(f"Insufficient 60-minute history for {sensor}")
            selected = [records[i] for i in indices]
            boards = {r["board_id"] for r in selected}
            local_periods = {r["period_id"] for r in selected}
            if len(boards) != 1 or len(local_periods) != 1 or not next(iter(boards)) or not next(iter(local_periods)):
                raise ForecastInputError(f"Board/period boundary in {sensor} history")
            periods.update(local_periods)
            histories.append([float(r["temperature_c"]) for r in selected])
            timestamps.append([float(r["at_unix_s"]) for r in selected])
        if len(periods) != 1:
            raise ForecastInputError("Sensors must share one approved operation period")
        period = next(iter(periods))
        events = []
        for event in commands:
            t = float(event["at_unix_s"])
            if not np.isfinite(t):
                raise ForecastInputError("Non-finite command timestamp")
            if t > origin or event["period_id"] != period:
                continue
            if event["sensor_id"] not in nodes:
                raise ForecastInputError("Command source slot is not a trained sensor id")
            events.append(event)
        events.sort(key=lambda r: float(r["at_unix_s"]))
        if len({float(e["at_unix_s"]) for e in events}) != len(events):
            raise ForecastInputError("Simultaneous requests were excluded by training; resolve upstream")
        def snapshot(at, inclusive=False):
            values = np.full((len(nodes), 4), np.nan)
            updates = np.full_like(values, np.nan)
            for event in events:
                t = float(event["at_unix_s"])
                if t > at or (t == at and not inclusive):
                    break
                j = nodes.index(event["sensor_id"])
                for k, field in enumerate(FIELDS):
                    if field in event and event[field] is not None:
                        value = float(event[field])
                        if not np.isfinite(value):
                            raise ForecastInputError(f"Non-finite command {field}")
                        values[j, k] = value
                        updates[j, k] = t
            return encode_commands(values, updates, at)
        request = {"site": site, "origin_unix_s": origin, "sensor_ids": list(nodes),
                   "history": np.asarray(histories).T.tolist(), "history_time": np.asarray(timestamps).T.tolist(),
                   "command_history": np.stack([snapshot(t) for t in grid]).tolist(),
                   "u_prev": snapshot(origin).tolist(), "u_new": snapshot(origin, True).tolist(),
                   "outdoor": float(weather["temperature_c"]), "weather_time": float(weather["at_unix_s"])}
    except (KeyError, TypeError, ValueError, IndexError) as exc:
        if isinstance(exc, ForecastInputError):
            raise
        raise ForecastInputError(f"Malformed historical records: {exc}") from exc
    validate(request, site)
    return request
