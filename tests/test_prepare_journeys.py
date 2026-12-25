import json
import unittest

from scripts.prepare_journeys import prepare


START = 1797498000000


def visit(**kwargs):
    return dict({"consent": True, "complete": True, "startedAt": "2026-12-17T09:00:00Z",
                 "market": "DK", "device": "mobile", "id": "private"}, **kwargs)


class JourneyImportTests(unittest.TestCase):
    def test_normalizes_and_sorts_both_streams_without_copying_sensitive_fields(self):
        click = {"timestamp": START + 100, "type": 3, "data": {"source": 2, "type": 2, "id": 89076}}
        row = visit(posthog=[
            {"event": "view_item", "timestamp": START + 50, "properties": {"email": "private"}},
            {"event": "landing", "timestamp": "2026-12-17T10:00:00+01:00"},
        ], rrweb=[
            {"type": 2, "data": {"node": "private"}},
            {"type": 3, "data": {"source": 5, "text": "private"}},
            click, {**click, "timestamp": START + 200},
            {"type": 5, "timestamp": START + 400,
             "data": {"tag": "add_to_cart", "payload": {"page": "private", "element": "buy"}}},
        ])
        out = prepare({"sessions": [row]})
        data = json.dumps(out)
        self.assertNotIn("private", data)
        self.assertNotIn("89076", data)
        session, = out["sessions"]
        events = session["events"]
        self.assertEqual([e["type"] for e in events], ["landing", "product", "click", "click", "add"])
        self.assertEqual([e["t"] for e in events], [0, 50, 100, 200, 400])
        self.assertEqual(events[2]["element"], events[3]["element"])
        self.assertEqual(events[4]["element"], "buy")
        self.assertEqual(events[2]["page"], "product")

    def test_explicit_consent_completion_and_chronology(self):
        event = {"timestamp": START, "event": "$pageview"}
        rows = [visit(events=[event], consent=1), visit(events=[event], complete=False),
                visit(events=[event], startedAt="2026-12-17T09:00:00"),
                visit(events=[event, {**event, "timestamp": START + 1800001}]),
                visit(events=[{**event, "timestamp": START - 1}]),
                visit(events=[event], rrweb=[]), visit(events=[event], device="private")]
        output = prepare({"sessions": rows})
        one, = output["sessions"]
        self.assertEqual(one["id"], "visit-1")
        self.assertEqual(one["device"], "unknown")
        self.assertEqual(one["events"][0]["type"], "page")

    def test_no_cross_visit_node_grouping(self):
        click = {"type": 3, "timestamp": START, "data": {"source": 2, "type": 2, "id": 777}}
        rows = [visit(rrweb=[click]), visit(rrweb=[click])]
        first, second = prepare({"sessions": rows})["sessions"]
        self.assertNotEqual(first["events"][0]["element"], second["events"][0]["element"])

    def test_rejects_bad_envelope_and_urls(self):
        with self.assertRaises(ValueError):
            prepare([])
        with self.assertRaises(ValueError):
            prepare({"sessions": []}, "https://example.org/?token=private")

    def test_custom_funnel_keeps_explicit_stage_keys_and_ignores_unregistered_events(self):
        stages = ["landing", "view_item", "cta", "lead"]
        row = visit(posthog=[
            {"event": "landing", "timestamp": START},
            {"event": "View Item", "timestamp": START + 1},
            {"event": "private", "timestamp": START + 2},
            {"event": "lead", "timestamp": START + 4},
        ], rrweb=[{"type": 5, "timestamp": START + 3, "data": {"tag": "cta", "payload": {"element": "private"}}}])
        output = prepare({"sessions": [row], "stages": stages})
        self.assertEqual(output["stages"], stages)
        self.assertEqual([e["type"] for e in output["sessions"][0]["events"]], stages)
        self.assertNotIn("private", json.dumps(output))

    def test_rejects_unsafe_or_reserved_custom_stages(self):
        for stages in (None, [], "xx", ["one"], ["a", "a"], [f"k{i}" for i in range(13)],
                       *[["landing", key] for key in ("click", "end", "back", "change", "page", "__proto__",
                                                     "prototype", "constructor", "a"*41, "a\n", "a/b", 1, {})]):
            with self.subTest(stages=stages), self.assertRaises(ValueError):
                prepare({"sessions": [], "stages": stages})
