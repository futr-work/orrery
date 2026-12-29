# Semantic SEO Internal Playbook (`SEM-01`..`SEM-12`)

Reviewed internal playbook distilled from the complete **Koray Tugberk GUBUR — *Semantic SEO Course for Topical Authority*** (all 88 lectures + 7 companion documents, 126,299 words extracted via Apple Silicon `mlx_whisper`, macOS `textutil`, and **MinerU 4.5.6** on 2026-12-28; full verbatim transcripts archived in the owned course folder on LYRA under `transcripts/`).

## Principle Index

| ID | Area | Title | Core Lectures |
| :--- | :--- | :--- | :--- |
| `SEM-01` | `semantic_momentum` | Patternless Publication and Refreshment Frequency (Momentum) | L11, L33 |
| `SEM-02` | `semantic_crawl` | Cost of Retrieval and Crawler Attention Quality Discipline | 00-3, 00-4, L11 |
| `SEM-03` | `semantic_timing` | Flat Algorithmic Season Launches and Core-Update Rankability Tiers | 00-4, L11 |
| `SEM-04` | `semantic_architecture` | Central Entity, Source Context, Central Search Intent, and Site-Wide N-grams | 00-3, L03–L05, L81–L82 |
| `SEM-05` | `semantic_architecture` | Core vs. Outer Topical Map Architecture, Topical Borders, and Attribute Filtration | L03, L07, L15–L19, L29, L81–L83 |
| `SEM-06` | `semantic_ir_zones` | Information Retrieval (IR) Zones Synchronization | L06–L08, L10, L30, L32 |
| `SEM-07` | `semantic_structure` | Macro vs. Micro Context, Main vs. Supplementary Content, and Contextual Borders | L09, L14, L36–L38, L43, L45, L56 |
| `SEM-08` | `semantic_authorship` | Algorithmic Authorship: Subordinate Text, First Word Sequence, and Exact Definitive Answers | 00-4, L13, L43–L44, L67–L72, L76–L79 |
| `SEM-09` | `semantic_extraction` | Multi-Format Information Extraction Points and Format Cannibalization Guard | L43–L44, L46, L48, L58, L60, L84–L85 |
| `SEM-10` | `semantic_linking` | Anchor Text Matching, Pre-Link Justification, and Non-Reciprocal Link Flow | 00-4, L13, L18, L23, L42–L43, L53, L59, L73, L80 |
| `SEM-11` | `semantic_eav` | Consistent E-A-V Knowledge Base, Inline Entity Citations, and Distributional Semantics | L48–L50, L65, L67–L70, L74, L76–L78 |
| `SEM-12` | `semantic_quality_nodes` | Quality Nodes, 3-Column Query Sourcing, and Semantic Content Item Briefs | 00-4, L21, L26, L28–L29, L34–L35, L80, L84–L85 |

## Automated `sitescan.py` Checks Wired to This Playbook
- **Redundant URL Path Segments (`SEM-06`, L07/L10):** Flags repeated words across adjacent URL path segments (e.g., `/germany/germany-life/`).
- **Numbered Citation Jump-Link Dumps (`SEM-11`, L49/L67/L70):** Flags pages with ≥3 bracketed numeric footnote links (`[1]`, `[2]`, `[3]`) and recommends inline named-entity attribution.
- **First-Word Opening Link Anti-Pattern (`SEM-10`, L73):** Flags pages where an opening paragraph immediately following an `H1`/`H2` begins directly with an internal `<a>` link before defining the entity or stating the predicate.
