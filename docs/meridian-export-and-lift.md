# Meridian-Ready Weekly Export & SEO/AEO Intervention Lift

Orrery stays zero-dependency Python 3.11 + SQLite / Cloudflare Workers. Heavy Bayesian Marketing Mix Modeling (Google Meridian) runs offline in a dedicated worker or B2B audit ship, never inside Orrery's runtime.

This spec defines two zero-dependency building blocks in [`meridian_export.py`](../meridian_export.py):

1. **Meridian-Ready Weekly Export (`meridian-weekly-export.v1`)** — projects Orrery's Measurement Pod / SQLite observations into a summable Monday–Sunday weekly CSV + readiness manifest.
2. **Lightweight SEO/AEO Intervention Lift (`compute_intervention_lift`)** — Difference-in-Differences (DiD) counterfactual lift comparing treated pages/geos against disjoint untouched control pages/geos on the same domain.

---

## 1. Meridian-Ready Weekly Export Contract

### Invariants
- **Complete Monday–Sunday weeks only:** Partial weeks are ignored so every row matches Meridian's weekly cadence.
- **Summable volume metrics only:** Exports `organic_clicks`, `organic_impressions`, `organic_branded_clicks`, `organic_non_branded_clicks`, and `verified_signups` (from `signup_click_rate` numerator, representing verified signup clicks). Rate metrics (`gsc_ctr`, `gsc_position`, `gsc_indexed`, `aeo_*`) are excluded because Meridian requires summable inputs.
- **Never mix `Property` and `Geo:` rows:** If `Geo: <region>` observations exist for the target domain, only canonicalized uppercase `Geo:` rows are exported (`Property` rows are excluded to prevent double-counting national totals alongside sub-national geos). Otherwise, `Property` rows are exported under `--default-geo` (e.g., `US`).
- **Token-boundary brand split (GQV control):** In `Property` mode, weekly `Query: <term>` observations are classified against explicit `--brand-term` tokens using word-boundary matching (so `ring` does not match `hiring`) and attached only to weeks with `Property` rows. National query splits are never attached to sub-national `Geo:` rows, and readiness reports `brand_split_weeks`, `brand_split_week_coverage`, and `brand_split_click_share`.
- **Single-method integrity:** Duplicate `(metric, scope, week)` rows or conflicting `method` values within the same metric/granularity raise `ValueError` unless filtered explicitly via `--method` / `method=...`.
- **Fail-closed CLI:** Exiting nonzero when no rows match `--domain` or when `--paid-channels < 0`; manifests always include `schema_version` and `domain`.

### Readiness Gates (Fail-Closed)
`meridian_ready` (aliased as `organic_inputs_ready`) is strictly `not blockers`. Advisory notes (geo population merge requirement, paid media merge reminder, optional/partial brand split) live in `warnings`.

| Gate | Geo Model (`>= 5` geos) | National Model (`< 5` geos) |
| :--- | :--- | :--- |
| Minimum complete Mon–Sun weeks | **104 weeks** (2 years) | **156 weeks** (3 years) |
| Missing weekly gaps (checked per geo) | **0** | **0** |
| Required organic/KPI columns (`organic_clicks`, `organic_impressions`, `verified_signups`) | **100% populated** across every geo × week | **100% populated** across every week |
| Complete data points per modeled effect | **>= 5.0** minimum (**10–15** ideal) | **>= 5.0** minimum (**10–15** ideal) |
| Geo population table (`population_required`) | Flagged in readiness + `warnings` | Not required |

### CLI Usage
```sh
python3 scripts/export_meridian_weekly.py \
  --domain callfinix.com \
  --data-dir "$HOME/Library/Application Support/Orrery" \
  --csv /tmp/callfinix-meridian-weekly.csv \
  --manifest /tmp/callfinix-meridian-readiness.json \
  --brand-term callfinix \
  --brand-term "call finix" \
  --paid-channels 3
```

---

## 2. Lightweight SEO/AEO Intervention Lift (Difference-in-Differences)

When a property is pure-SEO or too young for full MMM, raw 28-day vs. prior-28-day deltas confuse site-wide seasonality with content/schema/AEO impact.

`compute_intervention_lift(observations, domain, ...)` compares:
- **Treated scopes** (pages or geos updated with new answer blocks, schema, or BOFU pages)
- **Control scopes** (disjoint untouched pages or geos on the same domain; `Property` is rejected as a control because it contains treated traffic)

across non-overlapping, Mon–Sun aligned `pre` and `post` windows:

- `control_growth_ratio = control_post / control_pre`
- `expected_treated_post = treated_pre * control_growth_ratio`
- `estimated_lift = treated_post - expected_treated_post`
- `estimated_lift_pct = estimated_lift / expected_treated_post`

### Fail-Closed & Diagnostic Guarantees
- **Domain & method isolation:** Filters strictly on `domain`, rejects duplicate `(metric, scope, week)` rows, and rejects mixed `method` values unless `method=...` is passed explicitly.
- **Full scope × week coverage:** Missing `(scope, week)` observations in any of the four cells are never treated as `0`; the function returns `value_status: "unknown"` with `missing_cells` populated.
- **Baseline floor:** Requires `treated_pre >= min_baseline`, `control_pre >= min_baseline`, and `control_post >= min_baseline` (default `50`), otherwise returns `value_status: "unknown"`.
- **Uncertainty & pre-trend diagnostics:** Computes a 95% confidence interval combining Poisson count noise and empirical weekly log-ratio variance (`estimated_lift_ci_95`, `estimated_lift_pct_ci_95`) plus a split-pre-period `pre_trend` check. Returns `value_status: "inconclusive"` when there are too few control scopes or weeks, when pre-trends diverge significantly, or when the 95% CI includes zero.
