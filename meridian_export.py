"""Meridian-ready weekly measurement export and lightweight SEO/AEO intervention lift."""
from __future__ import annotations

import csv
from datetime import date, timedelta
import math
from pathlib import Path
import re
import statistics

MERIDIAN_EXPORT_SCHEMA_VERSION = "meridian-weekly-export.v1"
GEO_MIN_WEEKS = 104
NATIONAL_MIN_WEEKS = 156
MIN_GEOS_FOR_GEO_MODEL = 5
MIN_DATA_POINTS_PER_EFFECT = 5.0
IDEAL_DATA_POINTS_PER_EFFECT = 10.0
DEFAULT_MIN_BASELINE = 50
DEFAULT_MIN_WEEKS = 2
DEFAULT_MIN_CONTROL_SCOPES = 2

REQUIRED_ORGANIC_COLUMNS = ("organic_clicks", "organic_impressions", "verified_signups")

_GEO_SCOPE = re.compile(r"^Geo:\s*(.+)$", re.IGNORECASE)
_QUERY_SCOPE = re.compile(r"^Query:\s*(.+)$", re.IGNORECASE)
_NON_SUMMABLE_METRICS = frozenset({
    "gsc_ctr",
    "gsc_position",
    "gsc_indexed",
    "aeo_retrieval",
    "aeo_mention",
    "aeo_citation",
})
_SUMMABLE_EXPORT_METRICS = frozenset({"gsc_clicks", "gsc_impressions", "signup_click_rate"})

# Two-sided 95% Student-t critical values for df = 1..30 (normal 1.959964 for df > 30).
_T_CRIT_95 = {
    1: 12.706205,
    2: 4.302653,
    3: 3.182446,
    4: 2.776445,
    5: 2.570582,
    6: 2.446912,
    7: 2.364624,
    8: 2.306004,
    9: 2.262157,
    10: 2.228139,
    11: 2.200985,
    12: 2.178813,
    13: 2.160369,
    14: 2.144787,
    15: 2.131450,
    16: 2.119905,
    17: 2.109816,
    18: 2.100922,
    19: 2.093024,
    20: 2.085963,
    21: 2.079614,
    22: 2.073873,
    23: 2.068658,
    24: 2.063899,
    25: 2.059539,
    26: 2.055529,
    27: 2.051831,
    28: 2.048407,
    29: 2.045230,
    30: 2.042272,
}


def _t_crit_95(df: int) -> float:
    if df <= 0:
        return 1.959964
    return _T_CRIT_95.get(df, 1.959964)


def _normalize_text(value: str) -> str:
    return re.sub(r"\s+", " ", value.strip().lower())


def _normalize_domain(domain: str) -> str:
    if not isinstance(domain, str) or not domain.strip():
        raise ValueError("domain must be a non-empty string")
    return domain.strip().lower().rstrip(".")


def _canonical_geo(geo: str) -> str:
    if not isinstance(geo, str) or not geo.strip():
        raise ValueError("geo code must be a non-empty string")
    return re.sub(r"\s+", " ", geo.strip()).upper()


def _is_property_scope(scope: str) -> bool:
    return isinstance(scope, str) and scope.strip().lower() == "property"


def classify_query_brand(query: str, brand_terms: list[str] | tuple[str, ...] | None) -> bool | None:
    """Return True if query matches any brand term on token boundaries, False if non-branded, None if no terms."""
    cleaned_terms = [_normalize_text(term) for term in (brand_terms or []) if isinstance(term, str) and term.strip()]
    if not cleaned_terms:
        return None
    normalized_query = _normalize_text(query)
    if not normalized_query:
        return False
    return any(re.search(rf"(?<!\w){re.escape(term)}(?!\w)", normalized_query) is not None for term in cleaned_terms)


def _is_complete_mon_sun_week(start_str: str, end_str: str) -> tuple[date, date] | None:
    try:
        start = date.fromisoformat(start_str)
        end = date.fromisoformat(end_str)
    except (TypeError, ValueError):
        return None
    if start.weekday() != 0 or end - start != timedelta(days=6):
        return None
    return start, end


def _validate_mon_sun_window(start_str: str, end_str: str, label: str) -> list[date]:
    try:
        start = date.fromisoformat(start_str)
        end = date.fromisoformat(end_str)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} window must use ISO dates (YYYY-MM-DD)") from exc
    if start.weekday() != 0 or end.weekday() != 6 or end < start or (end - start).days % 7 != 6:
        raise ValueError(
            f"{label} window ({start_str}..{end_str}) must be aligned to complete Monday-Sunday weeks"
        )
    week_count = ((end - start).days // 7) + 1
    return [start + timedelta(days=7 * i) for i in range(week_count)]


def _flatten_observations(source) -> list[dict]:
    """Accept either a flat list of observation dicts or an overview dict from MeasurementService.overview()."""
    if isinstance(source, list):
        return source
    if isinstance(source, dict) and "properties" in source:
        flat: list[dict] = []
        for prop in source.get("properties", []):
            prop_domain = prop.get("domain")
            for series in prop.get("series", []):
                series_metric = series.get("metric")
                series_scope = series.get("scope")
                series_method = series.get("method")
                for item in series.get("history", []):
                    if (
                        "domain" in item
                        and "metric" in item
                        and "scope" in item
                        and "method" in item
                    ):
                        flat.append(item)
                    else:
                        merged = dict(item)
                        merged.setdefault("domain", prop_domain)
                        merged.setdefault("metric", series_metric)
                        merged.setdefault("scope", series_scope)
                        merged.setdefault("method", series_method)
                        flat.append(merged)
        return flat
    raise ValueError("observations must be a list of observation dicts or an overview dict")


def _extract_geo_scope(scope: str) -> str | None:
    match = _GEO_SCOPE.match(scope or "")
    if match:
        raw = match.group(1).strip()
        if raw:
            return _canonical_geo(raw)
    return None


def build_meridian_weekly_export(
    observations,
    domain: str,
    *,
    brand_terms: list[str] | tuple[str, ...] | None = None,
    default_geo: str = "US",
    paid_channel_count: int = 0,
    method: str | None = None,
) -> dict:
    """Project Orrery observations into a summable Monday-Sunday Meridian-ready weekly dataset + readiness report."""
    target_domain = _normalize_domain(domain)
    canonical_default_geo = _canonical_geo(default_geo)
    if isinstance(paid_channel_count, bool) or not isinstance(paid_channel_count, int) or paid_channel_count < 0:
        raise ValueError("paid_channel_count must be a non-negative integer")
    if method is not None and (not isinstance(method, str) or not method.strip()):
        raise ValueError("method must be a non-empty string when provided")

    flat = _flatten_observations(observations)

    excluded_non_summable = 0
    geo_records: list[tuple[str, str, str, str, int]] = []
    property_records: list[tuple[str, str, str, str, int]] = []
    query_records: list[tuple[str, str, str, str, int]] = []

    for obs in flat:
        if str(obs.get("domain", "")).strip().lower().rstrip(".") != target_domain:
            continue
        obs_method = str(obs.get("method") or "")
        if method is not None and obs_method != method:
            continue
        metric = obs.get("metric")
        if metric in _NON_SUMMABLE_METRICS:
            excluded_non_summable += 1
            continue
        if metric not in _SUMMABLE_EXPORT_METRICS:
            continue
        week = _is_complete_mon_sun_week(obs.get("start_date"), obs.get("end_date"))
        if week is None:
            continue
        numerator = obs.get("numerator")
        if numerator is None:
            continue
        week_start_iso = week[0].isoformat()
        scope = str(obs.get("scope", ""))

        geo = _extract_geo_scope(scope)
        if geo is not None:
            geo_records.append((week_start_iso, geo, metric, obs_method, int(numerator)))
            continue

        if _is_property_scope(scope):
            property_records.append((week_start_iso, canonical_default_geo, metric, obs_method, int(numerator)))
            continue

        query_match = _QUERY_SCOPE.match(scope)
        if query_match and metric == "gsc_clicks":
            query_text = query_match.group(1).strip()
            if query_text:
                query_records.append((week_start_iso, query_text, metric, obs_method, int(numerator)))

    # Never mix Property and Geo rows in the same export: prefer Geo rows when present.
    using_geo_rows = bool(geo_records)
    selected_primary = geo_records if using_geo_rows else property_records
    primary_scope_kind = "geo" if using_geo_rows else "property"

    # Keyed by (week_start_iso, geo)
    buckets: dict[tuple[str, str], dict] = {}
    seen_primary_keys: set[tuple[str, str, str]] = set()
    methods_by_metric_kind: dict[tuple[str, str], set[str]] = {}

    def _bucket(week_start: str, geo: str) -> dict:
        key = (week_start, geo)
        if key not in buckets:
            buckets[key] = {
                "time": week_start,
                "geo": geo,
                "organic_clicks": None,
                "organic_impressions": None,
                "organic_branded_clicks": None,
                "organic_non_branded_clicks": None,
                "verified_signups": None,
            }
        return buckets[key]

    for week_start_iso, geo, metric, obs_method, value in selected_primary:
        dup_key = (metric, geo, week_start_iso)
        if dup_key in seen_primary_keys:
            raise ValueError(
                f"Duplicate observation for metric={metric!r}, geo={geo!r}, week={week_start_iso!r}; "
                "specify method=... or deduplicate source rows."
            )
        seen_primary_keys.add(dup_key)
        if obs_method:
            method_set = methods_by_metric_kind.setdefault((metric, primary_scope_kind), set())
            method_set.add(obs_method)
            if len(method_set) > 1:
                raise ValueError(
                    f"Multiple methods {sorted(method_set)!r} found for metric={metric!r} ({primary_scope_kind}); "
                    "pass method=... explicitly."
                )

        row = _bucket(week_start_iso, geo)
        if metric == "gsc_clicks":
            row["organic_clicks"] = value
        elif metric == "gsc_impressions":
            row["organic_impressions"] = value
        elif metric == "signup_click_rate":
            # Summable numerator (verified signup clicks), never the fraction/rate.
            row["verified_signups"] = value

    # Attach national Query brand split only to Property-mode weeks that have Property observations.
    # Never attach national Query totals to sub-national Geo rows, and never create phantom rows from Queries alone.
    brand_split_weeks_set: set[str] = set()
    total_classified_query_clicks = 0
    seen_query_keys: set[tuple[str, str, str]] = set()

    if not using_geo_rows and brand_terms:
        property_weeks = {wk for (wk, _geo) in buckets}
        for week_start_iso, query_text, metric, obs_method, value in query_records:
            if week_start_iso not in property_weeks:
                continue
            normalized_q = _normalize_text(query_text)
            q_dup_key = (metric, normalized_q, week_start_iso)
            if q_dup_key in seen_query_keys:
                raise ValueError(
                    f"Duplicate Query observation for query={query_text!r}, week={week_start_iso!r}; "
                    "specify method=... or deduplicate source rows."
                )
            seen_query_keys.add(q_dup_key)
            if obs_method:
                q_methods = methods_by_metric_kind.setdefault((metric, "query"), set())
                q_methods.add(obs_method)
                if len(q_methods) > 1:
                    raise ValueError(
                        f"Multiple methods {sorted(q_methods)!r} found for Query metric={metric!r}; "
                        "pass method=... explicitly."
                    )

            is_branded = classify_query_brand(query_text, brand_terms)
            if is_branded is not None:
                brand_split_weeks_set.add(week_start_iso)
                total_classified_query_clicks += value
                row = _bucket(week_start_iso, canonical_default_geo)
                field = "organic_branded_clicks" if is_branded else "organic_non_branded_clicks"
                row[field] = (row[field] or 0) + value

    rows = [buckets[k] for k in sorted(buckets.keys())]
    geos = sorted({r["geo"] for r in rows})
    weeks = sorted({date.fromisoformat(r["time"]) for r in rows})

    geos_count = len(geos)
    weeks_collected = len(weeks)
    is_geo_model = geos_count >= MIN_GEOS_FOR_GEO_MODEL
    min_weeks_required = GEO_MIN_WEEKS if is_geo_model else NATIONAL_MIN_WEEKS

    missing_weeks_by_geo: dict[str, int] = {}
    expected_week_isos: list[str] = []
    if weeks:
        expected_span = ((weeks[-1] - weeks[0]).days // 7) + 1
        expected_week_isos = [(weeks[0] + timedelta(days=7 * i)).isoformat() for i in range(expected_span)]
        for geo in geos:
            present = {r["time"] for r in rows if r["geo"] == geo}
            missing = len(expected_week_isos) - len(present)
            if missing > 0:
                missing_weeks_by_geo[geo] = missing

    missing_weeks = sum(missing_weeks_by_geo.values())
    total_expected_slots = len(expected_week_isos) * geos_count
    missing_required_cells: dict[str, int] = {}
    for col in REQUIRED_ORGANIC_COLUMNS:
        populated = sum(1 for r in rows if r.get(col) is not None)
        missing_required_cells[col] = max(0, total_expected_slots - populated)

    total_observations = len(rows)
    complete_observations = sum(1 for r in rows if all(r.get(col) is not None for col in REQUIRED_ORGANIC_COLUMNS))

    brand_split_weeks = len(brand_split_weeks_set)
    brand_split_available = brand_split_weeks > 0
    brand_split_week_coverage = round(brand_split_weeks / weeks_collected, 4) if weeks_collected else 0.0
    total_organic_clicks = sum(r["organic_clicks"] for r in rows if r["organic_clicks"] is not None)
    brand_split_click_share = (
        round(total_classified_query_clicks / total_organic_clicks, 4)
        if brand_split_available and total_organic_clicks > 0
        else None
    )

    # Parameters ("effects") heuristic aligned with Google Meridian guidance:
    # paid channels + 1 organic channel + 1 brand GQV control (if present) + ~2 seasonal/time-effect knots per year.
    years_covered = max(1, round(weeks_collected / 52.0)) if weeks_collected else 1
    estimated_effects = max(1, paid_channel_count + 1 + (1 if brand_split_available else 0) + (2 * years_covered))
    data_points_per_effect = round(complete_observations / estimated_effects, 2) if complete_observations else 0.0

    blockers: list[str] = []
    warnings: list[str] = []
    population_required = geos_count > 1

    if total_observations == 0:
        blockers.append(f"No complete Mon-Sun summable observations found for domain {target_domain!r}.")
    else:
        if using_geo_rows and geos_count < MIN_GEOS_FOR_GEO_MODEL:
            blockers.append(
                f"Geo-level export has only {geos_count} geo(s); need at least {MIN_GEOS_FOR_GEO_MODEL} geos "
                "for a geo-level Meridian model (or export Property-level rows for a national model)."
            )
        if weeks_collected < min_weeks_required:
            blockers.append(
                f"Need at least {min_weeks_required} complete Mon-Sun weeks "
                f"({'geo' if is_geo_model else 'national'} model); have {weeks_collected}."
            )
        if missing_weeks > 0:
            geo_summary = ", ".join(f"{g}:{cnt}" for g, cnt in sorted(missing_weeks_by_geo.items()))
            blockers.append(
                f"Found {missing_weeks} missing geo-week slot(s) between {weeks[0]} and {weeks[-1]} ({geo_summary})."
            )
        missing_cols = {col: cnt for col, cnt in missing_required_cells.items() if cnt > 0}
        if missing_cols:
            col_summary = ", ".join(f"{col} ({cnt} missing)" for col, cnt in sorted(missing_cols.items()))
            blockers.append(f"Required organic/KPI columns have missing cells: {col_summary}.")
        if data_points_per_effect < MIN_DATA_POINTS_PER_EFFECT:
            blockers.append(
                f"Complete data points per effect ({data_points_per_effect}) is below Meridian minimum viable "
                f"threshold ({MIN_DATA_POINTS_PER_EFFECT})."
            )

    if population_required:
        warnings.append("Geo-level Meridian models require a geo population table to be merged before fitting.")
    if using_geo_rows and property_records:
        warnings.append(
            f"Excluded {len(property_records)} Property-level observation(s) because Geo-level rows are present."
        )
    if using_geo_rows:
        warnings.append(
            "National Query brand split is not attached to Geo rows; merge geo-level GQV/brand-demand controls separately."
        )
    elif not brand_split_available:
        warnings.append(
            "Branded vs. non-branded organic query split is not present; add weekly Query observations + brand terms to control for GQV."
        )
    elif brand_split_week_coverage < 1.0:
        warnings.append(
            f"Brand query split covers {brand_split_weeks}/{weeks_collected} weeks ({brand_split_week_coverage:.0%}); "
            "uncovered weeks remain blank."
        )
    if paid_channel_count > 0:
        warnings.append(f"Merge {paid_channel_count} paid media channel(s) before fitting Meridian.")

    meridian_ready = not blockers
    organic_inputs_ready = meridian_ready

    return {
        "schema_version": MERIDIAN_EXPORT_SCHEMA_VERSION,
        "domain": target_domain,
        "rows": rows,
        "readiness": {
            "meridian_ready": meridian_ready,
            "organic_inputs_ready": organic_inputs_ready,
            "model_scope": "geo" if is_geo_model else "national",
            "granularity": "geo" if using_geo_rows else "property",
            "population_required": population_required,
            "population_included": False,
            "kpi_source": "signup_click_rate.numerator (verified signup clicks)",
            "geos": geos,
            "geos_count": geos_count,
            "weeks_collected": weeks_collected,
            "min_weeks_required": min_weeks_required,
            "missing_weeks": missing_weeks,
            "missing_weeks_by_geo": missing_weeks_by_geo,
            "missing_required_cells": missing_required_cells,
            "total_observations": total_observations,
            "complete_observations": complete_observations,
            "estimated_effects": estimated_effects,
            "data_points_per_effect": data_points_per_effect,
            "ideal_data_points_per_effect": IDEAL_DATA_POINTS_PER_EFFECT,
            "summable_only": True,
            "excluded_non_summable_observations": excluded_non_summable,
            "brand_split_available": brand_split_available,
            "brand_split_weeks": brand_split_weeks,
            "brand_split_week_coverage": brand_split_week_coverage,
            "brand_split_click_share": brand_split_click_share,
            "blockers": blockers,
            "warnings": warnings,
        },
    }


CSV_COLUMNS = (
    "time",
    "geo",
    "organic_clicks",
    "organic_impressions",
    "organic_branded_clicks",
    "organic_non_branded_clicks",
    "verified_signups",
)


def _sanitize_csv_cell(value):
    if value is None:
        return ""
    if isinstance(value, str) and value and value[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


def write_meridian_csv(export_bundle: dict, output_path: Path) -> Path:
    """Write the Meridian-ready weekly CSV with empty cells for unknown/unmeasured values (never fabricated zeros)."""
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        for row in export_bundle.get("rows", []):
            writer.writerow({col: _sanitize_csv_cell(row.get(col)) for col in CSV_COLUMNS})
    return output_path


def _validate_scope_collection(scopes, name: str) -> set[str]:
    if isinstance(scopes, (str, bytes)):
        raise ValueError(f"{name} must be a collection of scope strings, not a bare string")
    try:
        items = list(scopes)
    except TypeError as exc:
        raise ValueError(f"{name} must be a collection of scope strings") from exc
    cleaned: set[str] = set()
    for item in items:
        if not isinstance(item, str) or not item.strip():
            raise ValueError(f"{name} must contain only non-empty scope strings")
        cleaned.add(item.strip())
    if not cleaned:
        raise ValueError(f"{name} must be non-empty")
    return cleaned


def _collect_cell_values(
    observations: list[dict],
    target_domain: str,
    scopes: set[str],
    metric: str,
    weeks: list[date],
    method: str | None,
    methods_seen: set[str],
) -> dict[tuple[str, date], int]:
    """Collect exact (scope, week_start) -> numerator values for a cell, rejecting duplicates and multi-method mixes."""
    week_set = set(weeks)
    values: dict[tuple[str, date], int] = {}
    for obs in observations:
        if str(obs.get("domain", "")).strip().lower().rstrip(".") != target_domain:
            continue
        if obs.get("metric") != metric:
            continue
        scope = str(obs.get("scope", "")).strip()
        if scope not in scopes:
            continue
        obs_method = str(obs.get("method") or "")
        if method is not None and obs_method != method:
            continue
        week = _is_complete_mon_sun_week(obs.get("start_date"), obs.get("end_date"))
        if week is None or week[0] not in week_set:
            continue
        numerator = obs.get("numerator")
        if numerator is None:
            continue
        key = (scope, week[0])
        if key in values:
            raise ValueError(
                f"Duplicate observation for metric={metric!r}, scope={scope!r}, week={week[0].isoformat()!r}; "
                "specify method=... or deduplicate source rows."
            )
        if obs_method:
            methods_seen.add(obs_method)
            if method is None and len(methods_seen) > 1:
                raise ValueError(
                    f"Multiple methods {sorted(methods_seen)!r} found for metric={metric!r}; "
                    "pass method=... explicitly."
                )
        values[key] = int(numerator)
    return values


def _compute_pre_trend(
    pre_weeks: list[date],
    treated_pre_by_week: dict[date, int],
    control_pre_by_week: dict[date, int],
) -> dict:
    """Split the pre-period in half to test whether treated and control were already diverging."""
    if len(pre_weeks) < 2:
        return {"status": "insufficient_weeks", "drift_pct": None, "ci_95": None}

    mid = len(pre_weeks) // 2
    early_weeks = pre_weeks[:mid]
    late_weeks = pre_weeks[mid:]
    t_early = sum(treated_pre_by_week[w] for w in early_weeks)
    t_late = sum(treated_pre_by_week[w] for w in late_weeks)
    c_early = sum(control_pre_by_week[w] for w in early_weeks)
    c_late = sum(control_pre_by_week[w] for w in late_weeks)

    if t_early <= 0 or t_late <= 0 or c_early <= 0 or c_late <= 0:
        return {"status": "insufficient_baseline", "drift_pct": None, "ci_95": None}

    log_drift = math.log(t_late / t_early) - math.log(c_late / c_early)
    se_poisson = math.sqrt(1.0 / t_early + 1.0 / t_late + 1.0 / c_early + 1.0 / c_late)

    if len(early_weeks) >= 2 and len(late_weeks) >= 2:
        r_early = [math.log((treated_pre_by_week[w] + 0.5) / (control_pre_by_week[w] + 0.5)) for w in early_weeks]
        r_late = [math.log((treated_pre_by_week[w] + 0.5) / (control_pre_by_week[w] + 0.5)) for w in late_weeks]
        se_weekly = math.sqrt(
            statistics.variance(r_early) / len(r_early) + statistics.variance(r_late) / len(r_late)
        )
        se = max(se_poisson, se_weekly)
        crit = _t_crit_95(len(r_early) + len(r_late) - 2)
    else:
        se = se_poisson
        crit = 1.959964

    ci_low = math.expm1(log_drift - crit * se)
    ci_high = math.expm1(log_drift + crit * se)
    divergent = not (ci_low <= 0.0 <= ci_high)

    # Also test linear weekly log-ratio slope to catch steady pre-existing trends
    # whose within-half variance can mask a split-half test.
    slope_per_week = None
    if len(pre_weeks) >= 3:
        n = len(pre_weeks)
        ys = [math.log((treated_pre_by_week[w] + 0.5) / (control_pre_by_week[w] + 0.5)) for w in pre_weeks]
        t_mean = (n - 1) / 2.0
        y_mean = sum(ys) / n
        sxx = sum((i - t_mean) ** 2 for i in range(n))
        sxy = sum((i - t_mean) * (ys[i] - y_mean) for i in range(n))
        if sxx > 0.0:
            slope = sxy / sxx
            slope_per_week = round(slope, 6)
            intercept = y_mean - slope * t_mean
            rss = sum((ys[i] - (intercept + slope * i)) ** 2 for i in range(n))
            se_slope = math.sqrt((rss / (n - 2)) / sxx)
            slope_crit = _t_crit_95(n - 2)
            if (se_slope == 0.0 and abs(slope) > 1e-9) or (se_slope > 0.0 and abs(slope) > slope_crit * se_slope):
                divergent = True

    return {
        "status": "divergent" if divergent else "parallel",
        "drift_pct": round(math.expm1(log_drift), 6),
        "ci_95": [round(ci_low, 6), round(ci_high, 6)],
        "slope_per_week": slope_per_week,
    }


def compute_intervention_lift(
    observations,
    domain: str,
    *,
    treated_scopes: list[str] | tuple[str, ...] | set[str],
    control_scopes: list[str] | tuple[str, ...] | set[str],
    pre_start: str,
    pre_end: str,
    post_start: str,
    post_end: str,
    metric: str = "gsc_clicks",
    method: str | None = None,
    min_baseline: int = DEFAULT_MIN_BASELINE,
    min_weeks: int = DEFAULT_MIN_WEEKS,
    min_control_scopes: int = DEFAULT_MIN_CONTROL_SCOPES,
) -> dict:
    """Lightweight Difference-in-Differences (DiD) estimated lift for SEO/AEO interventions.

    Compares treated pages/geos against disjoint untouched control pages/geos on the same domain across
    Mon-Sun aligned pre- and post-intervention windows.
    - Returns `value_status: "unknown"` when any scope x week cell is missing or baselines are below `min_baseline`.
    - Returns `value_status: "inconclusive"` when there are too few weeks/controls, pre-trends are not parallel, or the 95% CI includes 0.
    - Returns `value_status: "measured"` when all checks pass and the 95% CI excludes 0.
    """
    target_domain = _normalize_domain(domain)
    if metric in _NON_SUMMABLE_METRICS:
        raise ValueError(f"Metric {metric!r} is not summable; use a count metric such as gsc_clicks")
    if method is not None and (not isinstance(method, str) or not method.strip()):
        raise ValueError("method must be a non-empty string when provided")
    if isinstance(min_baseline, bool) or not isinstance(min_baseline, int) or min_baseline < 1:
        raise ValueError("min_baseline must be a positive integer")
    if isinstance(min_weeks, bool) or not isinstance(min_weeks, int) or min_weeks < 1:
        raise ValueError("min_weeks must be a positive integer")
    if isinstance(min_control_scopes, bool) or not isinstance(min_control_scopes, int) or min_control_scopes < 1:
        raise ValueError("min_control_scopes must be a positive integer")

    treated_set = _validate_scope_collection(treated_scopes, "treated_scopes")
    control_set = _validate_scope_collection(control_scopes, "control_scopes")
    if treated_set & control_set:
        raise ValueError("treated_scopes and control_scopes must be disjoint")
    if any(_is_property_scope(s) for s in control_set):
        raise ValueError("Property scope cannot be used as a control because it contains site-wide treated traffic")

    pre_weeks = _validate_mon_sun_window(pre_start, pre_end, "pre")
    post_weeks = _validate_mon_sun_window(post_start, post_end, "post")
    if pre_weeks[-1] + timedelta(days=6) >= post_weeks[0]:
        raise ValueError("Pre-intervention window must end before post-intervention window starts")

    flat = _flatten_observations(observations)
    methods_seen: set[str] = set()

    t_pre_map = _collect_cell_values(flat, target_domain, treated_set, metric, pre_weeks, method, methods_seen)
    t_post_map = _collect_cell_values(flat, target_domain, treated_set, metric, post_weeks, method, methods_seen)
    c_pre_map = _collect_cell_values(flat, target_domain, control_set, metric, pre_weeks, method, methods_seen)
    c_post_map = _collect_cell_values(flat, target_domain, control_set, metric, post_weeks, method, methods_seen)

    missing_cells: list[dict] = []
    for cell_name, scopes, weeks, cell_map in (
        ("treated_pre", treated_set, pre_weeks, t_pre_map),
        ("treated_post", treated_set, post_weeks, t_post_map),
        ("control_pre", control_set, pre_weeks, c_pre_map),
        ("control_post", control_set, post_weeks, c_post_map),
    ):
        for scope in sorted(scopes):
            for wk in weeks:
                if (scope, wk) not in cell_map:
                    missing_cells.append({"cell": cell_name, "scope": scope, "week_start": wk.isoformat()})

    exp_t_pre = len(treated_set) * len(pre_weeks)
    exp_t_post = len(treated_set) * len(post_weeks)
    exp_c_pre = len(control_set) * len(pre_weeks)
    exp_c_post = len(control_set) * len(post_weeks)

    treated_pre = sum(t_pre_map.values()) if len(t_pre_map) == exp_t_pre else None
    treated_post = sum(t_post_map.values()) if len(t_post_map) == exp_t_post else None
    control_pre = sum(c_pre_map.values()) if len(c_pre_map) == exp_c_pre else None
    control_post = sum(c_post_map.values()) if len(c_post_map) == exp_c_post else None

    base_result = {
        "domain": target_domain,
        "metric": metric,
        "method": sorted(methods_seen)[0] if len(methods_seen) == 1 else method,
        "pre_window": {"start_date": pre_start, "end_date": pre_end, "weeks": len(pre_weeks)},
        "post_window": {"start_date": post_start, "end_date": post_end, "weeks": len(post_weeks)},
        "treated": {
            "scopes_count": len(treated_set),
            "pre_total": treated_pre,
            "post_total": treated_post,
            "pre_observations": len(t_pre_map),
            "expected_pre_observations": exp_t_pre,
            "post_observations": len(t_post_map),
            "expected_post_observations": exp_t_post,
            "raw_delta": (treated_post - treated_pre) if (treated_post is not None and treated_pre is not None) else None,
        },
        "control": {
            "scopes_count": len(control_set),
            "pre_total": control_pre,
            "post_total": control_post,
            "pre_observations": len(c_pre_map),
            "expected_pre_observations": exp_c_pre,
            "post_observations": len(c_post_map),
            "expected_post_observations": exp_c_post,
            "raw_delta": (control_post - control_pre) if (control_post is not None and control_pre is not None) else None,
        },
        "missing_cells": missing_cells,
    }

    if missing_cells:
        affected = sorted({m["cell"] for m in missing_cells})
        return {
            **base_result,
            "value_status": "unknown",
            "control_growth_ratio": None,
            "expected_treated_post": None,
            "estimated_lift": None,
            "estimated_lift_pct": None,
            "estimated_lift_ci_95": None,
            "estimated_lift_pct_ci_95": None,
            "pre_trend": {"status": "unknown", "drift_pct": None, "ci_95": None},
            "reason": f"Missing {len(missing_cells)} scope x week observation(s) in cell(s): {', '.join(affected)}.",
        }

    if treated_pre < min_baseline or control_pre < min_baseline or control_post < min_baseline:
        reason = (
            f"Insufficient baseline denominator (treated_pre={treated_pre}, control_pre={control_pre}, "
            f"control_post={control_post}, min_baseline={min_baseline})."
        )
        return {
            **base_result,
            "value_status": "unknown",
            "control_growth_ratio": None,
            "expected_treated_post": None,
            "estimated_lift": None,
            "estimated_lift_pct": None,
            "estimated_lift_ci_95": None,
            "estimated_lift_pct_ci_95": None,
            "pre_trend": {"status": "insufficient_baseline", "drift_pct": None, "ci_95": None},
            "reason": reason,
        }

    control_growth_ratio = control_post / control_pre
    expected_treated_post = treated_pre * control_growth_ratio
    estimated_lift = treated_post - expected_treated_post
    estimated_lift_pct = (estimated_lift / expected_treated_post) if expected_treated_post > 0 else None

    treated_pre_by_week = {wk: sum(t_pre_map[(s, wk)] for s in treated_set) for wk in pre_weeks}
    treated_post_by_week = {wk: sum(t_post_map[(s, wk)] for s in treated_set) for wk in post_weeks}
    control_pre_by_week = {wk: sum(c_pre_map[(s, wk)] for s in control_set) for wk in pre_weeks}
    control_post_by_week = {wk: sum(c_post_map[(s, wk)] for s in control_set) for wk in post_weeks}

    pre_trend = _compute_pre_trend(pre_weeks, treated_pre_by_week, control_pre_by_week)

    effective_treated_post = max(treated_post, 0.5)
    delta_hat = math.log(effective_treated_post / treated_pre) - math.log(control_post / control_pre)
    se_poisson = math.sqrt(
        1.0 / treated_pre + 1.0 / effective_treated_post + 1.0 / control_pre + 1.0 / control_post
    )

    if len(pre_weeks) >= 2 and len(post_weeks) >= 2:
        r_pre = [math.log((treated_pre_by_week[w] + 0.5) / (control_pre_by_week[w] + 0.5)) for w in pre_weeks]
        r_post = [math.log((treated_post_by_week[w] + 0.5) / (control_post_by_week[w] + 0.5)) for w in post_weeks]
        se_weekly = math.sqrt(statistics.variance(r_pre) / len(r_pre) + statistics.variance(r_post) / len(r_post))
        se = max(se_poisson, se_weekly)
        crit = _t_crit_95(len(r_pre) + len(r_post) - 2)
    else:
        se = se_poisson
        crit = 1.959964

    ci_low_pct = -1.0 if treated_post == 0 else math.expm1(delta_hat - crit * se)
    ci_high_pct = math.expm1(delta_hat + crit * se)
    ci_low_lift = expected_treated_post * ci_low_pct
    ci_high_lift = expected_treated_post * ci_high_pct

    inconclusive_reasons: list[str] = []
    if len(control_set) < min_control_scopes:
        inconclusive_reasons.append(
            f"Too few control scopes ({len(control_set)} < {min_control_scopes})."
        )
    if len(pre_weeks) < min_weeks or len(post_weeks) < min_weeks:
        inconclusive_reasons.append(
            f"Too few complete weeks (pre={len(pre_weeks)}, post={len(post_weeks)}, min_weeks={min_weeks})."
        )
    if pre_trend["status"] == "divergent":
        inconclusive_reasons.append(
            f"Pre-intervention trend diverged significantly (status={pre_trend['status']}, "
            f"drift={pre_trend['drift_pct']:.1%}); parallel-trends assumption may not hold."
        )
    elif pre_trend["status"] != "parallel":
        inconclusive_reasons.append(
            f"Pre-intervention parallel-trends check did not pass (status={pre_trend['status']})."
        )
    if ci_low_pct <= 0.0 <= ci_high_pct:
        inconclusive_reasons.append(
            f"95% confidence interval for estimated lift includes zero ([{ci_low_pct:.1%}, {ci_high_pct:.1%}])."
        )

    value_status = "inconclusive" if inconclusive_reasons else "measured"

    return {
        **base_result,
        "value_status": value_status,
        "control_growth_ratio": round(control_growth_ratio, 6),
        "expected_treated_post": round(expected_treated_post, 2),
        "estimated_lift": round(estimated_lift, 2),
        "estimated_lift_pct": round(estimated_lift_pct, 6) if estimated_lift_pct is not None else None,
        "estimated_lift_ci_95": [round(ci_low_lift, 2), round(ci_high_lift, 2)],
        "estimated_lift_pct_ci_95": [round(ci_low_pct, 6), round(ci_high_pct, 6)],
        "pre_trend": pre_trend,
        "reason": " ".join(inconclusive_reasons) if inconclusive_reasons else None,
    }
