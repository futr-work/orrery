import unittest
from unittest import mock

import knowledge
import recommendations
import sitescan


def captured(raw, url='https://example.com/compare-software/'):
    page = sitescan.page_from_document({'html': raw, 'status_code': 200}, url, 0, {'example.com'}, {443})
    page['id'] = 'page_knowledge'
    return page


class ReviewedKnowledgeTests(unittest.TestCase):
    def test_runtime_loads_reviewed_principles_with_source_attribution(self):
        summary = knowledge.knowledge_summary()
        self.assertEqual(summary['status'], 'active')
        self.assertEqual(summary['reviewed_sources'], 21)
        self.assertTrue(summary['version'])
        cards = knowledge.principles_for('TECH-02', 'AEO-02')
        self.assertEqual([x['id'] for x in cards], ['TECH-02', 'AEO-02'])
        self.assertTrue(all(x['source_url'].startswith('https://backlinko.com/') for x in cards))
        self.assertTrue(all(x['acceptance_criteria'] for x in cards))

    def test_technical_action_receives_relevant_principles_not_all_articles(self):
        cards = knowledge.guidance_for_action({'title': 'Review homepage canonical', 'evidence': [{'field': 'canonical'}]})
        ids = {x['id'] for x in cards}
        self.assertIn('TECH-02', ids)
        self.assertNotIn('CONTENT-04', ids)
        self.assertLessEqual(len(cards), 6)

    def test_guidance_cannot_be_mutated_by_a_previous_request(self):
        cards = knowledge.principles_for('TECH-02')
        cards[0]['acceptance_criteria'].clear()
        self.assertTrue(knowledge.principles_for('TECH-02')[0]['acceptance_criteria'])

    def test_metadata_only_revision_uses_technical_guidance_instead_of_blog_creation(self):
        cards = knowledge.guidance_for_action({'kind': 'metadata_review', 'suggested_guidance_ids': ['CONTENT-03', 'AEO-07']})
        self.assertEqual([x['id'] for x in cards], ['TECH-02', 'TECH-03'])

    def test_missing_catalog_is_unknown_and_does_not_invent_guidance(self):
        knowledge._load_catalog.cache_clear()
        try:
            with mock.patch.object(knowledge, 'CATALOG_PATH', knowledge.CATALOG_PATH.with_name('absent.jsonl')):
                self.assertEqual(knowledge.knowledge_summary()['status'], 'unavailable')
                self.assertEqual(knowledge.principles_for('TECH-02'), [])
        finally:
            knowledge._load_catalog.cache_clear()

    def test_observed_answer_passage_is_preserved_and_not_called_a_gap(self):
        page = captured('<main><h1>Compare software</h1><h2>What does installation cost?</h2><p>Installation costs depend on the verified package and service scope.</p></main>')
        review = knowledge.page_review(page)
        question = next(x for x in review['questions'] if 'installation' in x['question'])
        self.assertEqual(question['answer_status'], 'observed')
        self.assertIn('verified package', question['evidence'][0]['observed'])
        self.assertNotEqual(review['recommended_action'], 'add_answer')

    def test_complete_raw_capture_does_not_mean_sufficient_customer_evidence(self):
        page = captured('<main><h1>Our product</h1><p>Welcome to our product.</p></main>')
        review = knowledge.page_review(page)
        self.assertEqual(review['evidence_completeness']['raw_html'], 'full')
        self.assertEqual(review['evidence_adequacy']['status'], 'limited')
        self.assertIn('render', review['evidence_adequacy']['reason'].lower())

    def test_unsampled_answer_is_unknown_not_missing(self):
        page = captured('<main><h1>Guide</h1>' + ''.join('<p>Existing evidence paragraph.</p>' for _ in range(10)) + '<h2>What happens next?</h2><p>Contact the team.</p></main>')
        review = knowledge.page_review(page)
        question = next(x for x in review['questions'] if 'next' in x['question'])
        self.assertEqual(question['answer_status'], 'unknown')

    def test_recommendation_pipeline_uses_knowledge_without_fabricating_findings(self):
        empty = recommendations.build_scan_recommendations(None, {'domain': 'example.com'})
        self.assertEqual(empty['actions'], [])
        self.assertEqual(empty['page_reviews'], [])
        page = captured('<main><h1>Compare software</h1><p>Compare the options.</p></main>')
        page['canonical'] = 'https://example.com/'
        report = recommendations.build_scan_recommendations({'id': 'scan_knowledge', 'url': 'https://example.com/', 'pages': [page]}, {'domain': 'example.com'})
        action = next(x for x in report['actions'] if 'canonical' in x['title'])
        self.assertTrue(action['principles'])
        self.assertTrue(report['page_reviews'])
        self.assertEqual(report['knowledge']['status'], 'active')

    def test_known_isolated_page_gets_a_relevant_source_and_link_placement(self):
        root = captured('<main><h1>Example</h1><a href="/home-insurance-guide/">Home insurance guide</a></main>', 'https://example.com/')
        guide = captured('<main><h1>Home insurance guide</h1><p>Compare coverage limits and deductibles using each policy document. Consider the terms and exclusions before making a decision. Keep the documents available so the comparison can be checked.</p></main>', 'https://example.com/home-insurance-guide/')
        target = captured('<main><h1>Home insurance deductibles</h1><p>Compare deductibles and coverage using verified policy information. The information for each policy needs to be checked independently. Use the documentation to review the terms with an appropriate professional.</p></main>', 'https://example.com/home-insurance-deductibles/')
        pages = [root, guide, target]
        graph = sitescan.build_link_graph(pages, root['url'], {'complete': True}, {sitescan.url_key(target['url'])})
        report = recommendations.build_scan_recommendations({'id': 'graph_scan', 'url': root['url'], 'pages': pages, 'link_graph': graph}, {'domain': 'example.com'})
        action = next(x for x in report['actions'] if x.get('kind') == 'internal_link')
        self.assertEqual(action['placements'][0]['source_url'], guide['url'])
        self.assertEqual(action['placements'][0]['destination_url'], target['url'])
        self.assertIn('TECH-04', [x['id'] for x in action['principles']])

    def test_incomplete_link_graph_does_not_claim_a_page_is_an_orphan(self):
        page = captured('<main><h1>Home insurance guide</h1><p>Compare coverage and deductibles.</p></main>')
        report = recommendations.build_scan_recommendations({'id': 'incomplete', 'url': 'https://example.com/', 'pages': [page], 'link_graph': {'complete': False, 'orphan_candidates': {'status': 'unknown_due_to_incomplete_graph', 'urls': [page['url']]}}}, {'domain': 'example.com'})
        self.assertFalse(any(x.get('kind') == 'internal_link' for x in report['actions']))

    def test_compact_keywords_bofu_playbook_loads_alongside_backlinko(self):
        summary = knowledge.knowledge_summary()
        self.assertEqual(summary['status'], 'active')
        self.assertEqual(summary['reviewed_sources'], 21)
        self.assertEqual(summary['playbook_principles'], 20)
        bofu_cards = knowledge.principles_for('BOFU-01', 'BOFU-04', 'BOFU-05')
        self.assertEqual([c['id'] for c in bofu_cards], ['BOFU-01', 'BOFU-04', 'BOFU-05'])
        self.assertTrue(all(c['source_type'] == 'internal_playbook' for c in bofu_cards))
        self.assertTrue(all(c['source_url'].startswith('internal://compact-keywords/') for c in bofu_cards))
        sem_ids = [f'SEM-{i:02d}' for i in range(1, 13)]
        sem_cards = knowledge.principles_for(*sem_ids)
        self.assertEqual([c['id'] for c in sem_cards], sem_ids)
        self.assertTrue(all(c['source_type'] == 'internal_playbook' for c in sem_cards))
        self.assertTrue(all(c['source_url'].startswith('internal://semantic-seo/') for c in sem_cards))

    def test_semantic_seo_guidance_routes_and_sitescan_detectors(self):
        momentum_cards = knowledge.guidance_for_action({'kind': 'publication_momentum', 'title': 'Plan patternless hub refresh sprint'})
        self.assertEqual([c['id'] for c in momentum_cards], ['CONTENT-02', 'SEM-01', 'SEM-02'])
        launch_cards = knowledge.guidance_for_action({'kind': 'launch_timing', 'title': 'Schedule launch in flat algorithmic season'})
        self.assertEqual([c['id'] for c in launch_cards], ['SEM-03', 'SEM-01'])
        map_cards = knowledge.guidance_for_action({'kind': 'topical_map', 'title': 'Define Core vs Outer topical borders'})
        self.assertEqual([c['id'] for c in map_cards], ['SEM-04', 'SEM-05', 'SEM-12'])
        slug_cards = knowledge.guidance_for_action({'title': 'Redundant words repeated across URL path segments', 'evidence': [{'field': 'redundant_url_segments'}]})
        self.assertEqual([c['id'] for c in slug_cards], ['TECH-03', 'SEM-06'])
        cite_cards = knowledge.guidance_for_action({'title': 'Numbered footnote citation jump-links observed', 'evidence': [{'field': 'numbered_citation_links'}]})
        self.assertEqual([c['id'] for c in cite_cards], ['SEM-11', 'CONTENT-03'])
        link_cards = knowledge.guidance_for_action({'title': 'Opening paragraph after heading begins with a link', 'evidence': [{'field': 'first_word_heading_link_count'}]})
        self.assertEqual([c['id'] for c in link_cards], ['TECH-04', 'SEM-10'])

        # Sitescan positive checks for redundant URL segments, footnote jump dumps, and first-word heading links
        noisy = captured(
            '<main><h1>Germany Life</h1><p><a href="/visa/">Visa rules</a> apply to residents. '
            'Claims cite studies <a href="#ref-1">[1]</a> <a href="#ref-2">[2]</a> <a href="#ref-3">[3]</a>.</p></main>',
            'https://example.com/germany/germany-life/',
        )
        self.assertTrue(noisy['redundant_url_segments'])
        self.assertEqual(noisy['numbered_citation_links'], 3)
        self.assertEqual(noisy['first_word_heading_link_count'], 1)
        noisy_titles = {f['title'] for f in sitescan.build_findings([noisy], [])}
        self.assertIn('Redundant words repeated across URL path segments', noisy_titles)
        self.assertIn('Numbered footnote citation jump-links observed', noisy_titles)
        self.assertIn('Opening paragraph after heading begins with a link', noisy_titles)

        # Negative: clean URL, inline named citation, and entity-first opening paragraph must NOT trigger
        clean = captured(
            '<main><h1>Living in Germany</h1><p>Living in Germany requires registration within 14 days '
            'according to the Federal Foreign Office; see our <a href="/visa/">visa guide</a>.</p></main>',
            'https://example.com/germany/living-costs/',
        )
        self.assertEqual(clean['redundant_url_segments'], [])
        self.assertEqual(clean['numbered_citation_links'], 0)
        self.assertEqual(clean['first_word_heading_link_count'], 0)
        clean_titles = {f['title'] for f in sitescan.build_findings([clean], [])}
        self.assertNotIn('Redundant words repeated across URL path segments', clean_titles)
        self.assertNotIn('Numbered footnote citation jump-links observed', clean_titles)
        self.assertNotIn('Opening paragraph after heading begins with a link', clean_titles)

    def test_bofu_guidance_routes_for_hygiene_and_hub_actions(self):
        hub_cards = knowledge.guidance_for_action({'kind': 'hub_architecture', 'title': 'Create /uses/ hub'})
        self.assertIn('BOFU-04', [c['id'] for c in hub_cards])
        noindex_cards = knowledge.guidance_for_action({'title': 'Utility or staging pages lack meta noindex', 'evidence': [{'field': 'meta_robots'}]})
        self.assertIn('BOFU-05', [c['id'] for c in noindex_cards])
        img_cards = knowledge.guidance_for_action({'title': 'First image in document missing alt attribute', 'evidence': [{'field': 'first_image_missing_alt'}]})
        self.assertIn('BOFU-06', [c['id'] for c in img_cards])
        # Negative: 'alt' in 'telehealth' or 'hub' in 'GitHub' must NOT misroute internal-link actions
        telehealth_link = knowledge.guidance_for_action({'kind': 'internal_link', 'title': 'Add internal link to Telehealth GitHub Guide'})
        self.assertEqual([c['id'] for c in telehealth_link], ['TECH-04', 'CONTENT-06'])

    def test_malformed_playbook_does_not_disable_primary_backlinko_catalog(self):
        knowledge._load_catalog.cache_clear()
        try:
            with mock.patch.object(knowledge, 'PLAYBOOK_PATHS', (knowledge.CATALOG_PATH.with_name('principles.jsonl'),)):
                summary = knowledge.knowledge_summary()
                self.assertEqual(summary['status'], 'active')
                self.assertEqual(summary['reviewed_sources'], 21)
                self.assertEqual(summary['playbook_status'], 'unavailable')
                self.assertEqual(summary['playbook_principles'], 0)
                self.assertEqual(summary['publisher'], 'Backlinko')
        finally:
            knowledge._load_catalog.cache_clear()

    def test_sitescan_detects_placeholder_utility_noindex_and_first_image_alt(self):
        page = captured(
            '<main><h1>Sign In</h1><img src="/uploads/hero.png"><p>Lorem ipsum dolor sit amet.</p></main>',
            'https://example.com/login/',
        )
        self.assertTrue(page['first_image_missing_alt'])
        self.assertIn('lorem ipsum', page['placeholder_text_matches'])
        findings = sitescan.build_findings([page], [])
        titles = {f['title'] for f in findings}
        self.assertIn('First image in document missing alt attribute', titles)
        self.assertIn('Placeholder text observed', titles)
        self.assertIn('Utility or staging pages lack meta noindex', titles)

        # Negative: meta robots="none" clears utility noindex; decorative alt="" clears first-image missing alt;
        # legitimate "coming soon" copy and commercial /features/dashboard/ route are NOT flagged.
        page_clean = captured(
            '<html><head><meta name="robots" content="none"></head><body><main><h1>Login</h1><img src="/logo.png" alt=""><p>New locations coming soon.</p></main></body></html>',
            'https://example.com/login/',
        )
        clean_titles = {f['title'] for f in sitescan.build_findings([page_clean], [])}
        self.assertNotIn('Utility or staging pages lack meta noindex', clean_titles)
        self.assertNotIn('First image in document missing alt attribute', clean_titles)
        self.assertNotIn('Placeholder text observed', clean_titles)

        commercial_dashboard = captured(
            '<main><h1>Analytics Dashboard Feature</h1><p>Explore our dashboard for teams.</p></main>',
            'https://example.com/features/dashboard/',
        )
        self.assertNotIn(
            'Utility or staging pages lack meta noindex',
            {f['title'] for f in sitescan.build_findings([commercial_dashboard], [])},
        )

    def test_deep_click_depth_and_missing_hub_actions(self):
        p0 = captured('<main><h1>Home</h1><a href="/a/">A</a></main>', 'https://example.com/')
        p1 = captured('<main><h1>A</h1><a href="/b/">B</a></main>', 'https://example.com/a/')
        p2 = captured('<main><h1>B</h1><a href="/c/">C</a></main>', 'https://example.com/b/')
        p3 = captured('<main><h1>C</h1><a href="/uses/med-spas/">Med spas</a><a href="/uses/clinics/">Clinics</a></main>', 'https://example.com/c/')
        p4 = captured('<main><h1>Telehealth for Med Spas</h1><p>Purpose-built storefront and intake for med spas with clear workflows.</p></main>', 'https://example.com/uses/med-spas/')
        p5 = captured('<main><h1>Telehealth for Clinics</h1><p>Purpose-built storefront and intake for clinics with clear workflows.</p></main>', 'https://example.com/uses/clinics/')
        pages = [p0, p1, p2, p3, p4, p5]
        graph = sitescan.build_link_graph(pages, p0['url'], {'complete': True}, set())
        self.assertEqual(graph['stats']['deep_pages_gt3'], 2)
        report = recommendations.build_scan_recommendations(
            {'id': 'depth_hub_scan', 'url': p0['url'], 'pages': pages, 'link_graph': graph},
            {'domain': 'example.com'},
        )
        kinds = {a.get('kind') for a in report['actions']}
        self.assertIn('click_depth', kinds)
        self.assertIn('hub_architecture', kinds)
        hub_action = next(a for a in report['actions'] if a.get('kind') == 'hub_architecture')
        self.assertIn('/uses/', hub_action['title'])
        self.assertIn('BOFU-04', [c['id'] for c in hub_action['principles']])

        # Negative: incomplete crawl must NOT emit click_depth or hub_architecture actions
        incomplete_graph = sitescan.build_link_graph(pages, p0['url'], {'complete': False}, set())
        self.assertIsNone(incomplete_graph['stats']['deep_pages_gt3'])
        incomplete_report = recommendations.build_scan_recommendations(
            {'id': 'incomplete_hub_scan', 'url': p0['url'], 'pages': pages, 'link_graph': incomplete_graph},
            {'domain': 'example.com'},
        )
        incomplete_kinds = {a.get('kind') for a in incomplete_report['actions']}
        self.assertNotIn('click_depth', incomplete_kinds)
        self.assertNotIn('hub_architecture', incomplete_kinds)


if __name__ == '__main__':
    unittest.main()
