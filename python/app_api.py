from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import sqlite3
import sys
import tempfile
import zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET


ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = Path(os.environ.get("LOCAL_5K_DATA_DIR", ROOT / "data"))
IMPORTS_DIR = DATA_DIR / "imports"
DB_PATH = DATA_DIR / "app.sqlite"

KM_PER_MILE = 1.609344
GOAL_5K_SEC = 25 * 60
GOAL_DATE = "2026-08-31"
WEEKDAY_ORDER = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
DEFAULT_RUN_DAYS = ["Tuesday", "Thursday", "Saturday", "Sunday"]
EARTH_RADIUS_M = 6371000
HARD_WORKOUT_TYPES = {
    "tempo",
    "cruise_intervals",
    "three_k_intervals",
    "three_k_benchmark",
    "five_k_intervals",
    "short_reps",
    "race_tuneup",
    "five_k_time_trial",
}
QUALITY_RUN_TYPES = {"tempo", "threshold", "intervals", "time_trial", "race"}
TIMELINE_LOOKBACK_DAYS = 240
SPEED_CAPABILITY_LOOKBACK_DAYS = 365
SPEED_STALE_GRACE_DAYS = 120
SPEED_STALE_PENALTY_CAP = 0.035


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def today_iso() -> str:
    return date.today().isoformat()


def connect() -> sqlite3.Connection:
    DATA_DIR.mkdir(exist_ok=True)
    IMPORTS_DIR.mkdir(exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    ensure_schema(conn)
    return conn


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        create table if not exists settings (
            key text primary key,
            value text not null
        );

        create table if not exists runs (
            id text primary key,
            source text not null,
            source_id text unique,
            date text not null,
            distance_km real not null,
            duration_sec real not null,
            avg_pace_sec_per_km real not null,
            avg_hr real,
            max_hr real,
            elevation_m real,
            workout_type text,
            route_file text,
            notes text,
            created_at text not null
        );

        create table if not exists fitness_estimates (
            id integer primary key autoincrement,
            date text not null unique,
            estimated_5k_sec real not null,
            method text not null,
            source_run_id text,
            confidence real not null,
            created_at text not null
        );

        create table if not exists planned_workouts (
            id text primary key,
            date text not null unique,
            type text not null,
            title text not null,
            reason text not null,
            workout_json text not null,
            status text not null default 'planned',
            outcome text,
            generated_at text not null,
            completed_at text
        );

        create table if not exists training_loads (
            run_id text primary key,
            date text not null,
            load real not null,
            intensity_factor real not null,
            quality_type text not null,
            success_score real not null,
            created_at text not null,
            foreign key (run_id) references runs(id) on delete cascade
        );

        """
    )

    ensure_column(conn, "runs", "analysis_json", "text")

    defaults = default_settings()
    for key, value in defaults.items():
        conn.execute(
            "insert or ignore into settings (key, value) values (?, ?)",
            (key, str(value)),
        )
    conn.commit()


def ensure_column(conn: sqlite3.Connection, table: str, column: str, definition: str) -> None:
    columns = {
        row["name"]
        for row in conn.execute(f"pragma table_info({table})").fetchall()
    }
    if column not in columns:
        conn.execute(f"alter table {table} add column {column} {definition}")


def default_settings() -> dict[str, str]:
    return {
        "goal_time_sec": str(GOAL_5K_SEC),
        "goal_date": GOAL_DATE,
        "current_5k_sec": str(28 * 60),
        "run_days": ",".join(DEFAULT_RUN_DAYS),
        "units": "metric",
        "training_start_date": today_iso(),
    }


def parse_run_days(value: str | None) -> list[str]:
    selected = {item.strip() for item in (value or "").split(",") if item.strip()}
    ordered = [day for day in WEEKDAY_ORDER if day in selected]
    return ordered or DEFAULT_RUN_DAYS.copy()


def typed_settings(conn: sqlite3.Connection) -> dict[str, Any]:
    rows = conn.execute("select key, value from settings").fetchall()
    raw = {row["key"]: row["value"] for row in rows}
    run_days = parse_run_days(raw.get("run_days"))
    run_day_count = len(run_days)

    return {
        "goalTimeSec": int(float(raw.get("goal_time_sec", GOAL_5K_SEC))),
        "goalDate": raw.get("goal_date", GOAL_DATE),
        "current5kSec": int(float(raw.get("current_5k_sec", 28 * 60))),
        "runDays": run_days,
        "weeklyRunDays": run_day_count,
        "maxWeeklyRuns": run_day_count,
        "units": raw.get("units", "metric"),
        "trainingStartDate": raw.get("training_start_date", today_iso()),
    }


def set_setting(conn: sqlite3.Connection, key: str, value: Any) -> None:
    conn.execute(
        "insert into settings (key, value) values (?, ?) "
        "on conflict(key) do update set value = excluded.value",
        (key, str(value)),
    )


def parse_iso_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).date()
    except ValueError:
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None


def parse_apple_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    candidates = [
        "%Y-%m-%d %H:%M:%S %z",
        "%Y-%m-%d %H:%M:%S %Z",
        "%Y-%m-%dT%H:%M:%S%z",
        "%Y-%m-%dT%H:%M:%S.%f%z",
    ]
    for fmt in candidates:
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            pass
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def coerce_float(value: Any, default: float | None = None) -> float | None:
    try:
        if value is None or value == "":
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def clamp(value: float, lower: float = 0.0, upper: float = 1.0) -> float:
    return max(lower, min(upper, value))


def safe_divide(numerator: float | None, denominator: float | None) -> float | None:
    if numerator is None or denominator is None or denominator == 0:
        return None
    return numerator / denominator


def mean(values: list[float]) -> float | None:
    if not values:
        return None
    return sum(values) / len(values)


def stddev(values: list[float]) -> float | None:
    if len(values) < 2:
        return None
    avg = sum(values) / len(values)
    variance = sum((value - avg) ** 2 for value in values) / (len(values) - 1)
    return math.sqrt(variance)


def coefficient_of_variation(values: list[float]) -> float | None:
    avg = mean(values)
    spread = stddev(values)
    if avg is None or spread is None or avg == 0:
        return None
    return spread / avg


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    delta_phi = math.radians(lat2 - lat1)
    delta_lambda = math.radians(lon2 - lon1)
    a = (
        math.sin(delta_phi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(delta_lambda / 2) ** 2
    )
    return 2 * EARTH_RADIUS_M * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def convert_distance_to_km(value: Any, unit: str | None) -> float | None:
    distance = coerce_float(value)
    if distance is None:
        return None

    normalized = (unit or "km").lower()
    if normalized in {"km", "kilometer", "kilometers"}:
        return distance
    if normalized in {"mi", "mile", "miles"}:
        return distance * KM_PER_MILE
    if normalized in {"m", "meter", "meters"}:
        return distance / 1000
    return distance


def convert_duration_to_sec(value: Any, unit: str | None) -> float | None:
    duration = coerce_float(value)
    if duration is None:
        return None

    normalized = (unit or "min").lower()
    if normalized in {"s", "sec", "second", "seconds"}:
        return duration
    if normalized in {"min", "minute", "minutes"}:
        return duration * 60
    if normalized in {"h", "hr", "hour", "hours"}:
        return duration * 3600
    return duration * 60


def run_id(*parts: Any) -> str:
    digest = hashlib.sha1("|".join(str(part) for part in parts).encode("utf-8"))
    return digest.hexdigest()[:20]


def local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def row_to_run(row: sqlite3.Row) -> dict[str, Any]:
    analysis = analysis_from_json(row["analysis_json"] if "analysis_json" in row.keys() else None)
    return {
        "id": row["id"],
        "source": row["source"],
        "sourceId": row["source_id"],
        "date": row["date"],
        "distanceKm": row["distance_km"],
        "durationSec": row["duration_sec"],
        "avgPaceSecPerKm": row["avg_pace_sec_per_km"],
        "avgHr": row["avg_hr"],
        "maxHr": row["max_hr"],
        "elevationM": row["elevation_m"],
        "workoutType": row["workout_type"],
        "routeFile": row["route_file"],
        "notes": row["notes"],
        "analysis": analysis,
    }


def analysis_from_json(value: str | None) -> dict[str, Any]:
    if not value:
        return {}
    try:
        parsed = json.loads(value)
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        return {}


def recent_runs(conn: sqlite3.Connection, limit: int = 12) -> list[dict[str, Any]]:
    rows = conn.execute(
        "select * from runs order by date desc limit ?",
        (limit,),
    ).fetchall()
    return [row_to_run(row) for row in rows]


def calendar_runs(conn: sqlite3.Connection, limit: int = 365) -> list[dict[str, Any]]:
    rows = conn.execute(
        "select * from runs order by date desc limit ?",
        (limit,),
    ).fetchall()
    return [row_to_run(row) for row in rows]


def all_runs(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("select * from runs order by date desc").fetchall()


def insert_run(
    conn: sqlite3.Connection,
    *,
    source: str,
    source_id: str,
    run_date: str,
    distance_km: float,
    duration_sec: float,
    avg_hr: float | None = None,
    max_hr: float | None = None,
    elevation_m: float | None = None,
    workout_type: str | None = None,
    route_file: str | None = None,
    notes: str | None = None,
    analysis: dict[str, Any] | None = None,
) -> bool:
    if distance_km <= 0 or duration_sec <= 0:
        return False

    pace = duration_sec / distance_km
    identifier = run_id(source, source_id, run_date, distance_km, duration_sec)
    existing = conn.execute(
        "select id from runs where source_id = ?",
        (source_id,),
    ).fetchone()
    cursor = conn.execute(
        """
        insert into runs (
            id, source, source_id, date, distance_km, duration_sec,
            avg_pace_sec_per_km, avg_hr, max_hr, elevation_m, workout_type,
            route_file, notes, analysis_json, created_at
        )
        values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        on conflict(source_id) do update set
            date = excluded.date,
            distance_km = excluded.distance_km,
            duration_sec = excluded.duration_sec,
            avg_pace_sec_per_km = excluded.avg_pace_sec_per_km,
            avg_hr = excluded.avg_hr,
            max_hr = excluded.max_hr,
            elevation_m = excluded.elevation_m,
            workout_type = excluded.workout_type,
            route_file = excluded.route_file,
            notes = excluded.notes,
            analysis_json = excluded.analysis_json
        """,
        (
            identifier,
            source,
            source_id,
            run_date,
            distance_km,
            duration_sec,
            pace,
            avg_hr,
            max_hr,
            elevation_m,
            workout_type,
            route_file,
            notes,
            json.dumps(analysis or {}, separators=(",", ":")),
            now_iso(),
        ),
    )
    return existing is None and cursor.rowcount > 0


def parse_gpx_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return parse_apple_datetime(value)


def parse_gpx_route_metrics(gpx_file: Any) -> dict[str, Any]:
    points: list[dict[str, Any]] = []
    try:
        root = ET.parse(gpx_file).getroot()
    except ET.ParseError:
        return {}

    for elem in root.iter():
        if local_tag(elem.tag) != "trkpt":
            continue
        lat = coerce_float(elem.attrib.get("lat"))
        lon = coerce_float(elem.attrib.get("lon"))
        if lat is None or lon is None:
            continue
        point: dict[str, Any] = {"lat": lat, "lon": lon, "speed": None, "ele": None, "time": None}
        for child in elem.iter():
            tag = local_tag(child.tag)
            if tag == "ele":
                point["ele"] = coerce_float(child.text)
            elif tag == "time":
                point["time"] = parse_gpx_datetime(child.text)
            elif tag == "speed":
                point["speed"] = coerce_float(child.text)
        if point["time"]:
            points.append(point)

    if len(points) < 2:
        return {"routePointCount": len(points)}

    distances_m = [0.0]
    cumulative = 0.0
    elevation_gain_m = 0.0
    paces: list[float] = []
    speeds: list[float] = []
    time_gaps_sec = 0.0
    split_times: list[float] = []
    next_split_km = 1

    previous = points[0]
    start_time = previous["time"]
    for point in points[1:]:
        segment_m = haversine_m(previous["lat"], previous["lon"], point["lat"], point["lon"])
        previous_distance = cumulative
        cumulative += segment_m
        distances_m.append(cumulative)

        if previous["time"] and point["time"]:
            elapsed = (point["time"] - previous["time"]).total_seconds()
            if elapsed > 6:
                time_gaps_sec += elapsed - 1
            if elapsed > 0 and segment_m > 0:
                pace = elapsed / (segment_m / 1000)
                if 120 <= pace <= 900:
                    paces.append(pace)
        if point["speed"] and point["speed"] > 0.5:
            speeds.append(point["speed"])
        if previous["ele"] is not None and point["ele"] is not None:
            delta_elevation = point["ele"] - previous["ele"]
            if delta_elevation > 1.0:
                elevation_gain_m += delta_elevation

        while cumulative >= next_split_km * 1000:
            target_m = next_split_km * 1000
            fraction = 0.0 if segment_m == 0 else (target_m - previous_distance) / segment_m
            if previous["time"] and point["time"]:
                split_at = previous["time"] + (point["time"] - previous["time"]) * fraction
                split_times.append((split_at - start_time).total_seconds())
            next_split_km += 1
        previous = point

    total_km = cumulative / 1000
    total_time_sec = (points[-1]["time"] - points[0]["time"]).total_seconds()
    split_paces = [
        split_times[index] - (split_times[index - 1] if index else 0)
        for index in range(len(split_times))
    ]

    half_fade_pct = None
    if total_km >= 2.0 and total_time_sec > 0:
        half_m = cumulative / 2
        half_time_sec = None
        previous_distance = 0.0
        previous_point = points[0]
        for index, point in enumerate(points[1:], start=1):
            current_distance = distances_m[index]
            if current_distance >= half_m:
                segment_m = current_distance - previous_distance
                fraction = 0.0 if segment_m == 0 else (half_m - previous_distance) / segment_m
                half_at = previous_point["time"] + (point["time"] - previous_point["time"]) * fraction
                half_time_sec = (half_at - points[0]["time"]).total_seconds()
                break
            previous_distance = current_distance
            previous_point = point
        if half_time_sec and total_time_sec > half_time_sec:
            first_pace = half_time_sec / (total_km / 2)
            second_pace = (total_time_sec - half_time_sec) / (total_km / 2)
            half_fade_pct = safe_divide(second_pace - first_pace, first_pace)

    return {
        "routePointCount": len(points),
        "routeDistanceKm": round(total_km, 3),
        "routeDurationSec": round(total_time_sec),
        "elevationGainM": round(elevation_gain_m, 1),
        "elevationGainPerKm": round(elevation_gain_m / total_km, 1) if total_km > 0 else None,
        "splitCount": len(split_paces),
        "splitPacesSecPerKm": [round(pace) for pace in split_paces[:12]],
        "splitPaceCv": coefficient_of_variation(split_paces),
        "fadePct": half_fade_pct,
        "speedCv": coefficient_of_variation(speeds) or coefficient_of_variation(paces),
        "routeGapSec": round(time_gaps_sec),
    }


def route_metric_keys(path: str) -> list[str]:
    normalized = path.replace("\\", "/")
    trimmed = normalized.lstrip("/")
    return [normalized, trimmed, f"/{trimmed}", Path(trimmed).name]


def build_route_metrics_from_archive(archive: zipfile.ZipFile) -> dict[str, dict[str, Any]]:
    metrics: dict[str, dict[str, Any]] = {}
    for name in archive.namelist():
        if not name.lower().endswith(".gpx"):
            continue
        with archive.open(name) as gpx_file:
            route_metrics = parse_gpx_route_metrics(gpx_file)
        for key in route_metric_keys(name):
            metrics[key] = route_metrics
        if "workout-routes/" in name:
            tail = name[name.index("workout-routes/") :]
            for key in route_metric_keys(tail):
                metrics[key] = route_metrics
    return metrics


def parse_heart_rate_record(elem: ET.Element) -> tuple[datetime, float] | None:
    attrs = elem.attrib
    if "HeartRate" not in attrs.get("type", ""):
        return None
    sample_time = parse_apple_datetime(attrs.get("startDate") or attrs.get("endDate"))
    value = coerce_float(attrs.get("value"))
    if sample_time is None or value is None:
        return None
    return sample_time, value


def attach_hr_analysis(run: dict[str, Any], hr_samples: list[tuple[datetime, float]]) -> None:
    start_dt = run.get("_start_dt")
    end_dt = run.get("_end_dt")
    if not isinstance(start_dt, datetime) or not isinstance(end_dt, datetime):
        return

    samples = [(sample_time, value) for sample_time, value in hr_samples if start_dt <= sample_time <= end_dt]
    if not samples:
        return
    values = [value for _, value in samples]
    halfway = start_dt + (end_dt - start_dt) / 2
    first_half = [value for sample_time, value in samples if sample_time <= halfway]
    second_half = [value for sample_time, value in samples if sample_time > halfway]
    first_avg = mean(first_half)
    second_avg = mean(second_half)
    drift = safe_divide((second_avg or 0) - (first_avg or 0), first_avg) if first_avg and second_avg else None

    analysis = run.setdefault("analysis", {})
    analysis.update(
        {
            "hrSampleCount": len(samples),
            "firstHalfHr": round(first_avg, 1) if first_avg is not None else None,
            "secondHalfHr": round(second_avg, 1) if second_avg is not None else None,
            "hrDriftPct": drift,
        }
    )
    run["avg_hr"] = run.get("avg_hr") or mean(values)
    run["max_hr"] = run.get("max_hr") or max(values)


def observed_max_hr(rows: list[sqlite3.Row]) -> float | None:
    values = [float(row["max_hr"]) for row in rows if row["max_hr"]]
    return max(values) if values else None


def score_effort_candidate(
    run: sqlite3.Row,
    analysis: dict[str, Any],
    observed_hr_max: float | None,
) -> dict[str, Any]:
    distance_km = float(run["distance_km"])
    duration_sec = float(run["duration_sec"])
    raw_estimate = duration_sec * math.pow(5.0 / distance_km, 1.06)
    adjusted_estimate = raw_estimate

    if 4.8 <= distance_km <= 5.2:
        distance_score = 1.0
        method = "5K effort"
    elif 3.0 <= distance_km < 4.8:
        distance_score = 0.72
        method = f"{distance_km:.1f} km speed evidence"
        adjusted_estimate *= 1 + ((5.0 - distance_km) / 5.0) * 0.08
    elif 2.0 <= distance_km < 3.0:
        distance_score = 0.45
        method = f"{distance_km:.1f} km low-distance evidence"
        adjusted_estimate *= 1.07
    elif 5.2 < distance_km <= 10.0:
        distance_score = 0.78
        method = f"{distance_km:.1f} km endurance evidence"
    else:
        distance_score = 0.25
        method = f"{distance_km:.1f} km low-confidence evidence"
        adjusted_estimate *= 1.1

    avg_hr = coerce_float(run["avg_hr"])
    max_hr = coerce_float(run["max_hr"])
    max_hr_ratio = safe_divide(max_hr, observed_hr_max)
    avg_hr_ratio = safe_divide(avg_hr, observed_hr_max)
    hr_score = 0.5
    if max_hr_ratio is not None or avg_hr_ratio is not None:
        max_component = clamp(((max_hr_ratio or 0) - 0.78) / 0.16)
        avg_component = clamp(((avg_hr_ratio or 0) - 0.72) / 0.16)
        hr_score = max(max_component * 0.62 + avg_component * 0.38, 0.1)

    pause_count = int(analysis.get("pauseCount") or 0)
    segment_count = int(analysis.get("segmentCount") or 0)
    speed_cv = coerce_float(analysis.get("speedCv"))
    split_cv = coerce_float(analysis.get("splitPaceCv"))
    fade_pct = coerce_float(analysis.get("fadePct"))
    hr_drift_pct = coerce_float(analysis.get("hrDriftPct"))
    elevation_gain_per_km = coerce_float(analysis.get("elevationGainPerKm"))

    uneven_speed = speed_cv is not None and speed_cv > 0.32
    uneven_splits = split_cv is not None and split_cv > 0.14
    many_segments_with_uneven_pacing = (
        segment_count >= 7
        and (
            (speed_cv is not None and speed_cv > 0.22)
            or (split_cv is not None and split_cv > 0.10)
        )
    )
    interval_like = (
        pause_count > 0
        or uneven_speed
        or uneven_splits
        or many_segments_with_uneven_pacing
    )

    continuity_score = 1.0
    if pause_count:
        continuity_score -= min(0.35, pause_count * 0.12)
        adjusted_estimate *= 1.02
    if interval_like:
        continuity_score -= 0.18
        adjusted_estimate *= 1.03

    pacing_score = 1.0
    if split_cv is not None:
        pacing_score -= clamp((split_cv - 0.05) / 0.18, 0, 0.35)
    if fade_pct is not None and fade_pct > 0.06:
        pacing_score -= clamp((fade_pct - 0.06) / 0.18, 0, 0.3)
        adjusted_estimate *= 1 + clamp(fade_pct, 0, 0.12) * 0.25

    route_score = 1.0
    if elevation_gain_per_km is not None and elevation_gain_per_km > 14:
        route_score -= clamp((elevation_gain_per_km - 14) / 35, 0, 0.25)

    drift_score = 1.0
    if hr_drift_pct is not None and hr_drift_pct > 0.08:
        drift_score -= clamp((hr_drift_pct - 0.08) / 0.16, 0, 0.25)

    confidence = clamp(
        0.10
        + 0.30 * distance_score
        + 0.22 * hr_score
        + 0.18 * continuity_score
        + 0.12 * pacing_score
        + 0.05 * route_score
        + 0.03 * drift_score,
        0.12,
        0.95,
    )

    evidence: list[str] = []
    if max_hr_ratio is not None:
        evidence.append(f"max HR {round(max_hr_ratio * 100)}% of observed max")
    if avg_hr_ratio is not None:
        evidence.append(f"avg HR {round(avg_hr_ratio * 100)}% of observed max")
    if fade_pct is not None:
        evidence.append(f"{round(fade_pct * 100)}% second-half fade" if fade_pct > 0 else "negative split")
    if split_cv is not None:
        evidence.append(f"split variation {round(split_cv * 100)}%")
    if speed_cv is not None:
        evidence.append(f"speed variation {round(speed_cv * 100)}%")
    if elevation_gain_per_km is not None:
        evidence.append(f"{round(elevation_gain_per_km)} m/km elevation gain")
    if pause_count:
        evidence.append(f"{pause_count} pause event{'s' if pause_count != 1 else ''}")
    if interval_like:
        evidence.append("looks interval-like or uneven")
    elif segment_count >= 7:
        evidence.append("many lap/segment markers, but pacing looks continuous")

    return {
        "runId": run["id"],
        "date": run["date"],
        "distanceKm": distance_km,
        "durationSec": duration_sec,
        "estimated5kSec": adjusted_estimate,
        "rawEstimated5kSec": raw_estimate,
        "method": method,
        "confidence": round(confidence, 3),
        "effortScore": round(hr_score, 3),
        "continuityScore": round(max(0, continuity_score), 3),
        "pacingScore": round(max(0, pacing_score), 3),
        "routeScore": round(max(0, route_score), 3),
        "maxHrRatio": max_hr_ratio,
        "avgHrRatio": avg_hr_ratio,
        "intervalLike": interval_like,
        "evidence": evidence[:6],
    }


def project_time(source_sec: float, source_km: float, target_km: float) -> float:
    return source_sec * math.pow(target_km / source_km, 1.06)


def target_distance_label(target_km: float) -> str:
    if target_km == 1.0:
        return "1K"
    if target_km == 3.0:
        return "3K"
    if target_km == 5.0:
        return "5K"
    return f"{target_km:g} km"


def target_distance_estimate(
    candidates: list[dict[str, Any]],
    target_km: float,
    as_of: date | None = None,
) -> dict[str, Any]:
    label = target_distance_label(target_km)
    anchor = as_of or date.today()
    eligible: list[dict[str, Any]] = []

    for candidate in candidates:
        distance_km = float(candidate["distanceKm"])
        if distance_km < target_km * 0.95:
            continue

        run_day = parse_iso_date(str(candidate["date"]))
        age_days = max(0, (anchor - run_day).days) if run_day is not None else 0
        ratio = distance_km / target_km
        if ratio <= 1.15:
            specificity = 1.0
            method = f"{label} direct evidence"
        elif ratio <= 1.8:
            specificity = 0.86
            method = f"{label} projection from {distance_km:.1f} km"
        elif ratio <= 3.5:
            specificity = 0.72
            method = f"{label} projection from longer run"
        else:
            specificity = 0.58
            method = f"{label} low-specificity projection"

        confidence = float(candidate["confidence"]) * (0.68 + 0.32 * specificity)
        if candidate["intervalLike"] and ratio > 1.2:
            confidence *= 0.88

        stale_days = max(0, age_days - SPEED_STALE_GRACE_DAYS)
        stale_penalty = 0.0
        if target_km < 5.0 and stale_days:
            stale_penalty = min(SPEED_STALE_PENALTY_CAP, (stale_days / 365.0) * 0.05)
            confidence *= max(0.68, 1 - (stale_days / 365.0) * 0.18)
            if ratio <= 1.15:
                method = f"{label} capability anchor"

        raw_estimated_sec = project_time(float(candidate["durationSec"]), distance_km, target_km)
        eligible.append(
            {
                **candidate,
                "estimatedSec": raw_estimated_sec * (1 + stale_penalty),
                "rawEstimatedSec": raw_estimated_sec,
                "targetSpecificity": specificity,
                "targetAgeDays": age_days,
                "targetStalePenalty": stale_penalty,
                "targetMethod": method,
                "targetConfidence": clamp(confidence, 0.12, 0.95),
            }
        )

    reliable = [candidate for candidate in eligible if candidate["targetConfidence"] >= 0.35]
    usable = reliable or eligible
    usable.sort(key=lambda item: item["estimatedSec"])

    if usable:
        best = usable[0]
        return {
            "estimatedSec": int(round(best["estimatedSec"])),
            "method": best["targetMethod"],
            "sourceRunId": best["runId"],
            "confidence": best["targetConfidence"],
            "sourceDate": best["date"],
            "sourceDistanceKm": best["distanceKm"],
            "candidates": usable[:8],
        }

    return {
        "estimatedSec": None,
        "method": f"No {label} evidence",
        "sourceRunId": None,
        "confidence": 0.0,
        "sourceDate": None,
        "sourceDistanceKm": None,
        "candidates": [],
    }


def effort_candidates(
    conn: sqlite3.Connection,
    as_of: date | None = None,
    lookback_days: int | None = 180,
) -> list[dict[str, Any]]:
    anchor = as_of or date.today()
    cutoff = anchor - timedelta(days=lookback_days) if lookback_days is not None else date.min
    candidates: list[dict[str, Any]] = []
    rows = [
        row
        for row in all_runs(conn)
        if (parse_iso_date(row["date"]) or date.min) <= anchor
    ]
    observed_hr_max = observed_max_hr(rows)

    for run in rows:
        run_day = parse_iso_date(run["date"])
        if run_day is None or run_day < cutoff or run_day > anchor:
            continue

        distance_km = float(run["distance_km"])
        duration_sec = float(run["duration_sec"])
        if distance_km < 1.0 or duration_sec <= 0:
            continue

        analysis = analysis_from_json(run["analysis_json"] if "analysis_json" in run.keys() else None)
        candidates.append(score_effort_candidate(run, analysis, observed_hr_max))

    candidates.sort(key=lambda item: item["estimated5kSec"])
    return candidates


def fitness_from_candidates(
    settings: dict[str, Any],
    candidates: list[dict[str, Any]],
) -> dict[str, Any]:
    if candidates:
        five_k_candidates = sorted(
            [
                candidate
                for candidate in candidates
                if 4.8 <= candidate["distanceKm"] <= 5.2 and not candidate["intervalLike"]
            ],
            key=lambda item: item["estimated5kSec"],
        )
        reliable_candidates = [
            candidate
            for candidate in candidates
            if candidate["confidence"] >= 0.35
        ]
        signals: list[str] = []

        if five_k_candidates:
            anchor = five_k_candidates[0]
            estimate_float = float(anchor["estimated5kSec"])
            source_run_id = anchor["runId"]
            confidence = float(anchor["confidence"])
            method = "5K anchor + HR/split-adjusted evidence"
            signals.append(
                f"Anchored to {anchor['distanceKm']:.1f} km on {anchor['date']}."
            )
            speed_candidates = [
                candidate
                for candidate in reliable_candidates
                if candidate["distanceKm"] < 4.8
                and candidate["estimated5kSec"] < estimate_float
            ]
            if speed_candidates:
                best_speed = min(speed_candidates, key=lambda item: item["estimated5kSec"])
                gap = estimate_float - float(best_speed["estimated5kSec"])
                blend_strength = 0.18 + 0.30 * float(best_speed["confidence"])
                if anchor["confidence"] < 0.65:
                    blend_strength += 0.15
                blend_strength = clamp(blend_strength, 0.15, 0.45)
                estimate_float -= gap * blend_strength
                confidence = clamp((confidence * 0.72) + (float(best_speed["confidence"]) * 0.28), 0.2, 0.95)
                signals.append(
                    f"{best_speed['distanceKm']:.1f} km speed evidence nudged the estimate faster, but was capped because it is shorter than 5K."
                )
                if best_speed["evidence"]:
                    signals.extend(best_speed["evidence"][:2])
        else:
            usable = reliable_candidates[:3] or candidates[:3]
            total_weight = sum(float(item["confidence"]) for item in usable)
            if total_weight > 0:
                estimate_float = sum(
                    float(item["estimated5kSec"]) * float(item["confidence"])
                    for item in usable
                ) / total_weight
                confidence = clamp(total_weight / max(1, len(usable)), 0.2, 0.82)
            else:
                estimate_float = float(candidates[0]["estimated5kSec"])
                confidence = float(candidates[0]["confidence"])
            source_run_id = usable[0]["runId"] if usable else candidates[0]["runId"]
            method = "HR/split-adjusted projection"
            signals.append("No recent 5K anchor found, so shorter and longer efforts are blended by reliability.")
            if usable and usable[0]["evidence"]:
                signals.extend(usable[0]["evidence"][:3])

        estimate = int(round(estimate_float))
    else:
        estimate = settings["current5kSec"]
        method = "manual baseline"
        source_run_id = None
        confidence = 0.4
        signals = ["No imported runs are available, so the manual current 5K setting is used."]

    return {
        "estimated5kSec": estimate,
        "method": method,
        "sourceRunId": source_run_id,
        "confidence": confidence,
        "signals": signals[:5],
        "candidates": candidates[:8],
    }


def recompute_fitness(conn: sqlite3.Connection) -> dict[str, Any]:
    settings = typed_settings(conn)
    result = fitness_from_candidates(settings, effort_candidates(conn))

    conn.execute(
        """
        insert into fitness_estimates (
            date, estimated_5k_sec, method, source_run_id, confidence, created_at
        )
        values (?, ?, ?, ?, ?, ?)
        on conflict(date) do update set
            estimated_5k_sec = excluded.estimated_5k_sec,
            method = excluded.method,
            source_run_id = excluded.source_run_id,
            confidence = excluded.confidence,
            created_at = excluded.created_at
        """,
        (
            today_iso(),
            result["estimated5kSec"],
            result["method"],
            result["sourceRunId"],
            result["confidence"],
            now_iso(),
        ),
    )
    conn.commit()

    return result


def pace_zones(estimated_5k_sec: int) -> dict[str, Any]:
    x = estimated_5k_sec / 5.0

    def zone(fast: float, slow: float, label: str) -> dict[str, Any]:
        return {
            "label": label,
            "fastSecPerKm": round(x + fast),
            "slowSecPerKm": round(x + slow),
        }

    return {
        "estimated5kPaceSecPerKm": round(x),
        "recovery": zone(90, 120, "Very easy"),
        "easy": zone(60, 90, "Easy"),
        "steady": zone(40, 60, "Steady"),
        "tempo": zone(20, 35, "Tempo"),
        "fiveK": zone(0, 0, "Current 5K"),
        "interval": zone(-15, -5, "VO2 intervals"),
        "shortRep": zone(-30, -15, "Short reps"),
    }


def format_duration(total_seconds: int | float) -> str:
    rounded = int(round(total_seconds))
    minutes, seconds = divmod(rounded, 60)
    return f"{minutes}:{seconds:02d}"


def planned_5k_for_date(
    settings: dict[str, Any],
    estimate: dict[str, Any],
    target_day: date,
) -> int:
    current = int(estimate["estimated5kSec"])
    goal_time = int(settings["goalTimeSec"])
    goal_date = parse_iso_date(settings["goalDate"]) or target_day
    today = date.today()

    if current <= goal_time:
        return current
    if target_day <= today:
        return current
    if target_day >= goal_date:
        return goal_time

    total_days = max(1, (goal_date - today).days)
    elapsed_days = max(0, (target_day - today).days)
    progress = clamp(elapsed_days / total_days)
    required = current - ((current - goal_time) * progress)
    return int(round(required))


def pace_basis_note(
    settings: dict[str, Any],
    estimate: dict[str, Any],
    target_day: date,
    planned_5k_sec: int,
) -> str:
    current = int(estimate["estimated5kSec"])
    goal_time = int(settings["goalTimeSec"])
    if planned_5k_sec == current:
        return f"pace basis current estimate {format_duration(current)}"
    if planned_5k_sec == goal_time:
        return f"pace basis goal estimate {format_duration(planned_5k_sec)}"
    return f"pace basis required trajectory {format_duration(planned_5k_sec)}"


def week_bounds(anchor: date | None = None) -> tuple[date, date]:
    anchor = anchor or date.today()
    start = anchor - timedelta(days=anchor.weekday())
    return start, start + timedelta(days=7)


def weekly_load_between(conn: sqlite3.Connection, begin: date, finish: date) -> float:
    if not table_exists(conn, "training_loads"):
        return 0.0
    row = conn.execute(
        """
        select coalesce(sum(load), 0) as load
        from training_loads
        where date >= ? and date < ?
        """,
        (begin.isoformat(), finish.isoformat()),
    ).fetchone()
    return float(row["load"] or 0) if row else 0.0


def classify_training_load(
    run: sqlite3.Row,
    analysis: dict[str, Any],
    estimate: dict[str, Any],
    observed_hr_max: float | None,
) -> dict[str, Any]:
    distance_km = float(run["distance_km"])
    duration_sec = float(run["duration_sec"])
    duration_min = duration_sec / 60
    pace = float(run["avg_pace_sec_per_km"])
    five_k_pace = max(1.0, float(estimate["estimated5kSec"]) / 5.0)
    pace_ratio = five_k_pace / pace if pace > 0 else 0.0

    avg_hr = coerce_float(run["avg_hr"])
    max_hr = coerce_float(run["max_hr"])
    avg_hr_ratio = safe_divide(avg_hr, observed_hr_max)
    max_hr_ratio = safe_divide(max_hr, observed_hr_max)
    elevation_gain_per_km = coerce_float(analysis.get("elevationGainPerKm"))
    pause_count = int(analysis.get("pauseCount") or 0)
    split_cv = coerce_float(analysis.get("splitPaceCv"))
    fade_pct = coerce_float(analysis.get("fadePct"))
    hr_drift_pct = coerce_float(analysis.get("hrDriftPct"))
    interval_like = bool(analysis.get("intervalLike"))
    if "intervalLike" not in analysis:
        speed_cv = coerce_float(analysis.get("speedCv"))
        interval_like = (
            pause_count > 0
            or (speed_cv is not None and speed_cv > 0.32)
            or (split_cv is not None and split_cv > 0.14)
        )

    pace_intensity = 0.68
    if pace_ratio >= 1.02:
        pace_intensity = 1.36
    elif pace_ratio >= 0.95:
        pace_intensity = 1.24
    elif pace_ratio >= 0.88:
        pace_intensity = 1.08
    elif pace_ratio >= 0.78:
        pace_intensity = 0.9
    elif pace_ratio >= 0.68:
        pace_intensity = 0.78

    hr_intensity = None
    if avg_hr_ratio is not None:
        if avg_hr_ratio >= 0.9:
            hr_intensity = 1.32
        elif avg_hr_ratio >= 0.84:
            hr_intensity = 1.18
        elif avg_hr_ratio >= 0.76:
            hr_intensity = 0.98
        elif avg_hr_ratio >= 0.68:
            hr_intensity = 0.82
        else:
            hr_intensity = 0.7

    intensity_factor = pace_intensity if hr_intensity is None else max(pace_intensity * 0.45 + hr_intensity * 0.55, pace_intensity)
    terrain_multiplier = 1 + clamp(((elevation_gain_per_km or 0) - 8) / 60, 0, 0.22)
    pause_multiplier = 1 + min(0.18, pause_count * 0.04)
    load = duration_min * intensity_factor * terrain_multiplier * pause_multiplier

    quality_type = "easy"
    if duration_min <= 28 and intensity_factor < 0.82:
        quality_type = "recovery"
    if duration_min >= 45 and intensity_factor < 1.08:
        quality_type = "long"
    if intensity_factor >= 1.08 and duration_min >= 15:
        quality_type = "tempo"
    if interval_like and intensity_factor >= 1.02:
        quality_type = "intervals"
    if 4.8 <= distance_km <= 5.2 and (max_hr_ratio or 0) >= 0.9 and pace_ratio >= 0.92:
        quality_type = "time_trial"

    success_score = 1.0
    if pause_count:
        success_score -= min(0.3, pause_count * 0.08)
    if split_cv is not None and split_cv > 0.08:
        success_score -= clamp((split_cv - 0.08) / 0.18, 0, 0.25)
    if fade_pct is not None and fade_pct > 0.08:
        success_score -= clamp((fade_pct - 0.08) / 0.2, 0, 0.25)
    if hr_drift_pct is not None and hr_drift_pct > 0.12:
        success_score -= clamp((hr_drift_pct - 0.12) / 0.2, 0, 0.18)
    if max_hr_ratio is not None and max_hr_ratio < 0.78 and quality_type in QUALITY_RUN_TYPES:
        success_score -= 0.15
    success_score = clamp(success_score, 0.2, 1.0)

    return {
        "load": round(load, 2),
        "intensityFactor": round(intensity_factor, 3),
        "qualityType": quality_type,
        "successScore": round(success_score, 3),
    }


def recompute_training_loads(conn: sqlite3.Connection, estimate: dict[str, Any]) -> dict[str, Any]:
    rows = all_runs(conn)
    observed_hr_max = observed_max_hr(rows)
    now = now_iso()

    for run in rows:
        analysis = analysis_from_json(run["analysis_json"] if "analysis_json" in run.keys() else None)
        load = classify_training_load(run, analysis, estimate, observed_hr_max)
        conn.execute(
            """
            insert into training_loads (
                run_id, date, load, intensity_factor, quality_type, success_score, created_at
            )
            values (?, ?, ?, ?, ?, ?, ?)
            on conflict(run_id) do update set
                date = excluded.date,
                load = excluded.load,
                intensity_factor = excluded.intensity_factor,
                quality_type = excluded.quality_type,
                success_score = excluded.success_score,
                created_at = excluded.created_at
            """,
            (
                run["id"],
                run["date"],
                load["load"],
                load["intensityFactor"],
                load["qualityType"],
                load["successScore"],
                now,
            ),
        )

    conn.execute(
        "delete from training_loads where run_id not in (select id from runs)"
    )
    conn.commit()

    today = date.today()
    current_start, current_end = week_bounds(today)
    previous_start = current_start - timedelta(days=7)
    current_load = weekly_load_between(conn, current_start, current_end)
    previous_load = weekly_load_between(conn, previous_start, current_start)
    weekly_loads = recent_weekly_loads(conn, weeks=10)
    target_load = target_weekly_load(weekly_loads, current_start, typed_settings(conn))

    fitness_load = 0.0
    fatigue_load = 0.0
    quality_counts: dict[str, int] = {}
    for row in conn.execute("select * from training_loads").fetchall():
        run_day = parse_iso_date(row["date"])
        if not run_day:
            continue
        age = max(0, (today - run_day).days)
        load_value = float(row["load"])
        fitness_load += load_value * math.exp(-age / 42)
        fatigue_load += load_value * math.exp(-age / 7)
        quality = row["quality_type"]
        quality_counts[quality] = quality_counts.get(quality, 0) + 1

    freshness = fitness_load - fatigue_load
    ramp_rate = safe_divide(current_load - previous_load, previous_load) if previous_load > 0 else None
    freshness_label = "balanced"
    if fatigue_load > fitness_load * 0.95 and fatigue_load > 45:
        freshness_label = "fatigued"
    elif freshness > max(20, fitness_load * 0.22):
        freshness_label = "fresh"
    elif current_load >= target_load * 1.05 and target_load > 0:
        freshness_label = "loaded"

    signals: list[str] = []
    if ramp_rate is not None:
        signals.append(f"Weekly load is {round(ramp_rate * 100)}% vs last week.")
    if current_load >= target_load * 1.05 and target_load > 0:
        signals.append("This week is near the target load ceiling, so the optimizer favors easy volume.")
    if freshness_label == "fatigued":
        signals.append("Short-term fatigue is high relative to fitness, so hard workouts are limited.")
    elif freshness_label == "fresh":
        signals.append("Freshness is good, so the optimizer can schedule quality if recovery spacing allows.")
    if not signals:
        signals.append("Training load is balanced, so the optimizer follows normal progression.")

    return {
        "fitnessLoad": round(fitness_load, 1),
        "fatigueLoad": round(fatigue_load, 1),
        "freshness": round(freshness, 1),
        "freshnessLabel": freshness_label,
        "currentWeekLoad": round(current_load, 1),
        "previousWeekLoad": round(previous_load, 1),
        "targetWeekLoad": round(target_load, 1),
        "rampRate": ramp_rate,
        "recentQualityMix": quality_counts,
        "weeklyLoads": weekly_loads,
        "signals": signals[:4],
    }


def recent_weekly_loads(conn: sqlite3.Connection, weeks: int = 8) -> list[dict[str, Any]]:
    today = date.today()
    current_start, _ = week_bounds(today)
    loads: list[dict[str, Any]] = []
    for index in range(weeks):
        start = current_start - timedelta(days=7 * index)
        end = start + timedelta(days=7)
        loads.append(
            {
                "weekStart": start.isoformat(),
                "load": round(weekly_load_between(conn, start, end), 1),
            }
        )
    return loads


def target_weekly_load(
    weekly_loads: list[dict[str, Any]],
    target_week_start: date,
    settings: dict[str, Any],
) -> float:
    previous_loads = [
        float(item["load"])
        for item in weekly_loads
        if parse_iso_date(item["weekStart"]) and parse_iso_date(item["weekStart"]) < target_week_start and float(item["load"]) > 0
    ][:4]
    default_load = settings["weeklyRunDays"] * 33.0
    baseline = mean(previous_loads) or default_load
    previous = previous_loads[0] if previous_loads else baseline
    week_index = training_week_index(settings, target_week_start)
    goal = parse_iso_date(settings["goalDate"]) or target_week_start
    days_until_goal = (goal - target_week_start).days

    if days_until_goal <= 10:
        return max(default_load * 0.35, baseline * 0.52)
    if days_until_goal <= 21:
        return max(default_load * 0.45, baseline * 0.68)
    if week_index % 4 == 3:
        return max(default_load * 0.55, baseline * 0.74)
    return min(max(default_load * 0.8, baseline * 1.08), previous * 1.15 if previous > 0 else baseline * 1.08)


def weekly_summary(conn: sqlite3.Connection) -> dict[str, Any]:
    start, end = week_bounds()
    prev_start = start - timedelta(days=7)

    def between(begin: date, finish: date) -> list[sqlite3.Row]:
        return conn.execute(
            "select * from runs where date >= ? and date < ? order by date",
            (begin.isoformat(), finish.isoformat()),
        ).fetchall()

    current = between(start, end)
    previous = between(prev_start, start)
    current_distance = sum(float(row["distance_km"]) for row in current)
    previous_distance = sum(float(row["distance_km"]) for row in previous)
    current_load = weekly_load_between(conn, start, end)
    previous_load = weekly_load_between(conn, prev_start, start)

    hard_rows = conn.execute(
        """
        select * from planned_workouts
        where date >= ? and date < ?
          and status = 'completed'
          and type in (
              'tempo',
              'cruise_intervals',
              'three_k_intervals',
              'three_k_benchmark',
              'five_k_intervals',
              'short_reps',
              'race_tuneup',
              'five_k_time_trial'
          )
        """,
        (start.isoformat(), end.isoformat()),
    ).fetchall()

    return {
        "weekStart": start.isoformat(),
        "runCount": len(current),
        "distanceKm": round(current_distance, 2),
        "previousDistanceKm": round(previous_distance, 2),
        "trainingLoad": round(current_load, 1),
        "previousTrainingLoad": round(previous_load, 1),
        "hardWorkoutCount": len(hard_rows),
    }


def last_run_days(conn: sqlite3.Connection) -> int | None:
    row = conn.execute("select date from runs order by date desc limit 1").fetchone()
    if not row:
        return None
    run_day = parse_iso_date(row["date"])
    if not run_day:
        return None
    return max(0, (date.today() - run_day).days)


def last_hard_days(conn: sqlite3.Connection) -> int | None:
    row = conn.execute(
        """
        select date from planned_workouts
        where status = 'completed'
          and type in (
              'tempo',
              'cruise_intervals',
              'three_k_intervals',
              'three_k_benchmark',
              'five_k_intervals',
              'short_reps',
              'race_tuneup',
              'five_k_time_trial'
          )
        order by date desc
        limit 1
        """
    ).fetchone()
    if not row:
        return None
    workout_day = parse_iso_date(row["date"])
    if not workout_day:
        return None
    return max(0, (date.today() - workout_day).days)


def training_week_index(settings: dict[str, Any], target_day: date | None = None) -> int:
    start = parse_iso_date(settings.get("trainingStartDate")) or date.today()
    anchor = target_day or date.today()
    return max(0, (anchor - start).days // 7)


def is_last_selected_run_day(today_name: str, run_days: list[str]) -> bool:
    selected_indexes = [WEEKDAY_ORDER.index(day) for day in run_days if day in WEEKDAY_ORDER]
    if not selected_indexes or today_name not in WEEKDAY_ORDER:
        return False
    return WEEKDAY_ORDER.index(today_name) == max(selected_indexes)


def seconds_to_pace_label(sec_per_km: float) -> str:
    total = int(round(sec_per_km))
    minutes, seconds = divmod(total, 60)
    return f"{minutes}:{seconds:02d}/km"


def pace_target_label(zone: dict[str, Any]) -> str:
    fast = zone["fastSecPerKm"]
    slow = zone["slowSecPerKm"]
    if fast == slow:
        return seconds_to_pace_label(fast)
    return f"{seconds_to_pace_label(fast)}-{seconds_to_pace_label(slow)}"


def offset_pace_target_label(base_sec_per_km: float, fast_offset_sec: float, slow_offset_sec: float) -> str:
    fast = max(1.0, base_sec_per_km + fast_offset_sec)
    slow = max(fast, base_sec_per_km + slow_offset_sec)
    if round(fast) == round(slow):
        return seconds_to_pace_label(fast)
    return f"{seconds_to_pace_label(fast)}-{seconds_to_pace_label(slow)}"


def segment(
    label: str,
    duration_min: float | None = None,
    distance_km: float | None = None,
    repeat_count: int | None = None,
    estimated_distance_min_km: float | None = None,
    estimated_distance_max_km: float | None = None,
    target: str | None = None,
) -> dict[str, Any]:
    return {
        "label": label,
        "durationMin": duration_min,
        "distanceKm": distance_km,
        "repeatCount": repeat_count,
        "estimatedDistanceMinKm": estimated_distance_min_km,
        "estimatedDistanceMaxKm": estimated_distance_max_km,
        "target": target,
    }


def estimated_distance_range(
    duration_min: float,
    zone: dict[str, Any],
    repeat_count: int = 1,
) -> tuple[float, float]:
    total_seconds = duration_min * 60 * repeat_count
    fast = float(zone["fastSecPerKm"])
    slow = float(zone["slowSecPerKm"])
    min_km = total_seconds / max(slow, 1)
    max_km = total_seconds / max(fast, 1)
    return round(min_km, 2), round(max_km, 2)


def time_segment(
    label: str,
    duration_min: float,
    zone: dict[str, Any],
    target: str,
    repeat_count: int | None = None,
) -> dict[str, Any]:
    min_km, max_km = estimated_distance_range(duration_min, zone, repeat_count or 1)
    return segment(
        label,
        duration_min=duration_min,
        repeat_count=repeat_count,
        estimated_distance_min_km=min_km,
        estimated_distance_max_km=max_km,
        target=target,
    )


def distance_segment(
    label: str,
    distance_km: float,
    target: str,
    repeat_count: int | None = None,
) -> dict[str, Any]:
    total_distance = distance_km * (repeat_count or 1)
    return segment(
        label,
        distance_km=distance_km,
        repeat_count=repeat_count,
        estimated_distance_min_km=round(total_distance, 2),
        estimated_distance_max_km=round(total_distance, 2),
        target=target,
    )


def base_workout(
    workout_type: str,
    title: str,
    reason: str,
    segments: list[dict[str, Any]],
    watch_steps: list[str],
    workout_date: date | None = None,
) -> dict[str, Any]:
    target_date = workout_date or date.today()
    return {
        "id": run_id(target_date.isoformat(), workout_type, title),
        "date": target_date.isoformat(),
        "type": workout_type,
        "title": title,
        "reason": reason,
        "segments": segments,
        "watchSteps": watch_steps,
        "status": "planned",
        "outcome": None,
        "completedAt": None,
    }


def build_workout(
    kind: str,
    reason: str,
    zones: dict[str, Any],
    week_index: int,
    workout_date: date | None = None,
) -> dict[str, Any]:
    easy = pace_target_label(zones["easy"])
    recovery_zone = zones["recovery"]
    recovery = "No pace target; keep it conversational"
    tempo = pace_target_label(zones["tempo"])
    intervals = pace_target_label(zones["interval"])
    short_reps = pace_target_label(zones["shortRep"])
    five_k = pace_target_label(zones["fiveK"])
    five_k_pace_sec = float(zones["estimated5kPaceSecPerKm"])
    three_k = offset_pace_target_label(five_k_pace_sec, -20, -10)
    progression_slot = week_index % 4

    if kind == "rest":
        return base_workout(
            "rest",
            "Rest or easy walk",
            reason,
            [segment("Optional walk or mobility", duration_min=20, target="Keep it easy")],
            ["No Apple Watch custom workout needed today."],
            workout_date,
        )

    if kind == "recovery":
        return base_workout(
            "recovery",
            "Recovery run",
            reason,
            [time_segment("Very easy run", 25, recovery_zone, recovery)],
            [
                "Apple Watch -> Workout -> Outdoor Run.",
                "Use an open goal or set Time to 25:00.",
                "Expected distance is shown in the app; keep effort easier than the pace if needed.",
                "Ignore pace alerts; stop if pain changes your stride.",
            ],
            workout_date,
        )

    if kind == "easy":
        minutes = 35 if progression_slot != 3 else 30
        return base_workout(
            "easy",
            "Easy aerobic run",
            reason,
            [time_segment("Easy run", minutes, zones["easy"], easy)],
            [
                "Apple Watch -> Workout -> Outdoor Run.",
                f"Set Time to {minutes}:00.",
                "Use the estimated distance as context, not a target you must force.",
                f"Optional pace alert: {easy}.",
            ],
            workout_date,
        )

    if kind == "long":
        minutes = [50, 55, 60, 45][progression_slot]
        return base_workout(
            "long",
            "Long easy run",
            reason,
            [time_segment("Long easy run", minutes, zones["easy"], easy)],
            [
                "Apple Watch -> Workout -> Outdoor Run.",
                f"Set Time to {minutes}:00.",
                "Expected distance is shown in the app based on the easy pace range.",
                f"Keep the whole run in the easy range: {easy}.",
            ],
            workout_date,
        )

    if kind == "tempo":
        tempo_minutes = [15, 20, 25, 15][progression_slot]
        return base_workout(
            "tempo",
            "Tempo run",
            reason,
            [
                time_segment("Warmup", 10, zones["easy"], easy),
                time_segment("Tempo", tempo_minutes, zones["tempo"], tempo),
                time_segment("Cooldown", 10, zones["easy"], easy),
            ],
            [
                "Apple Watch -> Workout -> Outdoor Run -> Custom -> Create Workout.",
                "Add Warmup: Time 10:00, easy.",
                f"Add Work: Time {tempo_minutes}:00, pace alert {tempo}.",
                "Add Cooldown: Time 10:00, easy.",
            ],
            workout_date,
        )

    if kind == "cruise_intervals":
        reps = [3, 4, 5, 3][progression_slot]
        return base_workout(
            "cruise_intervals",
            "Cruise intervals",
            reason,
            [
                time_segment("Warmup", 10, zones["easy"], easy),
                time_segment(f"{reps} x 5 min tempo", 5, zones["tempo"], tempo, repeat_count=reps),
                time_segment("Recoveries", 1.5, recovery_zone, "90 sec easy jog after each rep", repeat_count=reps),
                time_segment("Cooldown", 10, zones["easy"], easy),
            ],
            [
                "Apple Watch -> Workout -> Outdoor Run -> Custom -> Create Workout.",
                "Add Warmup: Time 10:00.",
                f"Add Work: Time 5:00, pace alert {tempo}.",
                "Add Recovery: Time 1:30.",
                f"Set Repeats: {reps}.",
                "Add Cooldown: Time 10:00.",
            ],
            workout_date,
        )

    if kind == "three_k_intervals":
        reps = [6, 7, 6, 5][progression_slot]
        work_distance = [0.5, 0.5, 0.6, 0.4][progression_slot]
        recovery_seconds = 90 if progression_slot != 2 else 120
        recovery_minutes = recovery_seconds / 60
        recovery_watch_time = "1:30" if recovery_seconds == 90 else "2:00"
        return base_workout(
            "three_k_intervals",
            "3K pace intervals",
            reason,
            [
                time_segment("Warmup", 12, zones["easy"], easy),
                distance_segment(
                    f"{reps} x {int(work_distance * 1000)}m",
                    work_distance,
                    three_k,
                    repeat_count=reps,
                ),
                time_segment(
                    "Recoveries",
                    recovery_minutes,
                    recovery_zone,
                    f"{recovery_seconds} sec easy jog after each rep",
                    repeat_count=reps,
                ),
                time_segment("Cooldown", 10, zones["easy"], easy),
            ],
            [
                "Apple Watch -> Workout -> Outdoor Run -> Custom -> Create Workout.",
                "Add Warmup: Time 12:00.",
                f"Add Work: Distance {work_distance:.2f} km, pace alert {three_k}.",
                f"Add Recovery: Time {recovery_watch_time}.",
                f"Set Repeats: {reps}.",
                "Add Cooldown: Time 10:00.",
            ],
            workout_date,
        )

    if kind == "three_k_benchmark":
        return base_workout(
            "three_k_benchmark",
            "3K benchmark",
            reason,
            [
                time_segment("Warmup", 12, zones["easy"], easy),
                time_segment("Strides", 20 / 60, zones["shortRep"], "20 sec quick, relaxed; full easy jog reset", repeat_count=4),
                distance_segment(
                    "3K benchmark",
                    3.0,
                    f"Hard and even. Open near {five_k}; close toward {three_k} if controlled.",
                ),
                time_segment("Cooldown", 10, zones["easy"], easy),
            ],
            [
                "Apple Watch -> Workout -> Outdoor Run -> Custom -> Create Workout.",
                "Add Warmup: Time 12:00.",
                "Optional: add 4 x 0:20 strides with easy recovery before the work block.",
                f"Add Work: Distance 3.00 km. Start near {five_k}; only press harder after halfway.",
                "Add Cooldown: Time 10:00.",
            ],
            workout_date,
        )

    if kind == "five_k_intervals":
        reps = [4, 5, 6, 4][progression_slot]
        return base_workout(
            "five_k_intervals",
            "5K interval session",
            reason,
            [
                time_segment("Warmup", 10, zones["easy"], easy),
                distance_segment(f"{reps} x 800m", 0.8, f"{intervals} to {five_k}", repeat_count=reps),
                time_segment("Recoveries", 2, recovery_zone, "2 min easy jog after each rep", repeat_count=reps),
                time_segment("Cooldown", 10, zones["easy"], easy),
            ],
            [
                "Apple Watch -> Workout -> Outdoor Run -> Custom -> Create Workout.",
                "Add Warmup: Time 10:00.",
                f"Add Work: Distance 0.80 km, pace alert {intervals}.",
                "Add Recovery: Time 2:00.",
                f"Set Repeats: {reps}.",
                "Add Cooldown: Time 10:00.",
            ],
            workout_date,
        )

    if kind == "five_k_time_trial":
        return base_workout(
            "five_k_time_trial",
            "5K goal check",
            reason,
            [
                time_segment("Warmup", 12, zones["easy"], easy),
                time_segment("Strides", 20 / 60, zones["shortRep"], "20 sec quick, relaxed; full easy jog reset", repeat_count=4),
                distance_segment(
                    "5K goal check",
                    5.0,
                    f"Even hard effort. Start around {five_k}; avoid sprinting the first kilometer.",
                ),
                time_segment("Cooldown", 10, zones["easy"], easy),
            ],
            [
                "Apple Watch -> Workout -> Outdoor Run -> Custom -> Create Workout.",
                "Add Warmup: Time 12:00.",
                "Optional: add 4 x 0:20 strides with easy recovery before the work block.",
                f"Add Work: Distance 5.00 km, pace alert {five_k}.",
                "Add Cooldown: Time 10:00.",
            ],
            workout_date,
        )

    if kind == "short_reps":
        reps = 8 if progression_slot != 3 else 6
        return base_workout(
            "short_reps",
            "Short reps",
            reason,
            [
                time_segment("Warmup", 10, zones["easy"], easy),
                distance_segment(f"{reps} x 400m", 0.4, short_reps, repeat_count=reps),
                distance_segment("Recoveries", 0.2, "200m easy jog after each rep", repeat_count=reps),
                time_segment("Cooldown", 10, zones["easy"], easy),
            ],
            [
                "Apple Watch -> Workout -> Outdoor Run -> Custom -> Create Workout.",
                "Add Warmup: Time 10:00.",
                f"Add Work: Distance 0.40 km, pace alert {short_reps}.",
                "Add Recovery: Distance 0.20 km.",
                f"Set Repeats: {reps}.",
                "Add Cooldown: Time 10:00.",
            ],
            workout_date,
        )

    if kind == "race_tuneup":
        return base_workout(
            "race_tuneup",
            "Light 5K tune-up",
            reason,
            [
                time_segment("Warmup", 10, zones["easy"], easy),
                time_segment("3 x 3 min at 5K pace", 3, zones["fiveK"], five_k, repeat_count=3),
                time_segment("Recoveries", 2, recovery_zone, "2 min easy jog", repeat_count=3),
                time_segment("Cooldown", 10, zones["easy"], easy),
            ],
            [
                "Apple Watch -> Workout -> Outdoor Run -> Custom -> Create Workout.",
                "Add Warmup: Time 10:00.",
                f"Add Work: Time 3:00, pace alert {five_k}.",
                "Add Recovery: Time 2:00.",
                "Set Repeats: 3.",
                "Add Cooldown: Time 10:00.",
            ],
            workout_date,
        )

    return build_workout("easy", reason, zones, week_index, workout_date)


def is_benchmark_week(days_until_goal: int, week_index: int) -> bool:
    return days_until_goal > 21 and week_index > 0 and week_index % 6 == 2


def pick_quality_kind(days_until_goal: int, week_index: int) -> str:
    slot = week_index % 4
    if days_until_goal < 0:
        return "easy"
    if is_benchmark_week(days_until_goal, week_index):
        return "three_k_benchmark"
    if days_until_goal <= 10:
        return "five_k_time_trial"
    if days_until_goal <= 14:
        return "race_tuneup"
    if days_until_goal <= 45:
        return {
            0: "five_k_intervals",
            1: "three_k_intervals",
            2: "five_k_intervals",
            3: "race_tuneup",
        }[slot]
    if days_until_goal <= 90:
        return {
            0: "cruise_intervals",
            1: "five_k_intervals",
            2: "three_k_intervals",
            3: "tempo",
        }[slot]
    return {
        0: "tempo",
        1: "short_reps",
        2: "cruise_intervals",
        3: "tempo",
    }[slot]


def pick_second_quality_kind(main_quality: str, days_until_goal: int, week_index: int) -> str:
    if main_quality in {"three_k_benchmark", "five_k_time_trial"}:
        return "easy"
    if days_until_goal <= 21:
        return "easy"
    if days_until_goal <= 60:
        return "tempo" if main_quality != "tempo" else "short_reps"
    if main_quality in {"five_k_intervals", "three_k_intervals", "short_reps"}:
        return "tempo"
    return "short_reps" if week_index % 2 == 0 else "tempo"


def selected_run_day_position(target_day: date, run_days: list[str]) -> tuple[int, int] | None:
    ordered = [day for day in WEEKDAY_ORDER if day in run_days]
    today_name = target_day.strftime("%A")
    if today_name not in ordered:
        return None
    return ordered.index(today_name), len(ordered)


def choose_future_workout_kind(
    settings: dict[str, Any],
    target_day: date,
    goal: date,
) -> tuple[str, str]:
    position = selected_run_day_position(target_day, settings["runDays"])
    if position is None:
        return "rest", f"{target_day.strftime('%A')} is not one of your selected run days."

    run_day_index, run_day_count = position
    week_index = training_week_index(settings, target_day)
    days_until_goal = (goal - target_day).days
    deload = week_index % 4 == 3
    max_hard = 1 if run_day_count <= 3 or deload else 2
    reason_prefix = "Deload week: " if deload else ""

    if days_until_goal < 0:
        return "easy", reason_prefix + "The August goal window has passed, so this returns to maintenance training."

    if days_until_goal <= 10:
        return "five_k_time_trial", reason_prefix + "Near the goal date, so this schedules a controlled 5K goal check."

    if run_day_count == 1:
        if week_index % 2 == 0:
            return pick_quality_kind(days_until_goal, week_index), reason_prefix + "Your only selected run day gets the weekly quality stimulus."
        return "long", reason_prefix + "Your only selected run day gets the aerobic endurance stimulus."

    if run_day_index == run_day_count - 1:
        return "long", reason_prefix + "Last selected run day of the week is reserved for the long easy run."

    if run_day_index == 0:
        return pick_quality_kind(days_until_goal, week_index), reason_prefix + "First selected run day of the week gets the main quality workout."

    if max_hard >= 2 and run_day_count >= 4 and run_day_index == run_day_count - 2:
        quality_kind = pick_quality_kind(days_until_goal, week_index)
        second_quality = pick_second_quality_kind(quality_kind, days_until_goal, week_index)
        return second_quality, reason_prefix + "Four-plus run days allow a second controlled quality stimulus."

    return "easy", reason_prefix + "This fills the week with low-stress aerobic volume."


def is_hard_kind(kind: str) -> bool:
    return kind in HARD_WORKOUT_TYPES


def workout_load_estimate(kind: str, week_index: int) -> float:
    slot = week_index % 4
    if kind == "rest":
        return 0.0
    if kind == "recovery":
        return 16.0
    if kind == "easy":
        return 23.0 if slot == 3 else 27.0
    if kind == "long":
        return [39.0, 43.0, 47.0, 34.0][slot]
    if kind == "tempo":
        return [44.0, 50.0, 56.0, 41.0][slot]
    if kind == "cruise_intervals":
        return [47.0, 54.0, 61.0, 44.0][slot]
    if kind == "three_k_intervals":
        return [55.0, 62.0, 68.0, 48.0][slot]
    if kind == "three_k_benchmark":
        return 58.0
    if kind == "five_k_intervals":
        return [54.0, 63.0, 72.0, 51.0][slot]
    if kind == "short_reps":
        return 50.0 if slot != 3 else 42.0
    if kind == "race_tuneup":
        return 38.0
    if kind == "five_k_time_trial":
        return 76.0
    return 27.0


def sequence_of_length(values: list[str], length: int) -> list[str]:
    if length <= 0:
        return []
    if len(values) >= length:
        return values[:length]
    return values + ["easy"] * (length - len(values))


def candidate_week_sequences(
    run_count: int,
    main_quality: str,
    second_quality: str,
    week_index: int,
    days_until_goal: int,
    freshness_label: str,
) -> list[list[str]]:
    if run_count <= 0:
        return []

    deload = week_index % 4 == 3
    if days_until_goal < 0:
        if run_count == 1:
            return [["easy"]]
        return [sequence_of_length(["easy", "recovery", "long"], run_count)]
    if days_until_goal <= 3:
        return [
            sequence_of_length(["five_k_time_trial", "recovery", "easy"], run_count),
            sequence_of_length(["easy", "five_k_time_trial", "recovery"], run_count),
        ]
    if days_until_goal <= 10:
        return [
            sequence_of_length(["five_k_time_trial", "recovery", "easy", "easy"], run_count),
            sequence_of_length(["race_tuneup", "easy", "five_k_time_trial", "recovery"], run_count),
        ]

    if freshness_label == "fatigued":
        return [
            sequence_of_length(["easy", "recovery", "long"], run_count),
            sequence_of_length(["recovery", "easy", "long"], run_count),
        ]

    if run_count == 1:
        return [[main_quality], ["long"], ["easy"]]
    if run_count == 2:
        return [[main_quality, "long"], ["easy", "long"], [main_quality, "easy"]]
    if run_count == 3:
        sequences = [
            [main_quality, "easy", "long"],
            ["easy", main_quality, "long"],
            [main_quality, "recovery", "long"],
            ["easy", "easy", "long"],
        ]
        if main_quality == "three_k_benchmark":
            sequences.append([main_quality, "recovery", "easy"])
        return sequences if not deload else [[main_quality, "easy", "long"], ["easy", "recovery", "long"]]

    base = [main_quality, "easy", second_quality, "long"]
    if run_count > 4:
        base = [main_quality, "easy", second_quality] + ["easy"] * (run_count - 4) + ["long"]
    sequences = [
        base,
        sequence_of_length([main_quality, "easy", "easy", "long"], run_count),
        sequence_of_length(["easy", main_quality, "easy", second_quality, "long"], run_count),
        sequence_of_length([main_quality, "recovery", "easy", "long"], run_count),
    ]
    if deload:
        sequences = [
            sequence_of_length([main_quality, "easy", "recovery", "long"], run_count),
            sequence_of_length(["easy", "recovery", "easy", "long"], run_count),
        ]
    return sequences


def score_week_sequence(
    sequence: list[str],
    run_dates: list[date],
    *,
    target_load: float,
    actual_load: float,
    week_index: int,
    settings: dict[str, Any],
    days_until_goal: int,
    freshness_label: str,
    main_quality: str,
) -> tuple[float, list[str]]:
    planned_load = sum(workout_load_estimate(kind, week_index) for kind in sequence)
    total_load = actual_load + planned_load
    max_hard = 1 if len(settings["runDays"]) <= 3 or week_index % 4 == 3 or freshness_label == "fatigued" else 2
    hard_indexes = [index for index, kind in enumerate(sequence) if is_hard_kind(kind)]
    hard_count = len(hard_indexes)
    long_count = sequence.count("long")
    score = 100.0
    notes: list[str] = []

    if target_load > 0:
        load_error = abs(total_load - target_load) / target_load
        score -= min(42, load_error * 55)
        notes.append(f"target load {round(target_load)}, planned {round(total_load)}")

    if hard_count > max_hard:
        score -= (hard_count - max_hard) * 28
        notes.append("hard-workout cap applied")
    elif hard_count:
        score += 8
    elif len(sequence) >= 2 and days_until_goal > 21 and week_index % 4 != 3 and freshness_label != "fatigued":
        score -= 22
        notes.append("keeps one quality stimulus in build weeks")

    for left, right in zip(hard_indexes, hard_indexes[1:]):
        if (run_dates[right] - run_dates[left]).days < 2:
            score -= 24
            notes.append("avoids back-to-back hard days")

    if len(sequence) >= 2 and long_count == 0 and days_until_goal > 21:
        score -= 16
    elif long_count:
        score += 7

    if main_quality in sequence and days_until_goal > 10 and freshness_label != "fatigued":
        score += 9
    if "three_k_benchmark" in sequence:
        score += 4
        notes.append("uses a scheduled 3K benchmark")
    if days_until_goal <= 60 and any(kind in sequence for kind in ("five_k_intervals", "three_k_intervals")):
        score += 6
        notes.append("prioritizes 5K-specific speed")
    if sequence.count("easy") + sequence.count("recovery") >= max(1, len(sequence) - hard_count - long_count):
        score += 5

    if target_load > 0 and total_load > target_load * 1.15:
        score -= 25
        notes.append("caps load increase")
    if freshness_label == "fatigued" and hard_count:
        score -= 24
        notes.append("fatigue limits intensity")

    return score, notes[:3]


def optimizer_reason(
    kind: str,
    score: float,
    notes: list[str],
    week_index: int,
    freshness_label: str,
) -> str:
    phase = "deload" if week_index % 4 == 3 else "build"
    role = {
        "recovery": "This keeps movement low-stress while fatigue normalizes.",
        "easy": "This adds aerobic volume without pushing the load ceiling.",
        "long": "This supplies the week's endurance stimulus while staying easy.",
        "tempo": "This targets threshold fitness for a faster 5K without full race effort.",
        "cruise_intervals": "This builds threshold fitness in controlled chunks.",
        "three_k_intervals": "This trains VO2 max and speed endurance slightly faster than 5K pace.",
        "three_k_benchmark": "This checks high-end aerobic fitness without the fatigue of an all-out 5K.",
        "five_k_intervals": "This is the main 5K-specific VO2/race-pace stimulus.",
        "short_reps": "This improves speed economy without a long sustained hard effort.",
        "race_tuneup": "This keeps 5K rhythm sharp while reducing total load.",
        "five_k_time_trial": "This is the goal-check effort for measuring whether the 25:00 5K target is there.",
    }.get(kind, "This is the best fit for the current training constraints.")
    note_text = "; ".join(notes)
    freshness_text = f" Freshness is {freshness_label}."
    return f"Optimized {phase} week, score {round(score)}. {role}{freshness_text} {note_text}.".strip()


def optimized_week_plan(
    settings: dict[str, Any],
    run_dates: list[date],
    estimate: dict[str, Any],
    target_load: float,
    actual_load: float,
    training_status: dict[str, Any],
) -> tuple[list[dict[str, Any]], float]:
    if not run_dates:
        return [], actual_load

    goal = parse_iso_date(settings["goalDate"]) or run_dates[0]
    week_index = training_week_index(settings, run_dates[0])
    days_until_goal = (goal - run_dates[0]).days
    main_quality = pick_quality_kind(days_until_goal, week_index)
    second_quality = pick_second_quality_kind(main_quality, days_until_goal, week_index)
    freshness_label = training_status.get("freshnessLabel", "balanced")
    candidates = candidate_week_sequences(
        len(run_dates),
        main_quality,
        second_quality,
        week_index,
        days_until_goal,
        freshness_label,
    )
    scored = [
        (
            *score_week_sequence(
                sequence,
                run_dates,
                target_load=target_load,
                actual_load=actual_load,
                week_index=week_index,
                settings=settings,
                days_until_goal=days_until_goal,
                freshness_label=freshness_label,
                main_quality=main_quality,
            ),
            sequence,
        )
        for sequence in candidates
    ]
    best_score, notes, best_sequence = max(scored, key=lambda item: item[0])
    workouts: list[dict[str, Any]] = []
    planned_load = 0.0

    for workout_date, kind in zip(run_dates, best_sequence):
        planned_5k_sec = planned_5k_for_date(settings, estimate, workout_date)
        zones = pace_zones(planned_5k_sec)
        load_estimate = workout_load_estimate(kind, week_index)
        planned_load += load_estimate
        workout = build_workout(
            kind,
            optimizer_reason(kind, best_score, notes, week_index, freshness_label),
            zones,
            week_index,
            workout_date,
        )
        workout["trainingLoadEstimate"] = round(load_estimate, 1)
        workout["optimizerScore"] = round(best_score, 1)
        workout["paceBasis5kSec"] = planned_5k_sec
        workout["paceBasisLabel"] = pace_basis_note(settings, estimate, workout_date, planned_5k_sec)
        workout["optimizerNotes"] = [pace_basis_note(settings, estimate, workout_date, planned_5k_sec), *notes]
        workouts.append(workout)

    return workouts, actual_load + planned_load


def future_planned_workouts(
    settings: dict[str, Any],
    estimate: dict[str, Any],
    horizon_days: int,
    training_status: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    today = date.today()
    goal = parse_iso_date(settings["goalDate"]) or today
    workouts: list[dict[str, Any]] = []
    training_status = training_status or {}
    projected_weekly_loads = list(training_status.get("weeklyLoads") or [])
    current_week_start, _ = week_bounds(today)
    dates_by_week: dict[str, list[date]] = {}

    for offset in range(max(0, horizon_days) + 1):
        target_day = today + timedelta(days=offset)
        if target_day.strftime("%A") not in settings["runDays"]:
            continue
        week_start, _ = week_bounds(target_day)
        dates_by_week.setdefault(week_start.isoformat(), []).append(target_day)

    for week_key in sorted(dates_by_week):
        week_start = date.fromisoformat(week_key)
        actual_load = training_status.get("currentWeekLoad", 0.0) if week_start == current_week_start else 0.0
        target_load = target_weekly_load(projected_weekly_loads, week_start, settings)
        week_workouts, projected_load = optimized_week_plan(
            settings,
            dates_by_week[week_key],
            estimate,
            target_load,
            float(actual_load or 0.0),
            training_status,
        )
        workouts.extend(week_workouts)
        projected_weekly_loads = [
            item for item in projected_weekly_loads if item.get("weekStart") != week_key
        ]
        projected_weekly_loads.insert(0, {"weekStart": week_key, "load": round(projected_load, 1)})

    return workouts


def choose_workout(
    conn: sqlite3.Connection,
    estimate: dict[str, Any],
    training_status: dict[str, Any] | None = None,
) -> dict[str, Any]:
    settings = typed_settings(conn)
    summary = weekly_summary(conn)
    zones = pace_zones(int(estimate["estimated5kSec"]))
    today = date.today()
    goal = parse_iso_date(settings["goalDate"]) or today
    days_until_goal = (goal - today).days
    week_index = training_week_index(settings)
    deload = week_index % 4 == 3
    max_runs = min(settings["weeklyRunDays"], settings["maxWeeklyRuns"])
    days_since_run = last_run_days(conn)
    days_since_hard = last_hard_days(conn)
    today_name = today.strftime("%A")
    run_days = settings["runDays"]

    reason_bits: list[str] = []
    max_hard = 1 if settings["weeklyRunDays"] <= 3 else 2
    if deload:
        max_hard = 1
        reason_bits.append("This is a deload week, so volume stays controlled.")

    if today_name not in run_days:
        return save_planned_workout(
            conn,
            build_workout(
                "rest",
                f"{today_name} is not one of your selected run days.",
                zones,
                week_index,
            ),
        )

    if days_since_run == 0:
        return save_planned_workout(
            conn,
            build_workout(
                "rest",
                "You already have a run logged today.",
                zones,
                week_index,
            ),
        )

    if summary["runCount"] >= max_runs:
        return save_planned_workout(
            conn,
            build_workout(
                "rest",
                f"You already logged {summary['runCount']} runs this week, which meets your weekly cap.",
                zones,
                week_index,
            ),
        )

    if summary["previousDistanceKm"] > 0:
        allowed = summary["previousDistanceKm"] * 1.15
        if summary["distanceKm"] >= allowed:
            return save_planned_workout(
                conn,
                build_workout(
                    "easy",
                    "This week's volume is already near the 10-15% progression limit, so intensity stays easy.",
                    zones,
                    week_index,
            ),
        )

    generated = future_planned_workouts(settings, estimate, 14, training_status)
    today_plan = next((workout for workout in generated if workout["date"] == today.isoformat()), None)
    if today_plan:
        if reason_bits:
            today_plan["reason"] = " ".join(reason_bits + [today_plan["reason"]])
        return save_planned_workout(
            conn,
            today_plan,
        )

    if days_since_run == 1:
        return save_planned_workout(
            conn,
            build_workout(
                "recovery",
                "You ran yesterday, so this is intentionally low stress.",
                zones,
                week_index,
            ),
        )

    return save_planned_workout(
        conn,
        build_workout(
            "easy",
            "The week needs aerobic volume and today is clear for an easy run.",
            zones,
            week_index,
        ),
    )


def save_planned_workout(conn: sqlite3.Connection, workout: dict[str, Any]) -> dict[str, Any]:
    existing = conn.execute(
        "select status, outcome, completed_at from planned_workouts where date = ?",
        (workout["date"],),
    ).fetchone()

    status = existing["status"] if existing else workout.get("status", "planned")
    outcome = existing["outcome"] if existing else None
    completed_at = existing["completed_at"] if existing else None
    workout["status"] = status
    workout["outcome"] = outcome
    workout["completedAt"] = completed_at

    conn.execute(
        """
        insert into planned_workouts (
            id, date, type, title, reason, workout_json, status, outcome, generated_at, completed_at
        )
        values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        on conflict(date) do update set
            id = excluded.id,
            type = excluded.type,
            title = excluded.title,
            reason = excluded.reason,
            workout_json = excluded.workout_json,
            status = excluded.status,
            outcome = excluded.outcome,
            generated_at = excluded.generated_at,
            completed_at = excluded.completed_at
        """,
        (
            workout["id"],
            workout["date"],
            workout["type"],
            workout["title"],
            workout["reason"],
            json.dumps(workout),
            status,
            outcome,
            now_iso(),
            completed_at,
        ),
    )
    conn.commit()
    return workout


def row_to_planned_workout(row: sqlite3.Row) -> dict[str, Any]:
    try:
        workout = json.loads(row["workout_json"])
    except json.JSONDecodeError:
        workout = {
            "id": row["id"],
            "date": row["date"],
            "type": row["type"],
            "title": row["title"],
            "reason": row["reason"],
            "segments": [],
            "watchSteps": [],
        }

    workout["id"] = row["id"]
    workout["date"] = row["date"]
    workout["type"] = row["type"]
    workout["title"] = row["title"]
    workout["reason"] = row["reason"]
    workout["status"] = row["status"]
    workout["outcome"] = row["outcome"]
    workout["completedAt"] = row["completed_at"]
    return workout


def planned_workouts(conn: sqlite3.Connection, limit: int = 180) -> list[dict[str, Any]]:
    rows = conn.execute(
        "select * from planned_workouts order by date desc limit ?",
        (limit,),
    ).fetchall()
    return [row_to_planned_workout(row) for row in rows]


def calendar_planned_workouts(
    conn: sqlite3.Connection,
    settings: dict[str, Any],
    estimate: dict[str, Any],
    training_status: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    today = date.today()
    goal = parse_iso_date(settings["goalDate"]) or today
    horizon_days = min(180, max(42, (goal - today).days + 14))
    generated = future_planned_workouts(settings, estimate, horizon_days, training_status)
    saved = planned_workouts(conn, limit=365)

    by_date = {workout["date"]: workout for workout in generated}
    for workout in saved:
        if workout["status"] != "planned" or workout["date"] <= today.isoformat():
            by_date[workout["date"]] = workout

    return sorted(by_date.values(), key=lambda item: item["date"], reverse=True)


def best_efforts(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    targets = [
        ("1K", 1.0),
        ("1 mile", KM_PER_MILE),
        ("3K", 3.0),
        ("5K", 5.0),
    ]
    efforts: list[dict[str, Any]] = []
    runs = all_runs(conn)

    for label, target_km in targets:
        best: dict[str, Any] | None = None
        for run in runs:
            distance = float(run["distance_km"])
            duration = float(run["duration_sec"])
            if distance < target_km * 0.95:
                continue
            projected = duration * math.pow(target_km / distance, 1.06)
            candidate = {
                "label": label,
                "projectedSec": round(projected),
                "sourceDistanceKm": distance,
                "sourceDate": run["date"],
            }
            if best is None or candidate["projectedSec"] < best["projectedSec"]:
                best = candidate
        if best:
            efforts.append(best)
    return efforts


def estimate_history(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        "select * from fitness_estimates order by date desc limit 30"
    ).fetchall()
    return [
        {
            "date": row["date"],
            "estimated5kSec": row["estimated_5k_sec"],
            "method": row["method"],
            "confidence": row["confidence"],
        }
        for row in rows
    ]


def estimate_timeline(conn: sqlite3.Connection, target_km: float = 5.0) -> list[dict[str, Any]]:
    settings = typed_settings(conn)
    run_dates = sorted(
        {
            run_day
            for run_day in (parse_iso_date(row["date"]) for row in all_runs(conn))
            if run_day is not None
        }
    )
    if not run_dates:
        return []

    points: list[dict[str, Any]] = []

    for run_day in run_dates:
        lookback_days = TIMELINE_LOOKBACK_DAYS if target_km == 5.0 else SPEED_CAPABILITY_LOOKBACK_DAYS
        candidates = effort_candidates(conn, run_day, lookback_days=lookback_days)
        if not candidates:
            continue

        if target_km == 5.0:
            estimate = fitness_from_candidates(settings, candidates)
            estimated_sec = estimate["estimated5kSec"]
            source = next(
                (
                    candidate
                    for candidate in candidates
                    if candidate["runId"] == estimate["sourceRunId"]
                ),
                candidates[0],
            )
        else:
            estimate = target_distance_estimate(candidates, target_km, as_of=run_day)
            estimated_sec = estimate["estimatedSec"]
            if estimated_sec is None:
                continue
            source = {
                "date": estimate["sourceDate"],
                "distanceKm": estimate["sourceDistanceKm"],
            }

        points.append(
            {
                "date": run_day.isoformat(),
                "estimated5kSec": estimated_sec
                if target_km == 5.0
                else int(round(project_time(float(estimated_sec), target_km, 5.0))),
                "estimatedSec": estimated_sec,
                "estimateDistanceKm": target_km,
                "method": estimate["method"],
                "confidence": estimate["confidence"],
                "sourceRunId": estimate["sourceRunId"],
                "sourceDate": source["date"],
                "sourceDistanceKm": source["distanceKm"],
            }
        )

    return points[-80:]


def estimate_timelines(conn: sqlite3.Connection) -> dict[str, list[dict[str, Any]]]:
    return {
        "1": estimate_timeline(conn, 1.0),
        "3": estimate_timeline(conn, 3.0),
        "5": estimate_timeline(conn, 5.0),
    }

def get_state(_: dict[str, Any] | None = None) -> dict[str, Any]:
    with connect() as conn:
        estimate = recompute_fitness(conn)
        training_status = recompute_training_loads(conn, estimate)
        workout = choose_workout(conn, estimate, training_status)
        settings = typed_settings(conn)
        goal = parse_iso_date(settings["goalDate"]) or date.today()
        return {
            "settings": settings,
            "today": today_iso(),
            "daysUntilGoal": (goal - date.today()).days,
            "currentEstimate": estimate,
            "gapSec": int(estimate["estimated5kSec"]) - int(settings["goalTimeSec"]),
            "paceZones": pace_zones(int(estimate["estimated5kSec"])),
            "weeklySummary": weekly_summary(conn),
            "trainingStatus": training_status,
            "todayWorkout": workout,
            "runs": recent_runs(conn),
            "calendarRuns": calendar_runs(conn),
            "plannedWorkouts": calendar_planned_workouts(conn, settings, estimate, training_status),
            "fitnessHistory": estimate_history(conn),
            "estimateTimeline": estimate_timeline(conn),
            "estimateTimelines": estimate_timelines(conn),
            "bestEfforts": best_efforts(conn),
            "dbPath": str(DB_PATH),
        }


def save_settings(payload: dict[str, Any]) -> dict[str, Any]:
    mapping = {
        "goalTimeSec": "goal_time_sec",
        "goalDate": "goal_date",
        "current5kSec": "current_5k_sec",
        "units": "units",
        "trainingStartDate": "training_start_date",
    }

    with connect() as conn:
        for client_key, db_key in mapping.items():
            if client_key in payload:
                set_setting(conn, db_key, payload[client_key])
        if "runDays" in payload:
            run_days = [day for day in payload["runDays"] if day in WEEKDAY_ORDER]
            if run_days:
                set_setting(conn, "run_days", ",".join(run_days))
        conn.commit()
    return get_state()


def table_exists(conn: sqlite3.Connection, table: str) -> bool:
    row = conn.execute(
        "select name from sqlite_master where type = 'table' and name = ?",
        (table,),
    ).fetchone()
    return row is not None


def clear_import_files() -> int:
    removed = 0
    IMPORTS_DIR.mkdir(exist_ok=True)
    imports_root = IMPORTS_DIR.resolve()

    for item in IMPORTS_DIR.iterdir():
        resolved = item.resolve()
        try:
            resolved.relative_to(imports_root)
        except ValueError:
            continue

        if item.is_dir() and not item.is_symlink():
            shutil.rmtree(item)
        else:
            item.unlink(missing_ok=True)
        removed += 1

    return removed


def delete_all_data(payload: dict[str, Any]) -> dict[str, Any]:
    if payload.get("confirmation") != "DELETE":
        raise ValueError("Type DELETE to confirm deleting all local runner data.")

    tables_to_clear = [
        "runs",
        "training_loads",
        "fitness_estimates",
        "planned_workouts",
        "daily_checkins",
        "settings",
    ]
    deleted_tables: list[str] = []

    with connect() as conn:
        for table in tables_to_clear:
            if table_exists(conn, table):
                conn.execute(f"delete from {table}")
                deleted_tables.append(table)

        for key, value in default_settings().items():
            set_setting(conn, key, value)
        conn.commit()

    removed_imports = clear_import_files()
    state = get_state()
    state["lastAction"] = {
        "type": "delete_all_data",
        "deletedTables": deleted_tables,
        "importFilesDeleted": removed_imports,
    }
    return state


def add_manual_run(payload: dict[str, Any]) -> dict[str, Any]:
    run_date = payload.get("date") or today_iso()
    distance_km = coerce_float(payload.get("distanceKm"), 0) or 0
    duration_min = coerce_float(payload.get("durationMin"), 0) or 0
    workout_type = payload.get("workoutType") or "manual"
    notes = payload.get("notes") or ""
    source_id = run_id("manual", run_date, distance_km, duration_min, workout_type)

    with connect() as conn:
        inserted = insert_run(
            conn,
            source="manual",
            source_id=source_id,
            run_date=run_date,
            distance_km=distance_km,
            duration_sec=duration_min * 60,
            workout_type=workout_type,
            notes=notes,
        )
        conn.commit()

    state = get_state()
    state["lastAction"] = {
        "type": "add_manual_run",
        "inserted": inserted,
    }
    return state


def mark_workout_completed(payload: dict[str, Any]) -> dict[str, Any]:
    workout_date = payload.get("date") or today_iso()
    status = payload.get("status") or "completed"
    outcome = payload.get("outcome") or "completed"

    with connect() as conn:
        estimate = recompute_fitness(conn)
        choose_workout(conn, estimate)
        conn.execute(
            """
            update planned_workouts
            set status = ?, outcome = ?, completed_at = ?
            where date = ?
            """,
            (status, outcome, now_iso() if status == "completed" else None, workout_date),
        )
        conn.commit()
    return get_state()


def parse_metadata_elevation_m(value: str | None) -> float | None:
    if not value:
        return None
    number = coerce_float(value.split(" ", 1)[0])
    if number is None:
        return None
    normalized = value.lower()
    if "cm" in normalized:
        return number / 100
    if "ft" in normalized:
        return number * 0.3048
    return number


def parse_workout_element(
    elem: ET.Element,
    route_metrics: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    attrs = elem.attrib
    activity = attrs.get("workoutActivityType", "")
    if "Running" not in activity:
        return None

    start_dt = parse_apple_datetime(attrs.get("startDate"))
    end_dt = parse_apple_datetime(attrs.get("endDate"))
    if not start_dt:
        return None

    distance_km = convert_distance_to_km(
        attrs.get("totalDistance"),
        attrs.get("totalDistanceUnit"),
    )
    duration_sec = convert_duration_to_sec(
        attrs.get("duration"),
        attrs.get("durationUnit"),
    )
    avg_hr = None
    max_hr = None
    elevation_m = None
    route_file = None
    pause_count = 0
    segment_count = 0
    indoor = False
    analysis: dict[str, Any] = {}

    for child in list(elem):
        child_tag = local_tag(child.tag)
        if child_tag == "MetadataEntry":
            key = child.attrib.get("key", "")
            value = child.attrib.get("value")
            if key == "HKIndoorWorkout":
                indoor = value == "1"
            elif key == "HKElevationAscended" and elevation_m is None:
                elevation_m = parse_metadata_elevation_m(value)
        elif child_tag == "WorkoutEvent":
            event_type = child.attrib.get("type", "")
            if "Pause" in event_type:
                pause_count += 1
            elif "Segment" in event_type:
                segment_count += 1
        elif child_tag == "WorkoutStatistics":
            stat_type = child.attrib.get("type", "")
            if "DistanceWalkingRunning" in stat_type and distance_km is None:
                distance_km = convert_distance_to_km(
                    child.attrib.get("sum"),
                    child.attrib.get("unit"),
                )
            elif "HeartRate" in stat_type:
                avg_hr = coerce_float(child.attrib.get("average"), avg_hr)
                max_hr = coerce_float(child.attrib.get("maximum"), max_hr)
            elif "FlightsClimbed" in stat_type or "Elevation" in stat_type:
                elevation_m = coerce_float(child.attrib.get("sum"), elevation_m)
        elif child_tag == "WorkoutRoute":
            route_file = child.attrib.get("sourceFile") or child.attrib.get("file") or route_file
            for route_child in list(child):
                if local_tag(route_child.tag) == "FileReference":
                    route_file = route_child.attrib.get("path") or route_file

    if duration_sec is None and end_dt:
        duration_sec = (end_dt - start_dt).total_seconds()

    if distance_km is None or duration_sec is None or distance_km <= 0 or duration_sec <= 0:
        return None

    normalized_route_file = route_file.lstrip("/") if route_file else None
    analysis.update(
        {
            "pauseCount": pause_count,
            "segmentCount": segment_count,
            "indoor": indoor,
        }
    )
    if normalized_route_file:
        analysis["routeFile"] = normalized_route_file
        for key in route_metric_keys(normalized_route_file):
            if route_metrics and key in route_metrics:
                analysis.update(route_metrics[key])
                break
        if elevation_m is None:
            elevation_m = analysis.get("elevationGainM")

    source_id = run_id(
        attrs.get("sourceName", "Apple Health"),
        attrs.get("startDate"),
        attrs.get("endDate"),
        round(distance_km, 4),
        round(duration_sec, 1),
    )

    return {
        "source": "apple_health",
        "source_id": source_id,
        "run_date": start_dt.date().isoformat(),
        "distance_km": distance_km,
        "duration_sec": duration_sec,
        "avg_hr": avg_hr,
        "max_hr": max_hr,
        "elevation_m": elevation_m,
        "workout_type": "apple_running",
        "route_file": normalized_route_file,
        "notes": attrs.get("sourceName"),
        "analysis": analysis,
        "_start_dt": start_dt,
        "_end_dt": end_dt,
    }


def parse_export_xml(
    xml_file: Any,
    conn: sqlite3.Connection,
    route_metrics: dict[str, dict[str, Any]] | None = None,
) -> dict[str, int]:
    inserted = 0
    updated = 0
    skipped = 0
    parsed = 0
    runs_to_insert: list[dict[str, Any]] = []
    hr_samples: list[tuple[datetime, float]] = []

    for _, elem in ET.iterparse(xml_file, events=("end",)):
        tag = local_tag(elem.tag)
        if tag == "Record":
            hr_record = parse_heart_rate_record(elem)
            if hr_record:
                hr_samples.append(hr_record)
            elem.clear()
        elif tag == "Workout":
            parsed += 1
            run = parse_workout_element(elem, route_metrics)
            if run:
                runs_to_insert.append(run)
            elem.clear()

    for run in runs_to_insert:
        attach_hr_analysis(run, hr_samples)
        run.pop("_start_dt", None)
        run.pop("_end_dt", None)
        did_insert = insert_run(conn, **run)
        inserted += 1 if did_insert else 0
        updated += 0 if did_insert else 1

    return {
        "workoutsSeen": parsed,
        "runningInserted": inserted,
        "runningUpdated": updated,
        "duplicatesSkipped": skipped,
    }


def import_health_export(payload: dict[str, Any]) -> dict[str, Any]:
    file_path = Path(payload.get("filePath") or "")
    if not file_path.exists():
        raise ValueError(f"File does not exist: {file_path}")

    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    saved_path = IMPORTS_DIR / f"{timestamp}-{file_path.name}"
    if file_path.resolve() != saved_path.resolve():
        shutil.copy2(file_path, saved_path)

    route_file_count = 0
    with connect() as conn:
        if zipfile.is_zipfile(saved_path):
            with zipfile.ZipFile(saved_path) as archive:
                xml_names = [
                    name for name in archive.namelist() if name.lower().endswith("export.xml")
                ]
                route_names = [name for name in archive.namelist() if name.lower().endswith(".gpx")]
                route_file_count = len(route_names)
                if not xml_names:
                    raise ValueError("No export.xml found inside the Apple Health export zip.")
                route_metrics = build_route_metrics_from_archive(archive)
                with archive.open(xml_names[0]) as xml_file:
                    report = parse_export_xml(xml_file, conn, route_metrics)
        else:
            with saved_path.open("rb") as xml_file:
                report = parse_export_xml(xml_file, conn)
        conn.commit()

    state = get_state()
    state["lastAction"] = {
        "type": "import_health_export",
        "savedPath": str(saved_path),
        "routeFileCount": route_file_count,
        **report,
    }
    return state


COMMANDS = {
    "get_state": get_state,
    "save_settings": save_settings,
    "delete_all_data": delete_all_data,
    "add_manual_run": add_manual_run,
    "mark_workout_completed": mark_workout_completed,
    "import_health_export": import_health_export,
}


def main() -> None:
    command = sys.argv[1] if len(sys.argv) > 1 else "get_state"
    payload_arg = sys.argv[2] if len(sys.argv) > 2 else "{}"
    payload = json.loads(payload_arg)

    if command not in COMMANDS:
        raise ValueError(f"Unknown backend command: {command}")

    result = COMMANDS[command](payload)
    print(json.dumps(result, separators=(",", ":")))


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(json.dumps({"error": str(error)}), file=sys.stderr)
        raise

