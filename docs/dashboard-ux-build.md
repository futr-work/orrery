# Dashboard UX correction

The user requested a full UX skill because the dashboard is very confusing.
Product Design's screenshot-led audit cannot be completed while the existing
localhost browser URL-policy block remains. Do not retry through another browser,
raw CDP, a renderer, screenshots from old runs, or another automation surface.
Use the critique + accessibility audit skills for a clearly labeled source-based
review, then implement the authorized UX corrections. Live visual validation
remains unverified, not a passing score.

## User task
1. Enter a website and scan it without model credentials.
2. Read a short, prioritized result with its evidence and coverage.
3. Optionally choose a buyer question and test AI answers after connecting a key.
4. Reopen reports without triggering another crawl or model call.

## Information architecture
Three views in the same local app: Website check, AI answers, Saved reports.
Only one main view visible at a time. Native button navigation, aria-current and
labeled regions; normal keyboard Tab/Enter support, focus on a selected view's
heading after explicit navigation. No added routes, packages or dependencies.
Keep the existing ink/cream/teal palette and typography; simplify competing boxes
and duplicate tutorial/promotional sections instead of introducing a new theme.

Proposed stable hooks: #workspace-nav, #nav-website, #nav-answers, #nav-reports;
#view-website, #view-answers, #view-reports. showWorkspace(view, options?) controls
navigation state and visibility; initial view is website. Retain existing API and
form/renderer IDs wherever possible. State is client view state, not another task
or project continuity system. No database or data removal.

Website check: one URL input and Scan website as primary action. Optional limits
stay collapsed. Show latest cached result, pages checked, primary issue count,
time/source and a clear next action. Page-limit partial status means a finished
sample, not a broken scan. Other incomplete/error cases explain what was not
checked. No overall SEO/AI visibility score. Evidence/recheck/page facts/schema
and request/debug data use optional disclosure. Suggested questions advance to
AI answers and fill the form; never auto-dispatch.

AI answers: short project selector instead of a six-card project wall. Project
management is collapsed or a native dialog; existing IDs/history remain intact.
Scope/live-connection explanation appears here, not above the website scan.
Real research must not silently default to fictional demo data when a scan question
is selected with no key. Require key or explicit demo choice. Demo remains clearly
labeled and secondary; Try an example is an explicit demo action. Guard the submit
handler as well as button state so an empty mode cannot fall back to sandbox.
Passage comparison and operator decision appear only when relevant results exist,
with supporting detail collapsed. Source/answer inspection stays functional.

Saved reports: scan and answer histories live here; opening a scan navigates to
Website check and opening research navigates to AI answers. Read-only history
loads and navigation cause no POST, crawl or model calls. Clearly label Website
scan, Live API observation and Demo records.

Errors: persistent inline feedback near scan/question forms (role=alert) rather
than toast-only recovery. Required labels, error association and visible focus.
Keep toasts for supplementary success. Respect reduced-motion preferences.

## Ownership and verification
Frontend executor: public/index.html, public/app.js, public/style.css only.
Test engineer: tests/test_scan_ui.mjs and tests/test_dashboard_ui.mjs only.
UX reviewer: docs/ux-review-2026-10-05.md only, original source at
6dbdc43d39e8502e325f3a3787f2c879df1145de; no backend edits.
Root: coordination, docs, source findings validation and final integration.
You are not alone; don't revert other changes. No agent commits or recursive
delegation. Use canonical bin/aw run orrery commands. Root stages atomic batches.

Behavioral Node tests: one visible main view, labeled navigation and active state;
question handoff changes view without POST /api/missions; no-key real question
cannot submit a demo implicitly; explicit demo still works; report navigation is
GET-only; persistent input errors; data/evidence text escaping. Keep the original
scanner, API and project regressions. No live paid calls or browser bypasses.
Static CSS/semantic checks support the source review but do not prove WCAG or
visual fidelity. Do not declare a complete screenshot audit without new captures.
