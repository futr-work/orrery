"""Meridian-ready weekly measurement export and lightweight SEO/AEO causal lift."""
from __future__ import annotations

import csv
from datetime import date, timedelta
from pathlib import Path
import re

MERIDIAN_EXPORT_SCHEMA_VERSION = "meridian-weekly-export.v1"
GEO_MIN_WEEKS = 104
NATIONAL_MIN_WEEKS = 156
MIN_GEOS_FOR_GEO_MODEL = 5
MIN_DATA_POINTS_PER_EFFECT = 5.0
IDEAL_DATA_POINTS_PER_EFFECT = 10.0

_GEO_SCOPE = re.compile(r"^Geo:\s*(.+)$", re.IGNORECASE)
_QUERY_SCOPE = re.compile(r"^Query:\s*(.+)$", re.IGNORECASE)
_NON_SUMMABLE_METRICS = frozenset({"gsc_ctr", "gsc_position", "gsc_indexed", "aeo_retrieval", "aeo_mention", "aeo_citation"})


def _normalize_text(value: str) -> str:
    return re.sub(r"\s+", " ", value.strip().lower())


def classify_query_brand(query: str, brand_terms: list[str] | tuple[str, ...] | None) -> bool | None:
    """Return True if query matches any brand term, False if non-branded, None if no brand terms provided."""
    cleaned_terms = [_normalize_text(term) for term in (brand_terms or []) if isinstance(term, str) and term.strip()]
    if not cleaned_terms:
        return None
    normalized_query = _normalize_text(query)
    if not normalized_query:
        return False
    return any(term in normalized_query for term in cleaned_terms)


def _is_complete_mon_sun_week(start_str: str, end_str: str) -> tuple[date, date] | None:
    try:
        start = date.fromisoformat(start_str)
        end = date.fromisoformat(end_str)
    except (TypeError, ValueError):
        return None
    if start.weekday() != 0 or end - start != timedelta(days=6):
        return None
    return start, end


def _extract_geo(scope: str, default_geo: str) -> str | None:
    if scope == "Property":
        return default_geo
    match = _GEO_SCOPE.match(scope or "")
    if match:
        return match.group(1).strip()
    return None


def _flatten_observations(source) -> list[dict]:
    """Accept either a flat list of observation dicts or an overview dict from MeasurementService.overview()."""
    if isinstance(source, list):
        return source
    if isinstance(source, dict) and "properties" in source:
        flat: list[dict] = []
        for prop in source.get("properties", []):
            for series in prop.get("series", []):
                flat.extend(series.get("history", []))
        return flat
    raise ValueError("observations must be a list of observation dicts or an overview dict")


def build_meridian_weekly_export(
    observations,
    domain: str,
    *,
    brand_terms: list[str] | tuple[str, ...] | None = None,
    default_geo: str = "US",
    paid_channel_count: int = 0,
) -> dict:
    """Project Orrery observations into a summable Monday-Sunday Meridian-ready weekly dataset + readiness report."""
    if not isinstance(domain, str) or not domain.strip():
        raise ValueError("domain must be a non-empty string")
    target_domain = domain.strip().lower().rstrip(".")
    flat = _flatten_observations(observations)

    # Keyed by (week_start_iso, geo)
    buckets: dict[tuple[str, str], dict] = {}
    excluded_non_summable = 0
    brand_split_observed = False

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

    for obs in flat:
        if str(obs.get("domain", "")).strip().lower().rstrip(".") != target_domain:
            continue
        metric = obs.get("metric")
        if metric in _NON_SUMMABLE_METRICS:
            excluded_non_summable += 1
            continue
        week = _is_complete_mon_sun_week(obs.get("start_date"), obs.get("end_date"))
        if week is None:
            continue
        week_start_iso = week[0].isoformat()
        scope = str(obs.get("scope", ""))
        numerator = obs.get("numerator")
        if numerator is None:
            continue

        geo = _extract_geo(scope, default_geo)
        if geo is not None:
            row = _bucket(week_start_iso, geo)
            if metric == "gsc_clicks":
                row["organic_clicks"] = int(numerator)
            elif metric == "gsc_impressions":
                row["organic_impressions"] = int(numerator)
            elif metric == "signup_click_rate":
                # Use summable numerator (verified signup clicks), never the rate.
                row["verified_signups"] = int(numerator)
            continue

        query_match = _QUERY_SCOPE.match(scope)
        if query_match and metric == "gsc_clicks":
            is_branded = classify_query_brand(query_match.group(1), brand_terms)
            if is_branded is not None:
                brand_split_observed = True
                row = _bucket(week_start_iso, default_geo)
                field = "organic_branded_clicks" if is_branded else "organic_non_branded_clicks"
                row[field] = (row[field] or 0) + int(numerator)

    rows = [buckets[k] for k in sorted(buckets.keys())]
    geos = sorted({r["geo"] for r in rows})
    weeks = sorted({date.fromisoformat(r["time"]) for r in rows})

    missing_weeks = 0
    if len(weeks) >= 2:
        expected_span = ((weeks[-1] - weeks[0]).days // 7) + 1
        missing_weeks = max(0, expected_span - len(weeks))

    geos_count = len(geos)
    weeks_collected = len(weeks)
    is_geo_model = geos_count >= MIN_GEOS_FOR_GEO_MODEL
    min_weeks_required = GEO_MIN_WEEKS if is_geo_model else NATIONAL_MIN_WEEKS
    total_observations = len(rows)

    # Parameters ("effects") heuristic aligned with Google Meridian guidance:
    # paid channels + 1 organic channel + 1 brand GQV control + ~2 seasonal/time-effect knots per year.
    years_covered = max(1, round(weeks_collected / 52.0)) if weeks_collected else 1
    estimated_effects = max(1, paid_channel_count + 1 + (1 if brand_split_observed else 0) + (2 * years_covered))
    data_points_per_effect = round(total_observations / estimated_effects, 2) if total_observations else 0.0

    blockers: list[str] = []
    if weeks_collected < min_weeks_required:
        blockers.append(
            f"Need at least {min_weeks_required} complete Mon-Sun weeks ({'geo' if is_geo_model else 'national'} model); have {weeks_collected}."
        )
    if missing_weeks > 0:
        blockers.append(f"Found {missing_weeks} missing weekly gap(s) between {weeks[0]} and {weeks[-1]}.")
    if data_points_per_effect < MIN_DATA_POINTS_PER_EFFECT:
        blockers.append(
            f"Data points per effect ({data_points_per_effect}) is below Meridian minimum viable threshold ({MIN_DATA_POINTS_PER_EFFECT})."
        )
    if not brand_split_observed:
        blockers.append(
            "Branded vs. non-branded organic query split is not present; add weekly Query observations + brand terms to control for GQV."
        )

    meridian_ready = (
        weeks_collected >= min_weeks_required
        and missing_weeks == 0
        and data_points_per_effect >= MIN_DATA_POINTS_PER_EFFECT
    )

    return {
        "schema_version": MERIDIAN_EXPORT_SCHEMA_VERSION,
        "domain": target_domain,
        "rows": rows,
        "readiness": {
            "meridian_ready": meridian_ready,
            "model_scope": "geo" if is_geo_model else "national",
            "geos": geos,
            "geos_count": geos_count,
            "weeks_collected": weeks_collected,
            "min_weeks_required": min_weeks_required,
            "missing_weeks": missing_weeks,
            "total_observations": total_observations,
            "estimated_effects": estimated_effects,
            "data_points_per_effect": data_points_per_effect,
            "ideal_data_points_per_effect": IDEAL_DATA_POINTS_PER_EFFECT,
            "summable_only": True,
            "excluded_non_summable_observations": excluded_non_summable,
            "brand_split_available": brand_split_observed,
            "blockers": blockers,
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


def write_meridian_csv(export_bundle: dict, output_path: Path) -> Path:
    """Write the Meridian-ready weekly CSV with empty cells for unknown/unmeasured values (never fabricated zeros)."""
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        for row in export_bundle.get("rows", []):
            writer.writerow({col: ("" if row.get(col) is None else row[col]) for col in CSV_COLUMNS})
    return output_path


def _sum_scopes_in_window(
    observations: list[dict],
    scopes: set[str],
    metric: str,
    window_start: date,
    window_end: date,
) -> tuple[int, int]:
    """Sum complete Mon-Sun observations whose [start_date, end_date] lies inside [window_start, window_end]."""
    total = 0
    matched = 0
    for obs in observations:
        if obs.get("metric") != metric or obs.get("scope") not in scopes:
            continue
        week = _is_complete_mon_sun_week(obs.get("start_date"), obs.get("end_date"))
        if week is None:
            continue
        start, end = week
        if start >= window_start and end <= window_end and obs.get("numerator") is not None:
            total += int(obs["numerator"])
            matched += 1
    return total, matched


def compute_intervention_lift(
    observations,
    *,
    treated_scopes: list[str] | set[str],
    control_scopes: list[str] | set[str],
    pre_start: str,
    pre_end: str,
    post_start: str,
    post_end: str,
    metric: str = "gsc_clicks",
    min_baseline: int = 10,
) -> dict:
    """Lightweight Difference-in-Differences (DiD) causal lift for SEO/AEO interventions.

    Compares treated pages/geos against untouched control pages/geos across pre- and post-intervention
    complete Monday-Sunday windows. Fails closed (`value_status: "unknown"`) when baselines are too small.
    """
    if metric in _NON_SUMMABLE_METRICS:
        raise ValueError(f"Metric {metric!r} is not summable; use a count metric such as gsc_clicks")
    treated_set = set(treated_scopes)
    control_set = set(control_scopes)
    if not treated_set or not control_set:
        raise ValueError("Both treated_scopes and control_scopes must be non-empty")
    if treated_set & control_set:
        raise ValueError("treated_scopes and control_scopes must be disjoint")

    pre_s, pre_e = date.fromisoformat(pre_start), date.fromisoformat(pre_end)
    post_s, post_e = date.fromisoformat(post_start), date.fromisoformat(post_end)
    if pre_e >= post_s:
        raise ValueError("Pre-intervention window must end before post-intervention window starts")

    flat = _flatten_observations(observations)
    treated_pre, t_pre_n = _sum_scopes_in_window(flat, treated_set, metric, pre_s, pre_e)
    treated_post, t_post_n = _sum_scopes_in_window(flat, treated_set, metric, post_s, post_e)
    control_pre, c_pre_n = _sum_scopes_in_window(flat, control_set, metric, pre_s, pre_e)
    control_post, c_post_n = _sum_scopes_in_window(flat, control_set, metric, post_s, post_e)

    base_result = {
        "metric": metric,
        "pre_window": {"start_date": pre_start, "end_date": pre_end},
        "post_window": {"start_date": post_start, "end_date": post_end},
        "treated": {
            "scopes_count": len(treated_set),
            "pre_total": treated_pre,
            "post_total": treated_post,
            "pre_observations": t_pre_n,
            "post_observations": t_post_n,
            "raw_delta": treated_post - treated_pre,
        },
        "control": {
            "scopes_count": len(control_set),
            "pre_total": control_pre,
            "post_total": control_post,
            "pre_observations": c_pre_n,
            "post_observations": c_post_n,
            "raw_delta": control_post - control_pre,
        },
    }

    if treated_pre < min_baseline or control_pre < min_baseline or control_post <= 0:
        reason = (
            f"Insufficient baseline denominator (treated_pre={treated_pre}, control_pre={control_pre}, "
            f"control_post={control_post}, min_baseline={min_baseline})."
        )
        return {
            **base_result,
            "value_status": "unknown",
            "expected_treated_post": None,
            "causal_lift": None,
            "causal_lift_pct": None,
            "additive_did": None,
            "reason": reason,
        }

    control_growth_ratio = control_post / control_pre
    expected_treated_post = treated_pre * control_growth_ratio
    causal_lift = treated_post - expected_treated_post
    causal_lift_pct = (causal_lift / expected_treated_post) if expected_treated_post > 0 else None
    additive_did = (treated_post - treated_pre) - (control_post - control_pre)

    return {
        **base_result,
        "value_status": "measured",
        "control_growth_ratio": round(control_growth_ratio, 6),
        "expected_treated_post": round(expected_treated_post, 2),
        "causal_lift": round(causal_lift, 2),
        "causal_lift_pct": round(causal_lift_pct, 6) if causal_lift_pct is not None else None,
        "additive_did": additive_did,
        "reason": None,
    }
