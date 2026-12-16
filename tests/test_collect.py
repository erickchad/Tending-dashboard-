"""Offline tests. All numbers here are made up for testing and never reach the site."""
import datetime as dt, json, os, sys, unittest, urllib.parse
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import collect as c

END = dt.date(2026, 1, 9)
def series(*last): return {END - dt.timedelta(days=i): v for i, v in enumerate(reversed(last))}
def rank(*v, traffic=0): return c.score(c.metrics(series(*v), END), traffic)

class T(unittest.TestCase):
    def test_tiny_topic_cannot_rank(self): self.assertIsNone(rank(10, 10, 900))
    def test_viral_overtakes_flat_giant(self): self.assertGreater(rank(6000, 8000, 90000), rank(200000, 200000, 200000))
    def test_decline_ranks_lower(self): self.assertLess(rank(50000, 50000, 30000), rank(30000, 30000, 30000))
    def test_missing_day_is_not_invented(self):
        m = c.metrics({END: 9000}, END)
        self.assertIsNone(m["change"]); self.assertIsNone(m["history"][0]["views"])
    def test_matching(self):
        self.assertTrue(c.matches("taylor swift", "Taylor Swift"))
        self.assertFalse(c.matches("apple stock", "Apple"  " Records"))
    def test_heavy_news_filtered(self):
        self.assertTrue(c.heavy("Killing of Someone"))
        self.assertTrue(c.heavy("Some Person", "American nurse", ["Some Person dies at 40"]))
        self.assertFalse(c.heavy("Killing Eve", "British television series"))
        self.assertFalse(c.heavy("Star Wars", "American franchise"))
    def test_traffic(self): self.assertEqual(c.parse_traffic("200K+"), 200000)
    def test_full_run(self):
        rss = b'<rss xmlns:ht="x"><channel><item><title>test person</title><ht:approx_traffic>5000+</ht:approx_traffic></item><item><title>test person news</title></item></channel></rss>'
        def fake(url, tries=3):
            if "rss" in url: return rss
            if "prop=description" in url: return json.dumps({"query": {"pages": [{}]}}).encode()
            if "w/api.php" in url: return json.dumps({"query": {"search": [{"title": "Test Person"}]}}).encode()
            if "/top/" in url: return json.dumps({"items": [{"articles": [{"article": "Main_Page"}, {"article": "Other_Thing"}]}]}).encode()
            days = [(END - dt.timedelta(days=i), 9000 - i * 100) for i in range(9)]
            return json.dumps({"items": [{"timestamp": d.strftime("%Y%m%d00"), "views": v} for d, v in days]}).encode()
        real, c.get = c.get, fake
        try: out = c.build(END + dt.timedelta(days=1))
        finally: c.get = real
        names = [t["name"] for t in out["topics"]]
        self.assertEqual(names, ["Other Thing", "Test Person"])
        self.assertEqual(out["topics"][1]["queries"], ["test person", "test person news"])

if __name__ == "__main__": unittest.main()
