# Orrery

A runnable local SEO/AEO research MVP: create a project, run a bounded research
mission, inspect evidence and adaptive task changes, test a candidate passage in
Forge, record a decision, and export the result.

## Run

Requires Python 3.11 or later. No packages, Node build, or database service needed.

```sh
python3 orrery.py --port 8787 --data-dir "$HOME/Library/Application Support/Orrery"
```

Open http://127.0.0.1:8787. Data persists in SQLite at the specified directory.
The server binds to loopback and is a single-operator pilot, not a publicly hosted
multi-tenant service.

## First run

Click **Try an example** at the top. Orrery selects a fictional brand, fills in a
buyer question, and runs a free demo. The result says whether the brand appeared
and its website was cited, shows the saved answer, and explains what to do next.

For your own company, click **Use my brand** (or select an existing brand).
Save its brand name, website and business type. Enter a question a customer would
ask, such as “What are the best car insurance comparison websites?” Connect your
existing OpenAI API key, select **Live research**, then click **Research this question**.
Demo mode uses fictional evidence even when your own brand is selected.

To update a saved brand, select it and click **Edit selected brand**, change the
fields, then click **Save changes**. **Add a new brand** is a separate action.
Repeated submissions for the same brand and website reuse the existing entry;
a different business type requires an explicit edit. Old research retains the
brand, website and business type from when it ran, including in exports and Forge.
Previously created duplicate records remain available with their research.

To try a content change, click **Test a better passage**, write a factual paragraph,
then click **Compare before and after**. This tests the passage against fixed
evidence; it does not publish anything. Research limits and the task history are
available in expandable sections. Download the saved report as Markdown or JSON.

## Research modes

**Rehearsal** works immediately without keys. Its authored fictional software,
product, and local-business corpus is searched and analyzed by rule-based workers.
Findings, task changes, and baseline/intervention differences are computed from
that evidence; they are not measurements of a real answer engine.

**Live OpenAI** uses the Responses API and web search, then a bounded model-driven
coordinator can request a follow-up answer or owned-source inspection based on
the collected evidence. Configure an existing API key with Connect OpenAI, or
provide OPENAI_API_KEY when starting the server. The UI-entered key lives only
in that server process and is not stored in SQLite, browser storage, or exports.
Restarting clears a UI-entered key. Live results are native API observations,
not consumer ChatGPT visibility measurements.

No model API key was present during this build. Live request/response behavior
is exercised with offline fixtures; real provider authentication and answer
quality still require a configured account.

## Forge

Select a finding and review/edit a factual candidate passage. Forge compares the
same question under a frozen baseline and an owned-passage intervention.
Rehearsal reruns the local retriever/answer generator; live runs two controlled
model requests without web search. Zero or negative changes are valid.
A replay result is not evidence that a published page improved live visibility.

## Controls

Mission call, time, and local cost-reservation ceilings are enforced before
dispatch. Cancellation stops new work; an already dispatched request can finish.
Reservations and estimated costs are separate from billed totals, which are
unknown because the app does not fetch provider billing. The conservative
reservation policy uses a fixed bounded model and sizes, not a guaranteed invoice
cap. API failures do not silently become rehearsal findings.

Projects, raw answer observations, short source excerpts, findings, tasks, decisions,
and experiments persist. Repeated client request IDs do not create another mission.
Exports preserve evidence mode and source identity.

## Verify

```sh
python3 -m unittest discover -s tests -v
python3 -m py_compile orrery.py swarm.py providers.py
node --check public/app.js
```

Tests use temporary data and offline transports; they do not call paid providers.

## Included and deferred

Included: local projects, one live provider adapter, role/task timeline, observed
mentions/citations, source inspection, evidence-qualified findings, cancellation,
budget controls, decisions, Forge, and Markdown/JSON exports.

Deferred: public hosting, organization login/SSO, six-engine consumer collection,
licensed keyword/backlink inventories, automated billing, CMS publishing, and
recurring portfolio monitoring.

The original `prototype/orrery.html` remains unchanged as the user's reference.
Planning in `_bmad-output/` is retained; the latest user request superseded BMAD
menus with immediate implementation. See `docs/mvp-build.md` for the build contract.

## Provider references

- [OpenAI web search](https://developers.openai.com/api/docs/guides/tools-web-search)
- [OpenAI pricing](https://developers.openai.com/api/docs/pricing)
- [Structured outputs](https://developers.openai.com/api/docs/guides/structured-outputs)
