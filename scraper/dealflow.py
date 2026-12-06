"""IGS Partners deal-flow scraper.

Finds companies that look to be for sale, raising capital or in an M&A process,
in the fund's sectors (hospitality & leisure core, F&B minor, infra opportunistic),
in Korea (Naver news API) and APAC (Google News RSS, English).

Rule-based first pass, no paid API: sector match x deal-signal match x stage.
Output: data/dealflow.json (newest first, deduped).

Run:  NAVER_CLIENT_ID=... NAVER_CLIENT_SECRET=... python3 scraper/dealflow.py
"""
import html
import json
import os
import re
import sys
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "dealflow.json"
LOOKBACK_DAYS = int(os.environ.get("LOOKBACK_DAYS", "75"))
KST = timezone(timedelta(hours=9))

# ---- taxonomy -------------------------------------------------------------
SECTORS = {
    "Spa & Wellness": {
        "ko": ["사우나", "찜질방", "스파", "온천", "목욕", "웰니스", "스파랜드", "워터파크"],
        "en": ["sauna", "spa", "onsen", "bathhouse", "wellness", "hot spring", "ryokan"],
    },
    "Golf & Membership": {
        "ko": ["골프장", "골프클럽", "컨트리클럽", "CC", "골프 회원권", "회원권", "골프존", "스크린골프"],
        "en": ["golf course", "golf club", "country club", "golf resort", "membership club"],
    },
    "Hotels & Villas": {
        "ko": ["호텔", "리조트", "콘도", "풀빌라", "별장", "모자이크", "스테이", "숙박"],
        "en": ["hotel", "resort", "villa", "hospitality", "serviced apartment", "lodging"],
    },
    "F&B Chains": {
        "ko": ["프랜차이즈", "외식", "커피", "치킨", "버거", "베이커리", "레스토랑", "다이닝"],
        "en": ["restaurant chain", "f&b", "food and beverage", "coffee chain", "bakery chain", "franchise"],
    },
    "Infrastructure": {
        "ko": ["데이터센터", "인프라", "발전소", "태양광", "풍력", "ESS", "도시가스", "물류센터", "충전소"],
        "en": ["data center", "infrastructure", "renewable", "solar", "wind farm", "energy storage", "toll road"],
    },
}

# signal -> (stage label, weight). Order matters: later stages win.
SIGNALS_KO = [
    (r"매각\s*(검토|추진)|매물로|매물\s*출회|새\s*주인|원매자|인수\s*후보|인수\s*검토|엑시트|회수", "Sale explored", 2),
    (r"주관사\s*선정|티저|투자설명서|IM\s*배포|LOI", "Process launched", 3),
    (r"예비입찰|숏리스트|적격인수후보", "Prelim bids", 4),
    (r"본입찰|인수전", "Binding bids", 5),
    (r"우선협상|우협", "Preferred bidder", 6),
    (r"SPA|주식매매계약|인수\s*계약|인수\s*완료|품었다|품는다|최종\s*인수", "Signed/closed", 7),
    (r"투자\s*유치|FI\s*유치|재무적\s*투자자|프리IPO|Pre-IPO|소수\s*지분|지분\s*투자|시리즈\s*[A-D]", "Raising capital", 3),
    (r"유상증자|제3자\s*배정|전환사채|CB\s*발행|교환사채|신주인수권", "PIPE / listed raise", 3),
    (r"경영권\s*(매각|인수|이전)", "Control change", 3),
]
SIGNALS_EN = [
    (r"explor\w* (a )?sale|for sale|put up for sale|strategic review|sale process|weigh\w* sale|considering (a )?sale|seeks? buyer", "Sale explored", 2),
    (r"advisers?|advisors? (hired|appointed)|teaser", "Process launched", 3),
    (r"shortlist|first[- ]round bids?|non-binding", "Prelim bids", 4),
    (r"binding bids?|final bids?|bidding war", "Binding bids", 5),
    (r"preferred bidder|exclusive talks", "Preferred bidder", 6),
    (r"agree[sd]? to (buy|acquire|sell)|to acquire|acquires|completes? (the )?acquisition|buys", "Signed/closed", 7),
    (r"rais(e|es|ing) \$|funding round|growth investment|minority stake|pre-ipo", "Raising capital", 3),
    (r"private placement|convertible bond|pipe deal", "PIPE / listed raise", 3),
]

KO_QUERIES = [
    # spa / sauna
    "사우나 매각", "찜질방 인수", "스파 매각 사모펀드", "온천 리조트 매각", "워터파크 매각",
    # golf
    "골프장 매각", "골프장 인수 사모펀드", "골프장 우선협상대상자", "골프장 예비입찰", "골프 회원권 회사 인수",
    # hotels / villas / membership
    "호텔 매각 사모펀드", "리조트 매각", "리조트 본입찰", "빌라모자이크", "프라이빗 별장 멤버십 투자", "호텔 우선협상대상자",
    # F&B (minor)
    "외식 프랜차이즈 매각", "프랜차이즈 사모펀드 인수", "커피 프랜차이즈 매각", "외식기업 투자 유치",
    # infra
    "데이터센터 매각", "인프라펀드 인수", "태양광 발전소 매각", "도시가스 매각",
    # generic leisure
    "레저 기업 매각", "숙박 플랫폼 투자 유치",
]

EN_QUERIES = [
    "hotel portfolio sale Japan private equity", "Japan ryokan onsen acquisition fund",
    "golf course acquisition Japan private equity", "Asia hotel sale fund 2026",
    "Singapore hotel sale", "Vietnam resort stake sale", "Thailand hotel acquisition private equity",
    "Australia golf course sale", "Asia spa wellness acquisition", "Asia restaurant chain stake sale private equity",
    "Southeast Asia F&B chain acquisition", "Asia data center stake sale", "Korea hotel acquisition fund",
]

NOISE = re.compile(r"사기|폭행|사망|화재|난동|경매시장|운세|연예|드라마|맛집|여행 ?꿀팁|추천 ?코스|오픈 ?이벤트|할인")


def clean(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", s or ""))).strip()


def fetch_naver(q, n=20):
    cid, sec = os.environ.get("NAVER_CLIENT_ID"), os.environ.get("NAVER_CLIENT_SECRET")
    if not cid:
        return []
    r = requests.get(
        "https://openapi.naver.com/v1/search/news.json",
        headers={"X-Naver-Client-Id": cid, "X-Naver-Client-Secret": sec},
        params={"query": q, "display": n, "sort": "date"},
        timeout=15,
    )
    out = []
    for it in r.json().get("items", []):
        try:
            dt = parsedate_to_datetime(it["pubDate"])
        except Exception:
            continue
        out.append({
            "title": clean(it["title"]), "summary": clean(it["description"]),
            "url": it.get("originallink") or it.get("link"), "dt": dt, "lang": "ko", "query": q,
            "source": urllib.parse.urlparse(it.get("originallink") or it.get("link")).netloc.replace("www.", ""),
        })
    return out


def fetch_gnews(q):
    url = "https://news.google.com/rss/search?" + urllib.parse.urlencode(
        {"q": q + " when:60d", "hl": "en-SG", "gl": "SG", "ceid": "SG:en"})
    try:
        root = ET.fromstring(requests.get(url, timeout=15, headers={"User-Agent": "Mozilla/5.0"}).content)
    except Exception as e:
        print("gnews fail", q, e, file=sys.stderr)
        return []
    out = []
    for it in root.iter("item"):
        t = clean(it.findtext("title"))
        src = clean(it.findtext("source")) or ""
        if src and t.endswith(" - " + src):
            t = t[: -len(src) - 3]
        try:
            dt = parsedate_to_datetime(it.findtext("pubDate"))
        except Exception:
            continue
        out.append({"title": t, "summary": "", "url": it.findtext("link"), "dt": dt,
                    "lang": "en", "query": q, "source": src})
    return out[:25]


def classify(a):
    full = f"{a['title']} {a['summary']}"
    text = full
    low = text.lower()
    if NOISE.search(text):
        return None
    sectors = []
    for name, kw in SECTORS.items():
        words = kw["ko"] if a["lang"] == "ko" else kw["en"]
        hits = [w for w in words if (re.search(r"(?<![A-Za-z])CC(?![A-Za-z])", text) if w == "CC" else w.lower() in low)]
        if hits:
            sectors.append((name, len(hits)))
    if not sectors:
        return None
    sectors.sort(key=lambda x: -x[1])
    stage, weight, signals = None, 0, []
    for rx, label, w in (SIGNALS_KO if a["lang"] == "ko" else SIGNALS_EN):
        if re.search(rx, text, re.I):
            signals.append(label)
            if w >= weight:
                stage, weight = label, w
    if not signals:
        return None
    structure = "Buyout"
    if "PIPE / listed raise" in signals:
        structure = "PIPE"
    elif "Raising capital" in signals:
        structure = "Growth equity / VC"
    size = parse_size(full)
    region = "Korea" if a["lang"] == "ko" else guess_region(full)
    # fit: sector priority + signal strength + ticket size within a 1,000억 fund
    pri = {"Spa & Wellness": 3, "Golf & Membership": 3, "Hotels & Villas": 3, "F&B Chains": 1, "Infrastructure": 1}
    fit = pri[sectors[0][0]] + min(weight, 6) / 2
    if size is not None:
        if size <= 1500:
            fit += 2           # control-able, or a 10–20% stake fits a 50–200억 ticket
        elif size <= 6000:
            fit += 1           # minority / co-invest only
        else:
            fit -= 1           # too big for the fund except as a small co-invest
    if stage == "Signed/closed":
        fit -= 2               # already gone; keep for comps
    return {
        "title": a["title"], "summary": a["summary"][:220], "url": a["url"], "source": a["source"],
        "date": a["dt"].astimezone(KST).strftime("%Y-%m-%d"), "region": region, "lang": a["lang"],
        "sector": sectors[0][0], "sectors": [s for s, _ in sectors], "stage": stage, "signals": signals,
        "structure": structure, "size_krw_eok": size, "fit": round(fit, 1),
    }


def parse_size(text):
    """Return a deal-size mention in 억원, if any (rough)."""
    m = re.search(r"(\d+(?:\.\d+)?)\s*조\s*(\d[\d,]*)?\s*억?", text)
    if m:
        v = float(m.group(1)) * 10000 + (float(m.group(2).replace(",", "")) if m.group(2) else 0)
        return round(v)
    m = re.search(r"(\d[\d,]*)\s*억", text)
    if m:
        return round(float(m.group(1).replace(",", "")))
    m = re.search(r"(?:US)?\$\s?(\d+(?:\.\d+)?)\s*(bn|billion|m|million)", text, re.I)
    if m:
        usd = float(m.group(1)) * (1e9 if m.group(2).lower().startswith("b") else 1e6)
        return round(usd * 1400 / 1e8)  # ~1,400 KRW/USD, rough
    return None


def guess_region(text):
    t = text.lower()
    for k, v in [("japan", "Japan"), ("tokyo", "Japan"), ("osaka", "Japan"), ("singapore", "Singapore"),
                 ("vietnam", "Vietnam"), ("thailand", "Thailand"), ("bangkok", "Thailand"), ("phuket", "Thailand"),
                 ("indonesia", "Indonesia"), ("bali", "Indonesia"), ("malaysia", "Malaysia"),
                 ("australia", "Australia"), ("new zealand", "New Zealand"), ("korea", "Korea"),
                 ("hong kong", "Hong Kong"), ("china", "China"), ("philippines", "Philippines"), ("india", "India")]:
        if k in t:
            return v
    return "APAC"


GEMINI_MODELS = ["gemini-3-flash-preview", "gemini-3.8-flash", "gemini-2.5-flash", "gemini-3.1-flash-lite"]
SCREEN_PROMPT = """You screen news for IGS Partners, a KRW 100bn (1,000억) Korea/APAC private equity fund.
Mandate: hospitality & leisure (saunas/spas/jjimjilbang, golf courses and golf/leisure memberships,
hotels, resorts, private villas and membership clubs such as MOZAIQ), F&B chains as a minor sleeve,
and infrastructure opportunistically. Structures: control buyout, growth equity / VC (minority in young brands such as MOZAIQ), PIPE in listed names, or co-invest.
Tickets roughly 50-200억 equity; bigger targets only as minority or co-invest.

For each numbered headline, decide whether it names a SPECIFIC company or asset that is for sale,
in a sale/M&A process, raising capital, or otherwise a plausible acquisition/investment target now.
Reject companies whose main business is outside these sectors (biotech, software, manufacturing, finance),
even if the article mentions a hotel, golf or infrastructure in passing. A conglomerate is kept only when a
specific leisure asset or unit is being sold.
Reject: policy, opinion columns, earnings, generic industry trends, listings of disclosures, crime, consumer promos,
and deals already closed (unless they reveal a seller still holding other assets for sale).

Return ONLY a JSON array, one object per KEPT headline:
{"i": <number>, "target": "<company/asset, short official name, no parentheses>",
 "target_en": "<English name, with Korean name in parentheses if Korean>",
 "target_zh": "<Simplified Chinese name, with Korean name in parentheses if Korean>",
 "sector": "Spa & Wellness|Golf & Membership|Hotels & Villas|F&B Chains|Infrastructure",
 "region": "Korea|Japan|Singapore|Vietnam|Thailand|Indonesia|Malaysia|Australia|Hong Kong|China|Philippines|India|APAC", "seller": "<current owner or null>", "buyers": "<named bidders or null>",
 "stage": "Sale explored|Process launched|Prelim bids|Binding bids|Preferred bidder|Raising capital|PIPE / listed raise|Distressed / rehab",
 "structure": "Buyout|Growth equity / VC|PIPE|Co-invest",
 "size_eok": <deal size in 억원 as a number or null>, "why": "<one line in Korean: why it fits or what the angle is>",
 "why_en": "<one line in English>", "why_zh": "<one line in Simplified Chinese>",
 "website": "<official company or asset website https://... if well-known, else null>",
 "fit": <1-10 fit with the mandate and ticket size>}

Headlines:
"""


def gemini_screen(rows):
    key = os.environ.get("GEMINI_API_KEY")
    if not key or not rows:
        return None
    lines = "\n".join(f"{i}. [{r['date']}|{r['region']}] {r['title']} — {r['summary'][:160]}" for i, r in enumerate(rows))
    body = {"contents": [{"parts": [{"text": SCREEN_PROMPT + lines}]}],
            "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"}}
    for m in GEMINI_MODELS:
        try:
            r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent",
                              params={"key": key}, json=body, timeout=240)
            if r.status_code != 200:
                print("gemini", m, r.status_code, file=sys.stderr)
                continue
            txt = r.json()["candidates"][0]["content"]["parts"][0]["text"]
            out = json.loads(txt[txt.find("["): txt.rfind("]") + 1])
            print(f"gemini {m}: kept {len(out)}/{len(rows)}")
            return out
        except Exception as e:
            print("gemini", m, e, file=sys.stderr)
    return None


def norm(t):
    return re.sub(r"[^0-9a-z가-힣]", "", t.lower())[:28]


def main():
    cutoff = datetime.now(timezone.utc) - timedelta(days=LOOKBACK_DAYS)
    raw = []
    for q in KO_QUERIES:
        raw += fetch_naver(q)
    for q in EN_QUERIES:
        raw += fetch_gnews(q)
    seen, rows = set(), []
    for a in sorted(raw, key=lambda x: x["dt"], reverse=True):
        if a["dt"] < cutoff:
            continue
        k = norm(a["title"])
        if k in seen:
            continue
        seen.add(k)
        c = classify(a)
        if c:
            rows.append(c)
    # second pass: Gemini keeps only real, specific targets and extracts target/seller/stage
    screened = None
    for start in range(0, len(rows), 80):
        part = gemini_screen(rows[start:start + 80])
        if part is None:
            screened = None
            break
        screened = (screened or []) + [dict(x, i=x["i"] + start) for x in part]
    if screened is not None:
        keep = []
        for x in screened:
            if not isinstance(x.get("i"), int) or x["i"] >= len(rows):
                continue
            r = rows[x["i"]]
            r.update({k: x.get(k) for k in ("target", "target_en", "target_zh", "seller", "buyers", "why", "why_en", "why_zh")})
            if x.get("website") and str(x.get("website")).startswith("http"):
                r["website"] = x["website"]
            r["sector"] = x.get("sector") or r["sector"]
            r["region"] = x.get("region") or r["region"]
            r["stage"] = x.get("stage") or r["stage"]
            r["structure"] = x.get("structure") or r["structure"]
            r["size_krw_eok"] = x.get("size_eok") or r["size_krw_eok"]
            r["fit"] = x.get("fit", r["fit"])
            r["screened"] = "gemini"
            keep.append(r)
        rows = keep
    excl = ROOT / "data" / "exclude.json"
    if excl.exists():
        drop = {norm(x) for x in json.loads(excl.read_text())}
        rows = [r for r in rows if norm(r.get("target") or r["title"]) not in drop]
    # keep previous items the new run no longer returns (history), newest first
    old = []
    if OUT.exists():
        old = json.loads(OUT.read_text()).get("items", [])
    keys = {norm(r["title"]) for r in rows}
    rows += [o for o in old if norm(o["title"]) not in keys and o["date"] >= cutoff.strftime("%Y-%m-%d")
             and (o.get("screened") or not any(r.get("screened") for r in rows))]
    rows.sort(key=lambda r: (r["date"], r["fit"]), reverse=True)
    web_path = ROOT / "data" / "websites.json"
    if web_path.exists():
        wmap = json.loads(web_path.read_text())
        wmap_norm = {norm(k): v for k, v in wmap.items()}
        for r in rows:
            tname = r.get("target") or ""
            if tname in wmap:
                r["website"] = wmap[tname]
            elif norm(tname) in wmap_norm and not r.get("website"):
                r["website"] = wmap_norm[norm(tname)]
    OUT.write_text(json.dumps({
        "generated": datetime.now(KST).strftime("%Y-%m-%d %H:%M KST"),
        "lookback_days": LOOKBACK_DAYS, "count": len(rows), "items": rows,
    }, ensure_ascii=False, indent=1))
    print(f"raw {len(raw)} -> kept {len(rows)}")


if __name__ == "__main__":
    main()
