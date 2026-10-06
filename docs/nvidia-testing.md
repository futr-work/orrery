# NVIDIA captured-source testing

The NVIDIA mode performs actual hosted LLM analysis over a frozen subset of the
saved scan plus a crawl summary. It uses NVIDIA's chat-completions API and the
currently available free prototype model `openai/gpt-oss-20b`. The OpenAI account
and web-search provider remain separate.

## Contracts

- Key configuration accepts `nvidia_api_key` in the existing local `/api/config`
  endpoint without replacing the OpenAI key. Keys stay in process memory.
- Admission requires a configured NVIDIA key and a usable matching-domain scan.
  The scan ID and bounded source records are frozen before dispatch.
- Input is limited to 12,000 UTF-8 bytes and output to 4,096 tokens per request.
  Mission call and time caps are enforced before every model invocation.
- One initial analysis and coordinator decision may produce one follow-up.
  No URLs, network tools or scripts from model output are dispatched.
- Only supplied source IDs can become references. Proposals remain
  `model_proposal`; supplied references are not consumer engine citations.
- Raw HTML and sampled excerpts do not establish rendered-content absence.
  Word-count targets and unmeasured ranking claims are not justified.
- Forge preserves the source set and replaces one actual owned-page passage,
  leaving the derived crawl summary intact. Effects stay experimental.
- Prototype estimates are zero; actual billing/quota is unknown. No automatic
  provider fallback, publishing or recurring analysis is enabled.

## Verification

Provider, API, snapshot, budget, failure, citation and Forge checks use offline
transports. The NVIDIA browser suite uses an actual local server/store and an
explicit fake provider, with no external requests. Hosted attempts are recorded
separately under the operator runtime evidence directory.

## Hosted verification

A real NVIDIA-hosted gpt-oss-20b run completed using the operator's existing
vault credential and the saved QuoteOtter scan. The admitted snapshot contained
a crawl summary and four selected page captures; the original scan held 40
checked URLs. Model proposals preserve source references and remain unverified
SEO advice. One smaller two-call probe stopped at its budget after producing
an answer, proving that follow-up admission did not silently exceed the limit.

Kimi K3 and GLM Flash did not return usable answers within the 90-second request
deadline during this session. Their failed records were retained. No OpenAI API
key, paid provisioning, publishing or automatic fallback was used.

The current suite passed 135 Python tests, 41 client checks and 19 browser
journeys (including four dedicated NVIDIA journeys). Browser fixtures are
separate from the real hosted-model results. Quota and invoice totals remain
unknown; zero local cost estimates are not a billing receipt.

## Stale-dashboard correction

The actual in-app tab was still running the older two-mode dashboard while the
server already had NVIDIA configured. A fresh-browser test missed this state.
The operator tab was inspected, updated and used to run NVIDIA successfully;
five proposals were saved from that interface.

The served UI now has a version marker. Focus, navigation and submission check
for an update without invoking a model. Reload preserves question, brand, mode,
limits and the loaded mission. A server-restart CSRF rejection refreshes the
session and retries exactly once with the same request identity. Other forbidden
responses do not retry. Tests cover stale tabs, draft restoration and one logical
mission after token rotation.
