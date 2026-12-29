"""Reviewed editorial principles applied to captured facts, never substituted for them."""
from __future__ import annotations

import copy
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re
from typing import Any
from urllib.parse import urlparse


CATALOG_PATH = Path(__file__).resolve().parent / 'docs/research/backlinko/principles.jsonl'
PLAYBOOK_PATHS = (
    Path(__file__).resolve().parent / 'docs/research/compact-keywords/principles.jsonl',
    Path(__file__).resolve().parent / 'docs/research/semantic-seo/principles.jsonl',
)
MAX_CATALOG_BYTES = 128_000
MAX_CARDS = 64
MAX_PAGE_REVIEWS = 20


def _parse_catalog_file(path: Path, *, allow_internal: bool = False) -> tuple[dict[str, dict[str, Any]], bytes]:
    if path.stat().st_size > MAX_CATALOG_BYTES:
        raise ValueError('catalog too large')
    raw = path.read_bytes()
    rows = [json.loads(line) for line in raw.decode('utf-8').splitlines() if line.strip()]
    if not 0 < len(rows) <= MAX_CARDS:
        raise ValueError('invalid catalog size')
    cards: dict[str, dict[str, Any]] = {}
    for row in rows:
        ident = row['id']
        url = str(row.get('source_url') or '')
        parsed = urlparse(url)
        source_type = str(row.get('source_type') or ('internal_playbook' if allow_internal else 'public_url'))
        if allow_internal:
            if source_type != 'internal_playbook':
                raise ValueError('playbook catalog must only contain internal_playbook rows')
            if not re.fullmatch(r'(?:BOFU|SEM)-\d{2}', ident) or ident in cards:
                raise ValueError('invalid playbook principle id')
            if parsed.scheme != 'internal' or not parsed.netloc or len(url) > 2048:
                raise ValueError('invalid internal playbook source URL')
            if row.get('review_status') != 'reviewed_internal_playbook':
                raise ValueError('unreviewed playbook source')
        else:
            if source_type != 'public_url':
                raise ValueError('primary catalog must only contain public_url rows')
            if not re.fullmatch(r'(?:TECH|AEO|CONTENT)-\d{2}', ident) or ident in cards:
                raise ValueError('invalid principle id')
            if parsed.scheme != 'https' or parsed.netloc != 'backlinko.com' or not parsed.path.startswith('/') or len(url) > 2048:
                raise ValueError('invalid source URL')
            if row.get('review_status') != 'complete_extracted_main_text_reviewed':
                raise ValueError('unreviewed source')
        card = {key: row.get(key) for key in ('id', 'area', 'title', 'source_url', 'authors', 'updated_at', 'principle', 'acceptance_criteria', 'caveats')}
        card['source_type'] = source_type
        for key in ('title', 'principle'):
            if not isinstance(card[key], str) or not card[key] or len(card[key]) > 1500:
                raise ValueError('invalid principle text')
        for key in ('acceptance_criteria', 'caveats'):
            items = card[key]
            if not isinstance(items, list) or len(items) > 8 or any(not isinstance(x, str) or len(x) > 1000 for x in items):
                raise ValueError('invalid principle criteria')
        cards[ident] = card
    return cards, raw


@lru_cache(maxsize=1)
def _load_catalog() -> tuple[dict[str, dict[str, Any]], str]:
    try:
        cards, primary_raw = _parse_catalog_file(CATALOG_PATH, allow_internal=False)
    except (OSError, UnicodeError, ValueError, KeyError, TypeError):
        return {}, ''
    hasher = hashlib.sha256(primary_raw)
    for playbook_path in PLAYBOOK_PATHS:
        if not playbook_path.is_file():
            continue
        try:
            playbook_cards, playbook_raw = _parse_catalog_file(playbook_path, allow_internal=True)
            if any(ident in cards for ident in playbook_cards):
                continue
            if len(cards) + len(playbook_cards) > MAX_CARDS:
                continue
            cards.update(playbook_cards)
            hasher.update(playbook_raw)
        except (OSError, UnicodeError, ValueError, KeyError, TypeError):
            continue
    return cards, hasher.hexdigest()[:16]


def knowledge_summary() -> dict[str, Any]:
    cards, version = _load_catalog()
    external_count = sum(1 for card in cards.values() if card.get('source_type') != 'internal_playbook')
    playbook_count = sum(1 for card in cards.values() if card.get('source_type') == 'internal_playbook')
    publisher = 'Backlinko + Compact Keywords & Semantic SEO (internal)' if playbook_count else 'Backlinko'
    return {
        'status': 'active' if cards else 'unavailable',
        'reviewed_sources': external_count,
        'playbook_status': 'active' if playbook_count else 'unavailable',
        'playbook_principles': playbook_count,
        'version': version,
        'publisher': publisher,
        'scope': 'Reviewed original principles and internal BOFU playbooks guide recommendations and drafting; customer-page facts remain separate evidence.',
        'coverage_note': 'Only the reviewed external sources and internal playbooks are active. The wider 475-source discovery index is not treated as fully reviewed advice.',
        'effect_on_search': 'not_measured',
    }


def principles_for(*ids: str) -> list[dict[str, Any]]:
    """Return selected cards, or the reviewed external catalog when no IDs are supplied."""
    cards, _version = _load_catalog()
    if ids:
        return [copy.deepcopy(cards[ident]) for ident in dict.fromkeys(ids) if ident in cards]
    return [copy.deepcopy(card) for card in cards.values() if card.get('source_type') != 'internal_playbook']


def playbook_principles() -> list[dict[str, Any]]:
    """Return all reviewed internal playbook cards (e.g. Compact Keywords BOFU-*)."""
    cards, _version = _load_catalog()
    return [copy.deepcopy(card) for card in cards.values() if card.get('source_type') == 'internal_playbook']


def guidance_for_action(action: dict[str, Any]) -> list[dict[str, Any]]:
    if action.get('kind') == 'metadata_review' or action.get('action_type') == 'metadata_review':
        return principles_for('TECH-02', 'TECH-03')
    requested = action.get('suggested_guidance_ids')
    if isinstance(requested, list):
        selected = principles_for(*(x for x in requested[:6] if isinstance(x, str)))
        if selected:
            return selected
    fields = {str(x.get('field') or '').lower() for x in action.get('evidence', []) if isinstance(x, dict)}
    title = str(action.get('title') or '').lower()
    kind = str(action.get('kind') or '').lower()
    if any('canonical' in x for x in fields) or 'canonical' in title:
        ids = ('TECH-02', 'TECH-03')
    elif 'redundant_url_segments' in fields or kind == 'ir_zone' or re.search(r'\b(redundant\s+words\s+repeated|ir\s+zone)\b', title):
        ids = ('TECH-03', 'SEM-06')
    elif 'numbered_citation_links' in fields or kind in {'citation_dump', 'eav_consistency'} or re.search(r'\b(footnote\s+citation|e-a-v|knowledge\s+base)\b', title):
        ids = ('SEM-11', 'CONTENT-03')
    elif 'first_word_heading_link_count' in fields or kind == 'first_word_link' or re.search(r'\bopening\s+paragraph\s+after\s+heading\s+begins\s+with\s+a\s+link\b', title):
        ids = ('TECH-04', 'SEM-10')
    elif kind in {'click_depth', 'hub_architecture'}:
        ids = ('TECH-04', 'BOFU-04')
    elif 'link' in kind or 'internal link' in title or 'inlinks' in fields:
        ids = ('TECH-04', 'CONTENT-06')
    elif 'title' in fields or 'h1' in fields or 'heading' in title:
        ids = ('TECH-03', 'TECH-02', 'BOFU-03')
    elif 'intent' in kind or 'overlap' in title:
        ids = ('TECH-06', 'CONTENT-01', 'TECH-07', 'BOFU-01')
    elif 'raw' in title or 'render' in title or action.get('observation_status') in {'rendered_unknown', 'unknown_content_scope'}:
        ids = ('TECH-02', 'AEO-02')
    elif 'placeholder_text_matches' in fields or 'meta_robots' in fields or 'placeholder' in title or 'lorem' in title or 'noindex' in title:
        ids = ('TECH-02', 'BOFU-05')
    elif kind in {'publication_momentum', 'content_refresh', 'crawl_budget'} or re.search(r'\b(momentum|refresh(?:ment)?\s+frequency|publication\s+frequency|cadence|cost\s+of\s+retrieval)\b', title):
        ids = ('CONTENT-02', 'SEM-01', 'SEM-02')
    elif kind in {'launch_timing', 'core_update_review'} or re.search(r'\b(core\s+update|flat\s+algorithmic\s+season|rankability)\b', title):
        ids = ('SEM-03', 'SEM-01')
    elif kind in {'topical_map', 'source_context', 'topical_border'} or re.search(r'\b(topical\s+map|source\s+context|topical\s+border|central\s+entity)\b', title):
        ids = ('SEM-04', 'SEM-05', 'SEM-12')
    elif kind in {'contextual_border', 'macro_micro'} or re.search(r'\b(contextual\s+border|macro\s+context|supplementary\s+content)\b', title):
        ids = ('SEM-07', 'CONTENT-02')
    elif kind in {'algorithmic_authorship', 'subordinate_text', 'first_word_sequence'} or re.search(r'\b(algorithmic\s+authorship|subordinate\s+text|first\s+word\s+sequence)\b', title):
        ids = ('SEM-08', 'SEM-09', 'AEO-02')
    elif kind in {'quality_node', 'content_brief'} or re.search(r'\b(quality\s+node|semantic\s+content\s+item\s+brief)\b', title):
        ids = ('SEM-12', 'SEM-05', 'SEM-08')
    elif 'images_missing_alt_count' in fields or 'first_image_missing_alt' in fields or re.search(r'\balt\s+(?:text|attribute)\b', title):
        ids = ('TECH-03', 'BOFU-06')
    else:
        ids = ('AEO-02', 'CONTENT-02', 'CONTENT-03', 'AEO-07')
    return principles_for(*ids)


def page_review(page: dict[str, Any], action: dict[str, Any] | None = None) -> dict[str, Any]:
    from recommendations import body_evidence, clean_text, path_tokens

    body = body_evidence(page)
    raw = page.get('content_evidence') if isinstance(page.get('content_evidence'), dict) else {}
    paragraphs = [x for x in raw.get('paragraphs', []) if isinstance(x, dict)]
    headings = [clean_text(x.get('heading'), 160) for x in raw.get('sections', []) if isinstance(x, dict)]
    headings = list(dict.fromkeys([*headings, *[clean_text(x, 160) for x in page.get('h2', [])]]))[:12]
    sampled = [key for key in ('paragraphs', 'sections', 'tables', 'external_sources') if raw.get(key + '_truncated')]
    capture = str(raw.get('coverage') or 'unknown')
    complete = capture == 'full' and not sampled
    text = ' '.join([str(page.get('title') or ''), *path_tokens(str(page.get('url') or '')), *headings]).lower()
    if re.search(r'\b(compare|comparison|versus|quotes|pricing|cost|costs)\b', text):
        intent = 'comparison'
    elif re.search(r'\b(how|guide|learn|tutorial)\b', text):
        intent = 'instructional'
    elif re.search(r'\b(service|services|product|products|software)\b', text):
        intent = 'product_or_service'
    else:
        intent = 'unknown'
    questions = []
    for heading in headings:
        if not (heading.endswith('?') or re.match(r'^(what|which|how|why|when|where|can|does|is|are)\b', heading, re.I)):
            continue
        answers = [x for x in paragraphs if clean_text(x.get('section'), 160).lower() == heading.lower() and clean_text(x.get('excerpt'), 400)]
        status = 'observed' if answers else 'not_observed' if complete else 'unknown'
        questions.append({'question': heading, 'answer_status': status,
                          'evidence': [{'url': page.get('url', ''), 'field': 'paragraph_excerpt', 'observed': clean_text(x.get('excerpt'), 400)} for x in answers[:2]],
                          'scope': 'captured raw passage; correctness, usefulness and rendered content require review'})
    criteria = body.get('criteria_terms') or []
    structured = bool(body.get('table_count') or body.get('list_item_count', 0) >= 2 or len(criteria) >= 3)
    if not body['available'] or body.get('word_count', 0) < 25:
        adequate = 'limited'
        reason = 'Raw evidence is missing or sparse; rendered content and the buyer answer cannot be established from it.'
        recommended = 'inspect_delivery'
    elif sampled:
        adequate = 'limited'
        reason = 'Captured excerpts are sampled. They support specific observations but cannot prove that an answer or fact is absent elsewhere.'
        recommended = 'review_existing_page'
    else:
        adequate = 'sufficient_for_structural_review'
        reason = 'Captured raw passages support structural review. Customer demand, claim truth, originality, rendered delivery and search outcomes remain separate checks.'
        recommended = 'preserve_existing_answers' if structured or any(x['answer_status'] == 'observed' for x in questions) else 'review_existing_page'
    checks = [
        {'id': 'intent_basis', 'status': 'inferred' if intent != 'unknown' else 'unknown', 'summary': 'Intent is inferred from captured path and headings, not verified against current queries or search results.'},
        {'id': 'buyer_criteria', 'status': 'observed' if structured else 'unknown', 'summary': 'Captured decision criteria or comparison structure is present.' if structured else 'Confirm the buyer decision and relevant criteria before adding content.'},
        {'id': 'source_support', 'status': 'observed_links_unverified' if body.get('external_source_count') else 'unknown', 'summary': 'Source links are observations; availability, freshness and claim support need checking.'},
        {'id': 'reader_value', 'status': 'requires_human_review', 'summary': 'Name the useful new decision, evidence or correction. Rephrasing existing copy alone does not establish information gain.'},
    ]
    return {'url': str(page.get('url') or ''), 'intent': {'label': intent, 'status': 'inferred' if intent != 'unknown' else 'unknown', 'basis': 'captured_path_and_headings'},
            'questions': questions[:6], 'evidence_completeness': {'status': 'complete_raw_samples' if complete else 'sampled' if capture == 'full' else 'unknown', 'raw_html': capture, 'sampled_fields': sampled, 'rendered': 'not_measured'},
            'evidence_adequacy': {'status': adequate, 'reason': reason}, 'recommended_action': recommended,
            'checks': checks, 'principles': guidance_for_action(action or {'title': 'Review buyer answer passages'})}
