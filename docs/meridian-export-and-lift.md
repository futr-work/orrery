# Meridian-Ready Weekly Export & SEO/AEO Causal Lift

Orrery stays zero-dependency Python 3.11 + SQLite / Cloudflare Workers. Heavy Bayesian Marketing Mix Modeling (Google Meridian) runs offline in a dedicated worker or B2B audit ship, never inside Orrery's runtime.

This spec defines two zero-dependency building blocks in [`meridian_export.py`](../meridian_export.py):

1. **Meridian-Ready Weekly Export (`meridian-weekly-export.v1`)** — projects Orrery's Measurement Pod / SQLite observations into a summable Monday–Sunday weekly CSV + readiness manifest.
2. **Lightweight SEO/AEO Causal Lift (`compute_intervention_lift`)** — Difference-in-Differences (DiD) counterfactual lift comparing treated pages/geos against untouched control pages/geos on the same site.

---

## 1. Meridian-Ready Weekly Export Contract

### Invariants
- **Complete Monday–Sunday weeks only:** Partial weeks are ignored so every row matches Meridian's weekly cadence.
- **Summable volume metrics only:** Exports `organic_clicks`, `organic_impressions`, `organic_branded_clicks`, `organic_non_branded_clicks`, and `verified_signups` (from `signup_click_rate` numerator). Rate metrics (`gsc_ctr`, `gsc_position`, `aeo_*`) are excluded because Meridian requires summable inputs.
- **Branded vs. Non-Branded split (GQV control):** Weekly `Query: <term>` observations are classified against explicit `--brand-term` strings so downstream MMM models can separate paid search from brand demand. If no query split is present, columns remain blank (never fabricated zeros) and `brand_split_available` is `false`.
- **Geo preservation:** `Geo: <region>` scopes are preserved per row; `Property` rows default to `--default-geo` (e.g., `US`).

### Readiness Gates (Fail-Closed)
| Gate | Geo Model (`>= 5` geos) | National Model (`< 5` geos) |
| :--- | :--- | :--- |
| Minimum complete Mon–Sun weeks | **104 weeks** (2 years) | **156 weeks** (3 years) |
| Missing weekly gaps | **0** | **0** |
| Data points per modeled effect | **>= 5.0** minimum (**10–15** ideal) | **>= 5.0** minimum (**10–15** ideal) |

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

## 2. Lightweight SEO/AEO Causal Lift (Difference-in-Differences)

When a property is pure-SEO or too young for full MMM, raw 28-day vs. prior-28-day deltas confuse site-wide seasonality with content/schema/AEO impact.

`compute_intervention_lift(...)` compares:
- **Treated scopes** (pages or geos updated with new answer blocks, schema, or BOFU pages)
- **Control scopes** (disjoint untouched pages or geos on the same site)

across non-overlapping complete Mon–Sun `pre` and `post` windows:

- `control_growth_ratio = control_post / control_pre`
- `expected_treated_post = treated_pre * control_growth_ratio`
- `causal_lift = treated_post - expected_treated_post`
- `causal_lift_pct = causal_lift / expected_treated_post`

Consistent with Orrery's zero-denominator invariant, if `treated_pre < min_baseline`, `control_pre < min_baseline`, or `control_post <= 0`, the function fails closed with `value_status: "unknown"` and `causal_lift: null`.
