# Portfolio authority, SEO, and AI-visibility audit

Observed 2026-11-09 UTC. This is the bounded handoff for `authority-seo-pod`; it is not a claim that the inaccessible pod executed a separate model synthesis. No production change, workspace creation, paid lookup, or issue creation was performed.

## Reproducibility and evidence boundary

Orrery was run with `SiteScanner().scan(url, {"crawl_mode":"full","max_pages":50,"max_requests":100,"max_seconds":45})`. The runtime could not reach any public host, so every receipt stopped at `robots_unavailable`. Those failures are retained below; browser/search observations supplement them and are never relabeled as Orrery crawl results. Rendered schema, indexing, Core Web Vitals, backlinks, GSC, analytics, conversions, and native consumer-AI citations remain unknown. Static HTML was not used to assert that schema is absent.

| Property | Canonical domain | Canonical workspace source | Owning repository | Orrery evidence receipt |
|---|---|---|---|---|
| MediWells | `mediwells.com` | registry `mediwells`, active, `/Users/admin/orca/mediwells.com` | unresolved: registry does not name a Git repository | `scan_b7081fe33616922c`, 2026-11-09T21:32:09Z, partial |
| QuoteOtter | `quoteotter.com` | registry `quoteotter`, active; legacy `quote-otter` is also present | unresolved: active workspace role is operations and registry does not identify the public-site repository | `scan_f215fdf6209e3eaf`, 2026-11-09T21:32:09Z, partial |
| CallFinix | unresolved | no registry entry and no reproducible public result found | unresolved | `scan_37c5fc3ce688e052` is only a failed probe of the unconfirmed candidate `callfinix.com`; it does **not** establish canonical identity |
| Assured Final Expense | `assuredfinalexpense.com` | registry `assuredfinalexpense`, active | unresolved: registry supplies a workspace, not repository identity | `scan_aa7e1e32d80c6419`, 2026-11-09T21:33:07Z, partial |
| CallExchange | `callexchange.io` | registry `callexchange`, active; role explicitly names the live domain | unresolved: registry supplies a workspace, not repository identity | `scan_5cf13bca74ebbbed`, 2026-11-09T21:33:07Z, partial |
| BirthVerse | `birthverse.com` | registry `birthverse`, legacy, project names the domain | unresolved: no current path or repository identity | `scan_236a5b50b0899208`, 2026-11-09T21:33:07Z, partial |

The “remaining portfolio” inventory is limited to registry records whose role/project names a public commercial website and whose domain could be independently opened: Assured Final Expense, CallExchange, and BirthVerse. Health Coverage Pros was a plausible registry candidate, but its canonical domain could not be confirmed/opened, so it remains an inventory candidate rather than an audited property. Flohub, Funnel Ventures, Fractional Owner, Pearl Financing, and insurance-leadgen records do not establish a currently public owner-controlled domain. Agent tools, pods, operator repositories, infrastructure, private business systems, and third-party brands were excluded.

## Property assessments

### MediWells

Public evidence: [homepage](https://mediwells.com/), [privacy policy](https://mediwells.com/privacy-policy). The homepage exposes useful plain-language FAQs, a Care Concierge/clinician responsibility split, resource links, legal footer identity, address, phone, privacy and terms. That makes answer extraction and entity interpretation materially better than an anonymous lead page. The highest-confidence opportunity is to attach named authors, clinical reviewers, review dates, and primary-source citations to medical guides; the browser capture did not expose those signals. Verify them on representative rendered resource pages before implementation. Technical crawl/indexation, canonicals, sitemap, performance, internal-link completeness, and rendered schema are unknown because the Orrery crawl failed. AI crawler policy and native AI answers were not measured.

Priority queries: “how does online GLP-1 care work”, “online GLP-1 care concierge”, “approved vs compounded GLP-1 drugs”. Comparison set: Ro, Hims & Hers, WeightWatchers Clinic (market hypotheses, not measured ranking competitors).

### QuoteOtter

Public evidence: [homepage](https://quoteotter.com/), [partners](https://quoteotter.com/partners), [terms](https://quoteotter.com/terms), [contact](https://quoteotter.com/contact). Captures show clear task headings, service/category navigation, long-form guides, a professional path, terms, support and role-specific contact routes. Because the site spans home services, insurance, finance, legal, and moving, the implementation opportunity is stronger entity/editorial proof on each high-stakes category: ownership, named editorial review, update dates, source policy, and category-specific credentials. Do not infer a backlink or topical-authority deficit from these captures. Crawl/indexation, canonicals, sitemap, internal-link completeness, performance, rendered schema and bot policy remain unknown.

Priority queries: “compare local service quotes”, “roofing quotes near me”, “compare auto insurance coverage quotes”. Comparison set: Angi, Thumbtack, NerdWallet (market hypotheses only).

### CallFinix

The blocking finding is identity resolution. Neither the canonical registry nor public search established a CallFinix workspace, repository, or domain. `callfinix.com` must not be promoted from failed probe to canonical property. Obtain operator confirmation of brand, domain, and repository, then run the same audit. No SEO, content, schema, bot-access, competitor, query, or AI-citation conclusion is supportable yet, and no workspace was created.

### Assured Final Expense

Public evidence: [homepage](https://assuredfinalexpense.com/). The rendered capture has a clear private/for-profit disclaimer, product explanations, FAQ answer blocks, contact number, and legal-policy links. It also rendered a mojibake availability separator (`Ã¢â‚¬Â¢`) and displays many carrier logos adjacent to “Leading Final Expense Carriers We May Work With.” Fix the encoding defect and make the relationship/substantiation for each displayed logo unambiguous; these are high-confidence trust and accessibility improvements, not claims of regulatory noncompliance. Named licensed/editorial reviewer identity and citations to carrier/state sources are the main authority investment to verify. All crawl and off-site metrics remain unknown.

Priority queries: “compare final expense insurance”, “guaranteed acceptance burial insurance”, “final expense insurance no medical exam”. Comparison set: Policygenius, Choice Mutual, AARP/New York Life (market hypotheses only).

### CallExchange

Public evidence: [homepage](https://callexchange.io/), [resources](https://callexchange.io/resources). Captures show an extractable marketplace definition, buyer/publisher paths, consent/compliance language, privacy navigation, and three focused guides. Add a durable organization/about/contact identity and cite authoritative TCPA/consent sources from the relevant guides after legal review. This improves entity disambiguation and citation worthiness; impact is proposed, not measured. Technical fields, rendered schema, bot policy and off-site authority remain unknown.

Priority queries: “pay per call marketplace”, “inbound calls vs live transfers”, “buyer call quality checklist”. Comparison set: RingPartner, Doppcall, PX (market hypotheses only).

### BirthVerse

Public evidence: [homepage](https://birthverse.com/), [about](https://birthverse.com/about/). The homepage provides crawlable month/day paths, concise calculator explanations, an important disclaimer that the Bible does not assign verses to birthdays, and legal/about navigation. The About capture says verses come from “trusted Bible translations” without naming translation/licensing provenance in the captured text, and mixes Scripture, numerology and astrology under one entity. Name translation sources/licenses and give each topic clear editorial scope and authorship. Validate template canonicals, duplicate day pages, internal links, performance and rendered schema with a successful crawl/browser inspection.

Priority queries: “birthday Bible verse”, “Bible verse for my birthday”, “birth verse calculator”. Comparison set: Bible Gateway, YouVersion, Christianity.com (answer-source hypotheses only).

## Cross-portfolio priority matrix

| Rank | Class | Property | Action | Impact | Confidence | Effort | Dependency |
|---:|---|---|---|---|---|---|---|
| 1 | blocking defect | CallFinix | Operator confirms canonical brand/domain and owning repository; then rerun Orrery | critical | high | low | operator decision |
| 2 | quick win | Assured Final Expense | Correct the rendered mojibake and verify at mobile widths | medium | high | low | resolved site repository |
| 3 | authority investment | Assured Final Expense | Clarify/substantiate displayed carrier relationships and add licensed/editorial reviewer provenance | high | high | medium | compliance review; repository |
| 4 | authority investment | MediWells | Add verifiable author/clinical-review/date/source provenance to medical guides after representative-page verification | high | medium | medium | clinical review; repository |
| 5 | authority investment | QuoteOtter | Add category-specific ownership/editorial/reviewer/source-policy signals on YMYL guides | high | medium | medium | category review; repository |
| 6 | authority investment | CallExchange | Add organization/about/contact identity and primary consent-source citations | medium | high | medium | legal review; repository |
| 7 | quick win | BirthVerse | Name Bible translation and licensing/source provenance in relevant templates | medium | high | low | repository resolution |
| 8 | long-term content | All resolved sites | After crawl access is available, map bounded queries to pages and close evidenced coverage/internal-link gaps | medium | low | high | successful crawl and repository resolution |

## Bounded AI-answer and citation check

The three queries listed per property are the frozen bounded set. Public search confirmed owned pages for MediWells and QuoteOtter, but no native consumer AI or model API observation was collected, so every query is marked `unobserved_ai`. Search presence is not reported as AI visibility. Repeat later on explicitly named surfaces, preserving answer text, citations, time, locale/account state, and engine identity.

## Site-specific follow-up issue drafts

These are drafts only. Repository targets are deliberately blank until operator review resolves canonical ownership; no GitHub issues were opened.

1. **MediWells — add verifiable medical-guide provenance.** Evidence: homepage/resource navigation and `scan_b7081fe33616922c`. Verify representative rendered guide pages first; then add named author/reviewer, qualifications, reviewed date, and primary citations without changing clinical claims. Acceptance: visible provenance, valid links, rendered schema inspected, Orrery rerun.
2. **QuoteOtter — strengthen YMYL category editorial identity.** Evidence: homepage, partner, terms and contact captures plus `scan_f215fdf6209e3eaf`. Define category owner/reviewer/source policy and apply it to priority guides. Acceptance: rendered reviewer/source signals and successful bounded crawl.
3. **Assured Final Expense — repair encoding and carrier trust context.** Evidence: homepage capture plus `scan_aa7e1e32d80c6419`. Fix mojibake; clarify the precise relationship behind displayed carrier marks; add licensed/editorial review where supportable. Acceptance: mobile render check, compliance review, successful rerun.
4. **CallExchange — publish durable marketplace entity provenance.** Evidence: homepage/resources captures plus `scan_5cf13bca74ebbbed`. Add organization/contact identity and authoritative consent citations after legal review. Acceptance: rendered links/provenance and successful rerun.
5. **BirthVerse — document translation and editorial scope.** Evidence: homepage/about captures plus `scan_236a5b50b0899208`. Name translation/license provenance and separate topic review standards. Acceptance: template render/canonical/schema inspection and bounded crawl.

CallFinix has no implementation draft because domain and repository resolution are prerequisites. The draft after resolution should contain only findings from its new receipt. Authority-pod handoff identity is: five confirmed domains, five confirmed receipt IDs above, one separately blocked CallFinix probe, and this exact matrix; unsupported additions should be rejected.
