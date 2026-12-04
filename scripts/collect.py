"""미국 건설 시황 대시보드용 자료 자동 수집 (GitHub Actions 에서 매일 실행).

모으는 것
  - 타 PJT 최근 동향: Google News RSS (한국어 · 영어) → 기업별 헤드라인
  - Texas 內 타사 PJT (TeraFab 본공장 · 연구용 팹 · TI Sherman) 뉴스
  - BLS 시계열 (시급 · CPI · 실업률 · PPI 자재 · 장비 임대) 원자료
  - 환율 (USD→KRW), Taylor 현장 날씨 예보 (Open-Meteo)

결과는 data/feed.json 하나. 대시보드(labor-market.html)가 열릴 때 jsDelivr → raw.githubusercontent 순으로 받는다.
표준 라이브러리만 쓴다 (pip 설치 없음). 한 항목이 실패해도 나머지는 저장하고, 실패한 항목은 이전 값을 유지한다.
"""
from __future__ import annotations

import email.utils
import html
import json
import os
import re
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FEED_PATH = ROOT / "data" / "feed.json"
UA = "Mozilla/5.0 (compatible; us-construction-market-collector/1.0)"
TIMEOUT_S = 25
NEWS_KEEP_DAYS = 120          # 이 기간보다 오래된 자동 수집 기사는 버림
NEWS_PER_COMPANY = 6          # 기업별로 남기는 최대 기사 수
TX_NEWS_PER_KEY = 6
RSS_WINDOW = "when:45d"       # Google News 검색 기간
NOISE = r"증시|특징주|주가|목표가|stock:|stock price|shares (rose|fell|jump|drop)|Most Read"  # 주식 · 모음 기사 거르기

# ---------------------------------------------------------------------------
# 뉴스 검색 정의
#   company : 대시보드의 기업 이름 (grp() 정규식과 맞아야 함)
#   name    : 제목에 회사 이름(정규식)이 있어야 채택
#   must    : 제목에 현장(지역) 정규식도 있어야 채택 (엉뚱한 기사 거르기)
#   phase   : (정규식, 호기) — 제목에서 호기를 추정, 못 찾으면 default_phase
# ---------------------------------------------------------------------------
COMPANIES = [
    {
        "company": "삼성전자", "name": r"삼성|Samsung", "default_phase": "",
        "queries": [("삼성 테일러 공장", "ko"), ("Samsung Taylor fab", "en")],
        "must": r"테일러|Taylor",
        "phase": [(r"2공장|2팹|Fab ?2|second fab", "Fab 2"), (r"1공장|Fab ?1", "Fab 1")],
    },
    {
        "company": "TSMC", "name": r"TSMC|타이완반도체|대만 TSMC", "default_phase": "",
        "queries": [("TSMC 애리조나 공장", "ko"), ("TSMC Arizona fab", "en")],
        "must": r"애리조나|Arizona|피닉스|Phoenix",
        "phase": [(r"2공장|second fab|Fab 21 ?P(hase)? ?2|Phase 2", "Phase 2"), (r"3공장|third fab|Phase 3", "Phase 3"),
                  (r"4공장|fourth fab|Phase 4", "Phase 4")],
    },
    {
        "company": "인텔", "name": r"인텔|Intel", "default_phase": "",
        "queries": [("Intel Ohio One fab", "en"), ("Intel Fab 52 Arizona", "en"), ("인텔 오하이오 공장", "ko")],
        "must": r"Ohio|오하이오|Fab ?52|Fab ?62|Ocotillo|Chandler|New Albany",
        "phase": [(r"Ohio|오하이오|New Albany", "Ohio One"), (r"Fab ?62", "Fab 62"), (r"Fab ?52", "Fab 52")],
    },
    {
        "company": "마이크론", "name": r"마이크론|Micron", "default_phase": "",
        "queries": [("Micron Clay New York megafab", "en"), ("Micron Boise fab", "en"), ("마이크론 뉴욕 공장", "ko")],
        "must": r"Clay|New York|뉴욕|Boise|보이시|Idaho|아이다호",
        "phase": [(r"Clay|New York|뉴욕", "NY 메가팹"), (r"Boise|보이시|Idaho|아이다호", "ID1·ID2")],
    },
    {
        "company": "SK하이닉스", "name": r"하이닉스|hynix", "default_phase": "첨단 패키징 팹",
        "queries": [("SK하이닉스 인디애나", "ko"), ("SK hynix Indiana West Lafayette", "en")],
        "must": r"인디애나|Indiana|West Lafayette|웨스트라파예트",
        "phase": [],
    },
    {
        "company": "글로벌파운드리", "name": r"글로벌파운드리|GlobalFoundries", "default_phase": "Fab 8",
        "queries": [("GlobalFoundries Malta fab", "en")],
        "must": r"Malta|New York|NY|말타",
        "phase": [],
    },
    {
        "company": "앰코 (Amkor)", "name": r"앰코|Amkor", "default_phase": "",
        "queries": [("Amkor Arizona Peoria", "en"), ("앰코 애리조나", "ko")],
        "must": r"Arizona|애리조나|Peoria|피오리아",
        "phase": [],
    },
    {
        "company": "텍사스 인스트루먼트 (TI)", "name": r"Texas Instruments|텍사스 인스트루먼트|\bTI\b", "default_phase": "",
        "queries": [("Texas Instruments Sherman fab", "en"), ("Texas Instruments Lehi", "en")],
        "must": r"Sherman|셔먼|Lehi|LFAB",
        "phase": [(r"Lehi|LFAB", "LFAB 2"), (r"Sherman|셔먼|SM[1-4]", "SM1 ~ SM4")],
    },
    {
        "company": "테라팹 (Tesla·SpaceX·Intel)", "name": r"테라팹|Terafab", "default_phase": "Phase 1",
        "queries": [("테라팹", "ko"), ("Terafab Tesla", "en")],
        "must": r"테라팹|Terafab|TeraFab",
        "phase": [(r"연구용|R&D|research fab|Giga Texas|Austin|오스틴", "Research FAB"), (r"Grimes|그라임스|본공장", "Phase 1")],
    },
]

# Texas 內 타사 PJT 카드 (TX_NEWS.items 의 키와 같음)
TX_KEYS = {
    "tf": {"queries": [("테라팹 그라임스", "ko"), ("Terafab Grimes County", "en"), ("테라팹", "ko")],
           "must": r"테라팹|Terafab|TeraFab", "exclude": r"연구용|research fab|Giga Texas"},
    "rf": {"queries": [("Terafab research fab Austin", "en"), ("테라팹 연구용 팹", "ko")],
           "must": r"(테라팹|Terafab|TeraFab).*(연구|research|R&D|Austin|오스틴|Giga)|(연구|research|R&D|Austin|오스틴|Giga).*(테라팹|Terafab|TeraFab)",
           "exclude": None},
    "ti": {"queries": [("Texas Instruments Sherman", "en")], "must": r"Sherman|셔먼", "exclude": None},
}

# 기사 제목 → 단계 태그 (대시보드의 tx3g 배지)
TAGS = [
    (r"착공|groundbreak|break(s|ing)? ground", "착공"),
    (r"장비|equipment|tool[- ]?in|scrubber|chiller|스크러버|칠러", "장비 반입"),
    (r"양산|가동|시운전|mass production|production start|operation|trial", "가동·양산"),
    (r"골조|철골|steel|structure|트러스|concrete|콘크리트", "골조"),
    (r"보조금|투자|subsid|CHIPS|invest|\$\d", "투자·보조금"),
    (r"인력|채용|노동|hiring|workforce|jobs|labor", "인력"),
    (r"지연|연기|delay|postpone|push(ed)? back", "일정 변경"),
]

# BLS 시리즈 — 대시보드 blsAll() 이 쓰는 것과 같음
BLS_SERIES = [
    "CES2000000008", "CUSR0000SA0", "CUUR0000SA0", "SMU48000002000000003", "LNU04032231",
    "WPUIP231200", "WPU1017", "PCU331420331420A", "WPU10250162", "WPU13330101", "WPU11752201A",
    "PCU5324125324121",
]

OM_URL = ("https://api.open-meteo.com/v1/forecast?latitude=30.5708&longitude=-97.4092"
          "&daily=weather_code,temperature_2m_max,temperature_2m_min,precipitation_sum,wind_speed_10m_max,wind_direction_10m_dominant"
          "&temperature_unit=fahrenheit&wind_speed_unit=mph&precipitation_unit=mm&timezone=America%2FChicago&forecast_days=7")


def log(msg: str) -> None:
    print(msg, flush=True)


def http_get(url: str, headers: dict | None = None) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
        return r.read()


def http_post_json(url: str, body: dict) -> dict:
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"User-Agent": UA, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
        return json.loads(r.read().decode("utf-8"))


# ---------------------------------------------------------------------------
# 뉴스
# ---------------------------------------------------------------------------
def rss_url(query: str, lang: str) -> str:
    q = urllib.parse.quote(f"{query} {RSS_WINDOW}")
    if lang == "ko":
        return f"https://news.google.com/rss/search?q={q}&hl=ko&gl=KR&ceid=KR:ko"
    return f"https://news.google.com/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en"


def parse_rss(raw: bytes) -> list[dict]:
    """Google News RSS → [{title, src, url, ts}] (ts = epoch ms)."""
    out = []
    root = ET.fromstring(raw)
    for it in root.iter("item"):
        title = html.unescape((it.findtext("title") or "").strip())
        link = (it.findtext("link") or "").strip()
        src_el = it.find("source")
        src = (src_el.text or "").strip() if src_el is not None else ""
        if src and title.endswith(" - " + src):
            title = title[: -len(" - " + src)].strip()
        pub = it.findtext("pubDate") or ""
        try:
            ts = int(email.utils.parsedate_to_datetime(pub).timestamp() * 1000)
        except (TypeError, ValueError):
            continue
        if title and link:
            out.append({"title": title, "src": src, "url": link, "ts": ts})
    return out


def norm_title(t: str) -> str:
    return re.sub(r"[\W_]+", "", t).lower()[:60]


def fetch_news(queries: list[tuple[str, str]], must: str, exclude: str | None, name: str | None = None) -> list[dict]:
    seen, out = set(), []
    for q, lang in queries:
        try:
            items = parse_rss(http_get(rss_url(q, lang)))
        except Exception as e:  # noqa: BLE001 — 한 검색이 실패해도 나머지는 계속
            log(f"  ! 뉴스 검색 실패 [{q}]: {e}")
            continue
        for n in items:
            if not re.search(must, n["title"], re.I):
                continue
            if re.search(NOISE, n["title"], re.I):
                continue
            if name and not re.search(name, n["title"], re.I):  # 회사 이름이 제목에 있어야 함 (다른 회사 기사 거르기)
                continue
            if exclude and re.search(exclude, n["title"], re.I):
                continue
            k = norm_title(n["title"])
            if k in seen:
                continue
            seen.add(k)
            out.append(n)
    out.sort(key=lambda n: n["ts"], reverse=True)
    return out


def tag_of(title: str) -> str:
    for rx, tag in TAGS:
        if re.search(rx, title, re.I):
            return tag
    return "동향"


def phase_of(title: str, spec: dict) -> str:
    for rx, ph in spec["phase"]:
        if re.search(rx, title, re.I):
            return ph
    return spec["default_phase"]


def ts_to_date(ts: int) -> str:
    return datetime.fromtimestamp(ts / 1000, tz=timezone.utc).astimezone(timezone(timedelta(hours=-6))).strftime("%Y-%m-%d")


def collect_updates(prev: list[dict], cutoff_ms: int) -> list[dict]:
    fresh = []
    for spec in COMPANIES:
        news = fetch_news(spec["queries"], spec["must"], None, spec["name"])[:NEWS_PER_COMPANY]
        log(f"  {spec['company']}: {len(news)}건")
        for n in news:
            fresh.append({
                "company": spec["company"], "phase": phase_of(n["title"], spec), "date": ts_to_date(n["ts"]),
                "text": f"{n['title']} ({n['src']})" if n["src"] else n["title"],
                "url": n["url"], "changed": False, "auto": True, "tag": tag_of(n["title"]), "ts": n["ts"],
            })
    # 이전 수집분과 합침 (RSS 기간이 지나도 NEWS_KEEP_DAYS 동안은 남김)
    specs = {c["company"]: c for c in COMPANIES}
    def still_valid(u: dict) -> bool:  # 이전 수집분도 지금 거르기 규칙을 다시 적용
        sp = specs.get(u.get("company"))
        return bool(sp) and not re.search(NOISE, u.get("text", ""), re.I) and bool(re.search(sp["name"], u.get("text", ""), re.I)) and bool(re.search(sp["must"], u.get("text", ""), re.I))
    merged, seen = [], set()
    for u in fresh + [x for x in prev if still_valid(x)]:
        k = norm_title(u.get("text", ""))
        if k in seen or u.get("ts", 0) < cutoff_ms:
            continue
        seen.add(k)
        merged.append(u)
    by_co: dict[str, list[dict]] = {}
    for u in sorted(merged, key=lambda x: x.get("ts", 0), reverse=True):
        by_co.setdefault(u["company"], []).append(u)
    kept = [u for lst in by_co.values() for u in lst[:NEWS_PER_COMPANY]]
    return sorted(kept, key=lambda x: (x["date"], x.get("ts", 0)), reverse=True)


def collect_tx_news(prev: dict) -> dict:
    items = {}
    for key, spec in TX_KEYS.items():
        news = fetch_news(spec["queries"], spec["must"], spec["exclude"])[:TX_NEWS_PER_KEY]
        log(f"  TX {key}: {len(news)}건")
        if not news and prev.get(key):
            items[key] = prev[key]  # 이번에 못 받으면 이전 값 유지
            continue
        items[key] = [{"ts": n["ts"], "d": datetime.fromtimestamp(n["ts"] / 1000, tz=timezone.utc).strftime("%-m/%-d"),
                       "tag": tag_of(n["title"]), "title": n["title"], "src": n["src"], "url": n["url"]} for n in news]
    return items


# ---------------------------------------------------------------------------
# 지표
# ---------------------------------------------------------------------------
def collect_bls() -> dict:
    """BLS 시리즈 원자료 → {id: [{ym, v, pre}] (오래된 → 최신)}. BLS_KEY 가 있으면 v2(한도 넉넉)."""
    key = os.environ.get("BLS_KEY", "").strip()
    year = datetime.now(timezone.utc).year
    body = {"seriesid": BLS_SERIES, "startyear": str(year - 3), "endyear": str(year)}
    url = "https://api.bls.gov/publicAPI/v1/timeseries/data/"
    if key:
        body["registrationkey"] = key
        url = "https://api.bls.gov/publicAPI/v2/timeseries/data/"
    j = http_post_json(url, body)
    if j.get("status") != "REQUEST_SUCCEEDED":
        raise RuntimeError("; ".join(j.get("message") or []) or j.get("status") or "BLS 오류")
    out = {}
    for se in j["Results"]["series"]:
        rows = []
        for d in se.get("data") or []:
            if not re.fullmatch(r"M(0[1-9]|1[0-2])", d.get("period", "")) or d.get("value") in (None, "-"):
                continue
            pre = any(f and re.search("preliminary", f.get("text", "") or "", re.I) for f in d.get("footnotes") or [])
            rows.append({"ym": f"{d['year']}-{d['period'][1:]}", "v": float(d["value"]), "pre": pre})
        if rows:
            out[se["seriesID"]] = sorted(rows, key=lambda r: r["ym"])
    return out


def collect_fx() -> dict:
    j = json.loads(http_get("https://open.er-api.com/v6/latest/USD"))
    v = j["rates"]["KRW"]
    dt = datetime.fromtimestamp(j.get("time_last_update_unix") or datetime.now().timestamp(), tz=timezone.utc)
    return {"v": v, "at": dt.astimezone(timezone(timedelta(hours=9))).strftime("%Y-%m-%d %H:%M") + " (KST) 갱신분",
            "src": "ExchangeRate-API (open.er-api.com) · 자동 수집", "url": "https://www.exchangerate-api.com/docs/free"}


def collect_weather() -> dict:
    return json.loads(http_get(OM_URL))


# ---------------------------------------------------------------------------
def main() -> int:
    prev = {}
    if FEED_PATH.exists():
        try:
            prev = json.loads(FEED_PATH.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            prev = {}
    now = datetime.now(timezone(timedelta(hours=-6)))  # Taylor 현지 (CST)
    cutoff_ms = int((now - timedelta(days=NEWS_KEEP_DAYS)).timestamp() * 1000)
    feed = {"version": 1, "at": now.strftime("%Y-%m-%d %H:%M"), "tz": "America/Chicago", "errs": []}

    steps = [
        ("updates", "타 PJT 최근 동향", lambda: collect_updates(prev.get("updates") or [], cutoff_ms)),
        ("tx_news", "Texas 타사 PJT", lambda: collect_tx_news((prev.get("tx_news") or {}).get("items") or {})),
        ("bls", "BLS", collect_bls),
        ("fx", "환율", collect_fx),
        ("om", "날씨", collect_weather),
    ]
    for key, name, fn in steps:
        log(f"[{name}]")
        try:
            val = fn()
            feed[key] = {"asof": now.strftime("%Y-%m-%d"), "items": val} if key == "tx_news" else val
        except Exception as e:  # noqa: BLE001 — 실패한 항목은 이전 값 유지
            log(f"  ! 실패: {e}")
            feed["errs"].append(f"{name}: {e}")
            if key in prev:
                feed[key] = prev[key]
    if feed.get("updates"):
        feed["updates_asof"] = max(u["date"] for u in feed["updates"])

    FEED_PATH.parent.mkdir(parents=True, exist_ok=True)
    FEED_PATH.write_text(json.dumps(feed, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    ok = len(steps) - len(feed["errs"])
    log(f"저장: {FEED_PATH.name} — 성공 {ok}/{len(steps)}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
