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


if __name__ == '__main__':
    unittest.main()
