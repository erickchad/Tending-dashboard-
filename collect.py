#!/usr/bin/env python3
"""Daily collector: Google trending searches (US) confirmed by Wikipedia page views."""
import datetime as dt, json, math, os, re, sys, time, urllib.parse, urllib.request
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.abspath(__file__))
FLOOR = 5000          # minimum daily views before growth can count
UA = "trend-dashboard/1.0 (https://github.com/%s)" % os.environ.get("GITHUB_REPOSITORY", "local/dev")
TRENDS = "https://trends.google.com/trending/rss?geo=US"
WM = "https://wikimedia.org/api/rest_v1/metrics/pageviews"
SKIP = re.compile(r"^(Main Page$|Special:|Wikipedia:|Portal:|File:|Help:|Deaths in |List of |\.xxx$|XXX|Pornhub|XNXX|XVideos)", re.I)

# Heavy news that does not make a trivia category. A judgment call: edit freely.
HEAVY = re.compile(r"\b(kill(ed|ing|ings|s)?|murder(ed|er)?|shoot(ing|ings)|shot dead|massacre|bombing|terror(ist|ism)?|war|attack(s|ed)?|crash|disaster|genocide|suicide|assault|abuse|rape|hostage|execution|dies|died|dead|death|obituary|stabb(ed|ing)|arrest(ed)?|charged)\b", re.I)
ENTERTAINMENT = re.compile(r"\b(film|movie|series|sitcom|show|song|album|video game|novel|franchise)\b", re.I)
FUN = re.compile(r"\b(film|movie|series|show|song|album|singer|rapper|band|actor|actress|comedian|athlete|player|footballer|quarterback|team|league|season|game|novel|author)\b", re.I)
GOOGLE_SPOTS = 5

def heavy(title, description="", headlines=()):
    if ENTERTAINMENT.search(description) or ENTERTAINMENT.search(title):
        return False
    if HEAVY.search(title) or HEAVY.search(description):
        return True
    hits = sum(bool(HEAVY.search(h)) for h in headlines)
    return bool(headlines) and hits * 2 >= len(headlines)

def describe(title):
    """Wikipedia's one-line description, or "" if it cannot be fetched."""
    url = "https://en.wikipedia.org/w/api.php?" + urllib.parse.urlencode(
        {"action": "query", "prop": "description", "titles": title, "format": "json", "formatversion": 2})
    try:
        return json.loads(get(url))["query"]["pages"][0].get("description", "")
    except Exception:
        return ""

def get(url, tries=3):
    for n in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=30) as r:
                body = r.read()
            time.sleep(0.3)
            return body
        except Exception as e:
            if getattr(e, "code", None) == 404 or n == tries - 1:
                raise
            time.sleep(5 * (n + 1))

def parse_traffic(s):
    m = re.match(r"([\d.,]+)\s*([KM]?)", (s or "").strip(), re.I)
    if not m: return 0
    return int(float(m[1].replace(",", "")) * {"": 1, "K": 1e3, "M": 1e6}[m[2].upper()])

def google_trends():
    local = lambda e: e.tag.split("}")[-1]
    out = []
    for item in ET.fromstring(get(TRENDS)).iter("item"):
        t = {"query": item.findtext("title", "").strip(), "traffic": 0, "links": []}
        for c in item:
            if local(c) == "approx_traffic": t["traffic"] = parse_traffic(c.text)
            if local(c) == "news_item":
                f = {local(x): (x.text or "").strip() for x in c}
                if f.get("news_item_url", "").startswith("http"):
                    t["links"].append({"title": f.get("news_item_title", "News story"), "url": f["news_item_url"]})
        if t["query"]: out.append(t)
    if not out: raise ValueError("Google feed returned no items")
    return out

def words(s): return set(re.findall(r"[a-z0-9]+", s.lower())) - {"the", "a", "of", "vs", "and", "in"}

def matches(query, title):
    """Strict on purpose: a wrong article would give a wrong percentage."""
    q, t = words(query), words(re.sub(r"\(.*?\)", "", title))
    return bool(q and t) and (q <= t or t <= q) and len(q & t) / max(len(q), len(t)) >= 0.5

def wiki_match(query):
    url = "https://en.wikipedia.org/w/api.php?" + urllib.parse.urlencode(
        {"action": "query", "list": "search", "srsearch": query, "srlimit": 3, "format": "json"})
    for hit in json.loads(get(url))["query"]["search"]:
        if matches(query, hit["title"]) and not SKIP.search(hit["title"]):
            return hit["title"]
    return None

def wiki_top(today):
    for back in (1, 2, 3):
        d = today - dt.timedelta(days=back)
        try:
            items = json.loads(get(f"{WM}/top/en.wikipedia/all-access/{d:%Y/%m/%d}"))["items"][0]["articles"]
        except Exception:
            continue
        titles = [a["article"].replace("_", " ") for a in items]
        return d, [t for t in titles if not SKIP.search(t)][:60]
    raise ValueError("no Wikipedia top list for the last 3 days")

def views(title, end):
    """{date: views} for the 9 days ending at `end`."""
    start = end - dt.timedelta(days=8)
    name = urllib.parse.quote(title.replace(" ", "_"), safe="")
    j = json.loads(get(f"{WM}/per-article/en.wikipedia/all-access/user/{name}/daily/{start:%Y%m%d}00/{end:%Y%m%d}00"))
    return {dt.datetime.strptime(i["timestamp"][:8], "%Y%m%d").date(): i["views"] for i in j["items"]}

def metrics(series, end):
    """series: {date: views}. Missing days stay None, never filled in."""
    days = [end - dt.timedelta(days=i) for i in range(6, -1, -1)]
    history = [{"date": d.isoformat(), "views": series.get(d)} for d in days]
    v1, v2, v3 = (series.get(end - dt.timedelta(days=i)) for i in (0, 1, 2))
    change = None if v1 is None or not v2 else (v1 - v2) / v2 * 100
    week = None if v1 is None or not history[0]["views"] else (v1 - history[0]["views"]) / history[0]["views"] * 100
    return {"history": history, "latest": v1, "change": change, "week": week, "v": (v1, v2, v3)}

def clip(x): return max(-3.0, min(3.0, x))

def score(m, traffic):
    """Score, or None if the topic is too small or has no comparable data."""
    v1, v2, v3 = m["v"]
    if m["change"] is None or v1 < FLOOR: return None
    peak = max(h["views"] or 0 for h in m["history"])
    if not traffic and v1 < peak * 0.35 and v1 < v2: return None   # faded
    g = clip(math.log2(max(v1, 1) / v2))
    accel = clip(g - math.log2(v2 / v3)) if v3 else 0.0
    size = math.log10(v1 / FLOOR) + 1
    google = math.log10(traffic) / 2 if traffic >= 100 else 0.0
    return 2 * size + 1.5 * g + 0.5 * accel + google

def build(today):
    status, trends = {}, []
    try:
        trends = google_trends(); status["Google Trends"] = "ok"
    except Exception as e:
        status["Google Trends"] = f"unavailable ({type(e).__name__})"
    end, top = wiki_top(today)     # fatal if Wikipedia is down: keep yesterday's page
    status["Wikipedia page views"] = "ok"

    topics, unmatched = {}, []
    for t in trends:
        try: title = wiki_match(t["query"])
        except Exception: title = None
        if not title:
            unmatched.append(t); continue
        x = topics.setdefault(title, {"traffic": 0, "queries": [], "links": []})   # merges duplicates
        x["traffic"] += t["traffic"]; x["queries"].append(t["query"]); x["links"] += t["links"]
    for title in top:
        topics.setdefault(title, {"traffic": 0, "queries": [], "links": []})

    wiki, google, failed = [], [], 0
    for title, x in topics.items():
        try: m = metrics(views(title, end), end)
        except Exception:
            failed += 1
            if not x["queries"]: continue
            m = metrics({}, end)
        s = score(m, x["traffic"])
        if x["queries"]:
            google.append((x["traffic"], title, x, m, s))
        elif s is not None:
            wiki.append((s, title, x, m, s))
    if failed:
        status["Wikipedia page views"] = f"partial ({failed} articles failed)"
    for t in unmatched:
        google.append((t["traffic"], t["query"], {"traffic": t["traffic"], "queries": [t["query"]], "links": t["links"], "no_article": True}, metrics({}, end), None))

    def usable(title, x):
        d = "" if x.get("no_article") else describe(title)
        x["fun"] = bool(FUN.search(d))
        return not heavy(title, d, [l["title"] for l in x["links"]])

    google.sort(key=lambda r: (-r[0], r[1]))
    wiki.sort(key=lambda r: (-r[0], r[1]))
    google = [r for r in google if usable(r[1], r[2])]
    shortlist = [r for r in wiki[:40] if usable(r[1], r[2])]
    shortlist.sort(key=lambda r: (-(r[0] + (1.5 if r[2]["fun"] else 0)), r[1]))

    g = google[:max(GOOGLE_SPOTS, 10 - len(shortlist))]
    w = shortlist[:10 - len(g)]
    picked = []
    for i in range(10):   # alternate: Wikipedia, Google, Wikipedia, ...
        picked += w[i:i+1] + g[i:i+1]

    out = []
    for _, title, x, m, s in picked[:10]:
        solid = s is not None   # no percentage for tiny or missing view counts
        has_views = any(h["views"] is not None for h in m["history"])
        sources = (["Wikipedia page views"] if has_views else []) + (["Google Trends"] if x["queries"] else [])
        links = x["links"][:4]
        if not x.get("no_article"):
            page = "https://en.wikipedia.org/wiki/" + urllib.parse.quote(title.replace(" ", "_"))
            links = [{"title": "Wikipedia article", "url": page}] + links
        out.append({"name": title, "change": round(m["change"], 1) if solid else None,
                    "week": round(m["week"], 1) if solid and m["week"] is not None else None,
                    "history": m["history"] if has_views else [], "traffic": x["traffic"] or None,
                    "queries": x["queries"], "sources": sources, "links": links})
    if not out: raise ValueError("Google feed returned no items")
    return out

def words(s): return set(re.findall(r"[a-z0-9]+", s.lower())) - {"the", "a", "of", "vs", "and", "in"}

def matches(query, title):
    """Strict on purpose: a wrong article would give a wrong percentage."""
    q, t = words(query), words(re.sub(r"\(.*?\)", "", title))
    return bool(q and t) and (q <= t or t <= q) and len(q & t) / max(len(q), len(t)) >= 0.5

def wiki_match(query):
    url = "https://en.wikipedia.org/w/api.php?" + urllib.parse.urlencode(
        {"action": "query", "list": "search", "srsearch": query, "srlimit": 3, "format": "json"})
    for hit in json.loads(get(url))["query"]["search"]:
        if matches(query, hit["title"]) and not SKIP.search(hit["title"]):
            return hit["title"]
    return None

def wiki_top(today):
    for back in (1, 2, 3):
        d = today - dt.timedelta(days=back)
        try:
            items = json.loads(get(f"{WM}/top/en.wikipedia/all-access/{d:%Y/%m/%d}"))["items"][0]["articles"]
        except Exception:
            continue
        titles = [a["article"].replace("_", " ") for a in items]
        return d, [t for t in titles if not SKIP.search(t)][:60]
    raise ValueError("no Wikipedia top list for the last 3 days")

def views(title, end):
    """{date: views} for the 9 days ending at `end`."""
    start = end - dt.timedelta(days=8)
    name = urllib.parse.quote(title.replace(" ", "_"), safe="")
    j = json.loads(get(f"{WM}/per-article/en.wikipedia/all-access/user/{name}/daily/{start:%Y%m%d}00/{end:%Y%m%d}00"))
    return {dt.datetime.strptime(i["timestamp"][:8], "%Y%m%d").date(): i["views"] for i in j["items"]}

def metrics(series, end):
    """series: {date: views}. Missing days stay None, never filled in."""
    days = [end - dt.timedelta(days=i) for i in range(6, -1, -1)]
    history = [{"date": d.isoformat(), "views": series.get(d)} for d in days]
    v1, v2, v3 = (series.get(end - dt.timedelta(days=i)) for i in (0, 1, 2))
    change = None if v1 is None or not v2 else (v1 - v2) / v2 * 100
    week = None if v1 is None or not history[0]["views"] else (v1 - history[0]["views"]) / history[0]["views"] * 100
    return {"history": history, "latest": v1, "change": change, "week": week, "v": (v1, v2, v3)}

def clip(x): return max(-3.0, min(3.0, x))

def score(m, traffic):
    """Score, or None if the topic is too small or has no comparable data."""
    v1, v2, v3 = m["v"]
    if m["change"] is None or v1 < FLOOR: return None
    peak = max(h["views"] or 0 for h in m["history"])
    if not traffic and v1 < peak * 0.35 and v1 < v2: return None   # faded
    g = clip(math.log2(max(v1, 1) / v2))
    accel = clip(g - math.log2(v2 / v3)) if v3 else 0.0
    size = math.log10(v1 / FLOOR) + 1
    google = math.log10(traffic) / 2 if traffic >= 100 else 0.0
    return 2 * size + 1.5 * g + 0.5 * accel + google

def build(today):
    status, trends = {}, []
    try:
        trends = google_trends(); status["Google Trends"] = "ok"
    except Exception as e:
        status["Google Trends"] = f"unavailable ({type(e).__name__})"
    end, top = wiki_top(today)     # fatal if Wikipedia is down: keep yesterday's page
    status["Wikipedia page views"] = "ok"

    topics, unmatched = {}, []
    for t in trends:
        try: title = wiki_match(t["query"])
        except Exception: title = None
        if not title:
            unmatched.append(t); continue
        x = topics.setdefault(title, {"traffic": 0, "queries": [], "links": []})   # merges duplicates
        x["traffic"] += t["traffic"]; x["queries"].append(t["query"]); x["links"] += t["links"]
    for title in top:
        topics.setdefault(title, {"traffic": 0, "queries": [], "links": []})

    ranked, failed = [], 0
    for title, x in topics.items():
        try: m = metrics(views(title, end), end)
        except Exception:
            failed += 1; continue
        s = score(m, x["traffic"])
        if s is not None: ranked.append((s, title, x, m))
    if failed:
        status["Wikipedia page views"] = f"partial ({failed} articles failed)"
    ranked.sort(key=lambda r: (-r[0], r[1]))

    out = []
    for s, title, x, m in ranked[:10]:
        sources = ["Wikipedia page views"] + (["Google Trends"] if x["queries"] else [])
        page = "https://en.wikipedia.org/wiki/" + urllib.parse.quote(title.replace(" ", "_"))
        out.append({"name": title, "change": round(m["change"], 1),
                    "week": None if m["week"] is None else round(m["week"], 1),
                    "history": m["history"], "traffic": x["traffic"] or None, "queries": x["queries"],
                    "sources": sources, "links": [{"title": "Wikipedia article", "url": page}] + x["links"][:4]})
    # Only if fewer than 10 qualify: show Google-only searches, clearly without a percentage.
    for t in sorted(unmatched, key=lambda t: -t["traffic"])[:10 - len(out)]:
        out.append({"name": t["query"], "change": None, "week": None, "history": [], "traffic": t["traffic"] or None,
                    "queries": [t["query"]], "sources": ["Google Trends"], "links": t["links"][:4]})
    if not out: raise ValueError("nothing to rank; keeping previous data")
    return {"updated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "data_through": end.isoformat(), "status": status, "topics": out,
            "google_raw": [{"query": t["query"], "traffic": t["traffic"]} for t in trends]}

def main():
    today = dt.datetime.now(dt.timezone.utc).date()
    data = build(today)
    os.makedirs(os.path.join(ROOT, "data"), exist_ok=True)
    for path in (f"data/{today}.json", "site/data.json"):
        with open(os.path.join(ROOT, path), "w") as f:
            json.dump(data, f, indent=1)
    print(data["status"], [t["name"] for t in data["topics"]])

if __name__ == "__main__":
    sys.exit(main())
