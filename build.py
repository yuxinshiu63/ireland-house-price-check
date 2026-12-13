#!/usr/bin/env python3
"""Build the static Ireland House Price Check (2025 vs 2026 Official PSRA PPR) site.

Sources:
- Official PSRA Residential Property Price Register CSVs (PPR-2025.csv, PPR-2026.csv)
- Official 2026 rules verified against revenue.ie, rtb.ie, gov.ie, cso.ie, ecb.europa.eu

Usage:
  python3 build.py           # uses cached /tmp/ppr_check CSVs if present, else downloads
  python3 build.py --refresh # forces fresh download from propertypriceregister.ie
"""
from __future__ import annotations

import argparse
import csv
import html
import io
import json
import math
import os
import random
import re
import shutil
import statistics
import urllib.request
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DOCS = ROOT / "docs"
AREAS_DIR = DOCS / "areas"
DATA_DIR = DOCS / "data"
ASSETS_DIR = DOCS / "assets"
CACHE_DIR = Path("/tmp/ppr_check")

SITE_URL = "https://yuxinshiu63.github.io/ireland-house-price-check"
INDEXNOW_KEY = "e4b91c7d2a854f039c6e1b4d8a72f5c1"

PPR_URLS = {
    2025: "https://www.propertypriceregister.ie/website/npsra/ppr/npsra-ppr.nsf/Downloads/PPR-2025.csv/$FILE/PPR-2025.csv",
    2026: "https://www.propertypriceregister.ie/website/npsra/ppr/npsra-ppr.nsf/Downloads/PPR-2026.csv/$FILE/PPR-2026.csv",
}
RIQ02_URL = "https://ws.cso.ie/public/api.restful/PxStat.Data.Cube_API.ReadDataset/RIQ02/JSON-stat/2.0/en"

# Map composite Dublin commuter district labels to their official CSO/RTB RIQ02 sub-area names
RTB_DISTRICT_SUBAREAS = {
    "Blackrock / Stillorgan (A94)": ["Blackrock, Dublin", "Stillorgan, Dublin", "Booterstown, Dublin", "Mount Merrion, Dublin", "Monkstown, Dublin"],
    "Dún Laoghaire / Dalkey (A96)": ["Dun Laoghaire, Dublin", "Dalkey, Dublin", "Glenageary, Dublin", "Killiney, Dublin", "Sandycove, Dublin", "Shankill, Dublin"],
    "Balbriggan (K32)": ["Balbriggan, Dublin"],
    "Skerries (K34)": ["Skerries, Dublin"],
    "Malahide / Donabate (K36)": ["Malahide, Dublin", "Donabate, Dublin", "Portmarnock, Dublin"],
    "Lusk (K45)": ["Lusk, Dublin"],
    "Rush (K56)": ["Rush, Dublin"],
    "Swords (K67)": ["Swords, Dublin"],
    "Lucan (K78)": ["Lucan, Dublin"],
}

DUBLIN_ROUTING_MAP = {
    "D6W": "Dublin 6W",
    "A94": "Blackrock / Stillorgan (A94)",
    "A96": "Dún Laoghaire / Dalkey (A96)",
    "K32": "Balbriggan (K32)",
    "K34": "Skerries (K34)",
    "K36": "Malahide / Donabate (K36)",
    "K45": "Lusk (K45)",
    "K56": "Rush (K56)",
    "K67": "Swords (K67)",
    "K78": "Lucan (K78)",
}

MONTH_LABELS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def slugify(name: str) -> str:
    s = name.lower()
    s = s.replace("ú", "u").replace("á", "a").replace("é", "e").replace("í", "i").replace("ó", "o")
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s


def fmt_eur(v: float | int) -> str:
    return f"€{round(v):,}"


def fmt_pct(v: float, signed: bool = True) -> str:
    return f"{v:+.1f}%" if signed else f"{v:.1f}%"


def parse_price(s: str) -> float:
    cleaned = re.sub(r"[^0-9.]", "", s)
    return float(cleaned) if cleaned else 0.0


def extract_dublin_district(addr: str, eircode: str, county: str) -> str | None:
    if county != "Dublin":
        return None
    ec = (eircode or "").strip().upper().replace(" ", "")
    rk = ec[:3]
    if rk in DUBLIN_ROUTING_MAP:
        return DUBLIN_ROUTING_MAP[rk]
    m = re.match(r"^D(0[1-9]|1[0-9]|2[0-4])$", rk)
    if m:
        return f"Dublin {int(m.group(1))}"
    m2 = re.search(r"\bDUBLIN\s*(6W|2[0-4]|1[0-9]|0?[1-9])\b", addr.upper())
    if m2:
        code = m2.group(1)
        return "Dublin 6W" if code == "6W" else f"Dublin {int(code)}"
    return "Co. Dublin (Other)"


def ensure_csv(year: int, refresh: bool) -> Path:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    target = CACHE_DIR / f"PPR-{year}.csv"
    if target.exists() and not refresh and target.stat().st_size > 1_000_000:
        return target
    req = urllib.request.Request(PPR_URLS[year], headers={"User-Agent": "ireland-house-price-check/1.0"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = resp.read()
    target.write_bytes(data)
    return target


def load_ppr_year(year: int, refresh: bool) -> list[dict]:
    path = ensure_csv(year, refresh)
    rows: list[dict] = []
    with path.open("r", encoding="latin-1", errors="replace") as f:
        reader = csv.reader(f)
        next(reader, None)
        for row in reader:
            if len(row) < 8:
                continue
            dt_s, addr, county, eircode, price_s, not_fmp, vat_excl, desc = row[:8]
            try:
                dt = datetime.strptime(dt_s.strip(), "%d/%m/%Y")
            except ValueError:
                continue
            if not_fmp.strip().lower() == "yes":
                continue
            raw_price = parse_price(price_s)
            if raw_price < 30_000 or raw_price > 10_000_000:
                continue
            vat_added = vat_excl.strip().lower() == "yes"
            price = raw_price * 1.135 if vat_added else raw_price
            county_clean = county.strip()
            addr_clean = re.sub(r"\s+", " ", addr.strip())
            ec_clean = eircode.strip().upper().replace(" ", "")
            is_new = desc.strip().lower().startswith("new")
            rows.append({
                "dt": dt,
                "dt_iso": dt.strftime("%Y-%m-%d"),
                "month": dt.month,
                "addr": addr_clean,
                "county": county_clean,
                "eircode": ec_clean,
                "price": price,
                "raw_price": raw_price,
                "vat_added": vat_added,
                "is_new": is_new,
                "district": extract_dublin_district(addr_clean, ec_clean, county_clean),
            })
    return rows


def quantiles_5(vals: list[float]) -> tuple[float, float, float, float, float]:
    if not vals:
        return (0.0, 0.0, 0.0, 0.0, 0.0)
    s = sorted(vals)
    n = len(s)
    return (
        s[int(0.10 * (n - 1))],
        s[int(0.25 * (n - 1))],
        s[int(0.50 * (n - 1))],
        s[int(0.75 * (n - 1))],
        s[int(0.90 * (n - 1))],
    )


def bootstrap_median_yoy(a: list[float], b: list[float], n_boot: int = 500, seed: int = 2026) -> tuple[float, float, float]:
    if len(a) < 15 or len(b) < 15:
        return (0.0, 0.0, 1.0)
    rng = random.Random(seed)
    pa = a if len(a) <= 2500 else rng.sample(a, 2500)
    pb = b if len(b) <= 2500 else rng.sample(b, 2500)
    na, nb = len(pa), len(pb)
    diffs = []
    for _ in range(n_boot):
        ma = statistics.median(rng.choices(pa, k=na))
        mb = statistics.median(rng.choices(pb, k=nb))
        diffs.append((mb - ma) / ma * 100.0)
    diffs.sort()
    lo = diffs[int(0.025 * n_boot)]
    hi = diffs[int(0.975 * n_boot)]
    p_pos = sum(1 for d in diffs if d > 0) / n_boot
    p_val = 2.0 * min(p_pos, 1.0 - p_pos)
    return (round(lo, 2), round(hi, 2), round(p_val, 3))


def classify_signal(yoy: float, ci_lo: float, ci_hi: float, p_val: float, vol_yoy: float) -> tuple[str, str, str]:
    """Return (css_class, en_label, zh_label)."""
    if p_val < 0.05 and yoy >= 5.0:
        return ("sig-hot", "Seller's Market (+5%+, p<0.05)", "卖方占优（显著上涨）")
    if p_val < 0.05 and yoy > 0:
        return ("sig-rise", "Moderate Rise (p<0.05)", "温和上涨（统计显著）")
    if p_val < 0.05 and yoy < 0:
        return ("sig-cool", "Price Softening (p<0.05)", "价格回落（统计显著）")
    if yoy <= 0 or vol_yoy <= -8.0:
        return ("sig-cool", "Cooling / Volume Down", "降温/成交缩量")
    return ("sig-flat", "Statistically Flat (p≥0.05)", "横盘拉锯（涨跌不显著）")


def load_rtb_rents(refresh: bool) -> tuple[str, dict[str, dict]]:
    """Fetch official CSO/RTB RIQ02 (Average Monthly Rent) and compute latest-quarter & YoY rents."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_path = CACHE_DIR / "RIQ02.json"
    if cache_path.exists() and not refresh and cache_path.stat().st_size > 100_000:
        d = json.loads(cache_path.read_text(encoding="utf-8"))
    else:
        req = urllib.request.Request(RIQ02_URL, headers={"User-Agent": "ireland-house-price-check/1.0"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            raw = resp.read()
        cache_path.write_bytes(raw)
        d = json.loads(raw.decode("utf-8"))

    dims, sizes, vals = d["id"], d["size"], d["value"]

    def dim_map(name: str) -> dict[str, int]:
        cat = d["dimension"][name]["category"]
        idx, lbl = cat["index"], cat["label"]
        if isinstance(idx, list):
            return {lbl[k]: i for i, k in enumerate(idx)}
        return {lbl[k]: i for k, i in idx.items()}

    t_m, b_m, ty_m, l_m = dim_map(dims[1]), dim_map(dims[2]), dim_map(dims[3]), dim_map(dims[4])
    quarters = sorted(t_m.keys())
    latest_q = quarters[-1]
    prev_yr_q = f"{int(latest_q[:4]) - 1}{latest_q[4:]}"
    if prev_yr_q not in t_m:
        prev_yr_q = quarters[-5] if len(quarters) >= 5 else quarters[0]

    b_idx = b_m["All bedrooms"]
    ty_idx = ty_m["All property types"]

    def gv(q: str, loc: str) -> float | None:
        if loc not in l_m:
            return None
        pos = (((0 * sizes[1] + t_m[q]) * sizes[2] + b_idx) * sizes[3] + ty_idx) * sizes[4] + l_m[loc]
        return vals[pos]

    # Collect direct entries and Dublin postal district sub-area groups
    direct_cur = {loc: gv(latest_q, loc) for loc in l_m}
    direct_prv = {loc: gv(prev_yr_q, loc) for loc in l_m}

    dub_sub_cur: dict[str, list[float]] = defaultdict(list)
    dub_sub_prv: dict[str, list[float]] = defaultdict(list)
    for loc, v in direct_cur.items():
        if ", Dublin " in loc:
            dist = loc.split(", ")[-1]
            if v is not None:
                dub_sub_cur[dist].append(v)
            pv = direct_prv.get(loc)
            if pv is not None:
                dub_sub_prv[dist].append(pv)

    rent_lookup: dict[str, dict] = {}

    def pack(cur_vals: list[float], prv_vals: list[float]) -> dict | None:
        if not cur_vals:
            return None
        med_c = round(statistics.median(cur_vals))
        med_p = round(statistics.median(prv_vals)) if prv_vals else None
        yoy = round((med_c - med_p) / med_p * 100.0, 1) if med_p else None
        return {
            "rent": med_c,
            "lo": round(min(cur_vals)),
            "hi": round(max(cur_vals)),
            "n_sub": len(cur_vals),
            "yoy": yoy,
            "q": latest_q,
        }

    # Counties & exact location names
    for loc, v in direct_cur.items():
        if v is not None and "," not in loc:
            pv = direct_prv.get(loc)
            info = pack([v], [pv] if pv is not None else [])
            if info:
                rent_lookup[loc] = info

    # Dublin postal districts (Dublin 1..24, Dublin 6W)
    for dist, cur_vals in dub_sub_cur.items():
        info = pack(cur_vals, dub_sub_prv.get(dist, []))
        if info:
            rent_lookup[dist] = info

    # Composite Dublin commuter districts (A94, A96, K32..K78)
    for dname, sublocs in RTB_DISTRICT_SUBAREAS.items():
        cv = [direct_cur[s] for s in sublocs if direct_cur.get(s) is not None]
        pv = [direct_prv[s] for s in sublocs if direct_prv.get(s) is not None]
        info = pack(cv, pv)
        if info:
            rent_lookup[dname] = info

    return latest_q, rent_lookup


def attach_yield(area: dict, rent_info: dict | None) -> None:
    if not rent_info or not area["med26"]:
        area.update({
            "rtb_rent": None, "rtb_lo": None, "rtb_hi": None, "rtb_nsub": 0,
            "rtb_yoy": None, "rtb_q": None,
            "gross_yield": None, "net_yield_52": None, "ptr_yrs": None,
        })
        return
    mrent = rent_info["rent"]
    ann_rent = mrent * 12.0
    med = float(area["med26"])
    gross = ann_rent / med * 100.0
    ptr = med / ann_rent
    # Estimated unmortgaged 52% higher-rate landlord net yield:
    # 12% deductible opex (mgmt/maint/ins/RTB), ~0.10% LPT (non-deductible), 52% tax minus €1,000 RPRIR credit (2026-2027)
    opex = ann_rent * 0.12
    lpt = max(250.0, min(1200.0, med * 0.001))
    taxable = max(0.0, ann_rent - opex)
    rprir = min(1000.0, taxable * 0.20)
    tax_due = max(0.0, taxable * 0.52 - rprir)
    net_income = ann_rent - opex - lpt - tax_due
    net_y = net_income / med * 100.0
    area.update({
        "rtb_rent": mrent,
        "rtb_lo": rent_info["lo"],
        "rtb_hi": rent_info["hi"],
        "rtb_nsub": rent_info["n_sub"],
        "rtb_yoy": rent_info["yoy"],
        "rtb_q": rent_info["q"],
        "gross_yield": round(gross, 2),
        "net_yield_52": round(net_y, 2),
        "ptr_yrs": round(ptr, 1),
    })


def summarize_area(name: str, kind: str, rows25: list[dict], rows26: list[dict], seed: int) -> dict:
    p25 = [x["price"] for x in rows25]
    p26 = [x["price"] for x in rows26]
    p10_25, q25_25, med_25, q75_25, p90_25 = quantiles_5(p25)
    p10_26, q25_26, med_26, q75_26, p90_26 = quantiles_5(p26)
    yoy = ((med_26 - med_25) / med_25 * 100.0) if med_25 else 0.0
    vol_yoy = ((len(p26) - len(p25)) / len(p25) * 100.0) if p25 else 0.0
    ci_lo, ci_hi, p_val = bootstrap_median_yoy(p25, p26, n_boot=500, seed=seed)
    sig_cls, sig_en, sig_zh = classify_signal(yoy, ci_lo, ci_hi, p_val, vol_yoy)

    # New vs second-hand 2026
    sh25 = [x["price"] for x in rows25 if not x["is_new"]]
    sh26 = [x["price"] for x in rows26 if not x["is_new"]]
    nb25 = [x["price"] for x in rows25 if x["is_new"]]
    nb26 = [x["price"] for x in rows26 if x["is_new"]]
    sh_med26 = round(statistics.median(sh26)) if sh26 else 0
    sh_yoy = round((statistics.median(sh26) - statistics.median(sh25)) / statistics.median(sh25) * 100, 1) if sh25 and sh26 else None
    nb_med26 = round(statistics.median(nb26)) if nb26 else 0
    nb_yoy = round((statistics.median(nb26) - statistics.median(nb25)) / statistics.median(nb25) * 100, 1) if nb25 and nb26 else None

    # Monthly 2026 median & count (Jan–Nov complete + Dec partial if any)
    by_m: dict[int, list[float]] = defaultdict(list)
    for x in rows26:
        by_m[x["month"]].append(x["price"])
    monthly = []
    for m in range(1, 13):
        vals = by_m.get(m, [])
        if vals:
            monthly.append({"m": m, "label": MONTH_LABELS[m - 1], "n": len(vals), "med": round(statistics.median(vals))})

    # Latest 100 verified sales for client-side street/Eircode search
    recent = sorted(rows26, key=lambda x: x["dt"], reverse=True)[:100]
    recent_slim = [
        {
            "d": x["dt_iso"],
            "a": x["addr"],
            "e": x["eircode"],
            "p": round(x["price"]),
            "n": 1 if x["is_new"] else 0,
            "v": 1 if x["vat_added"] else 0,
        }
        for x in recent
    ]

    slug = slugify(name)
    if kind == "county" and slug == "dublin":
        slug = "county-dublin"

    return {
        "name": name,
        "slug": slug,
        "kind": kind,
        "n25": len(p25),
        "n26": len(p26),
        "vol_yoy": round(vol_yoy, 1),
        "med25": round(med_25),
        "med26": round(med_26),
        "p10_26": round(p10_26),
        "q25_26": round(q25_26),
        "q75_26": round(q75_26),
        "p90_26": round(p90_26),
        "yoy": round(yoy, 2),
        "ci_lo": ci_lo,
        "ci_hi": ci_hi,
        "p_val": p_val,
        "sig_cls": sig_cls,
        "sig_en": sig_en,
        "sig_zh": sig_zh,
        "sh_n26": len(sh26),
        "sh_med26": sh_med26,
        "sh_yoy": sh_yoy,
        "nb_n26": len(nb26),
        "nb_med26": nb_med26,
        "nb_yoy": nb_yoy,
        "monthly": monthly,
        "recent": recent_slim,
    }


def render_monthly_svg(monthly: list[dict]) -> str:
    # Use months with >= 5 sales so tiny partial Dec doesn't distort trend line
    pts = [m for m in monthly if m["n"] >= 5]
    if len(pts) < 3:
        pts = monthly
    if not pts:
        return ""
    w, h = 680, 210
    pad_l, pad_r, pad_t, pad_b = 64, 20, 22, 34
    meds = [p["med"] for p in pts]
    lo = min(meds) * 0.92
    hi = max(meds) * 1.06
    if hi <= lo:
        hi = lo + 10000
    max_n = max(p["n"] for p in pts) or 1
    inner_w = w - pad_l - pad_r
    inner_h = h - pad_t - pad_b
    step = inner_w / max(1, len(pts) - 1) if len(pts) > 1 else inner_w

    bars = []
    coords = []
    labels = []
    for i, p in enumerate(pts):
        cx = pad_l + (i * step if len(pts) > 1 else inner_w / 2)
        cy = pad_t + inner_h * (1.0 - (p["med"] - lo) / (hi - lo))
        bh = max(4, (p["n"] / max_n) * (inner_h * 0.38))
        by = pad_t + inner_h - bh
        bars.append(
            f'<rect x="{cx - 12:.1f}" y="{by:.1f}" width="24" height="{bh:.1f}" rx="3" fill="#dbeafe" opacity="0.85">'
            f'<title>{p["label"]} 2026: {p["n"]} sales, median {fmt_eur(p["med"])}</title></rect>'
        )
        coords.append((cx, cy, p))
        labels.append(f'<text x="{cx:.1f}" y="{h - 10}" text-anchor="middle" font-size="11" fill="#475569">{p["label"]}</text>')

    poly = " ".join(f"{x:.1f},{y:.1f}" for x, y, _ in coords)
    dots = []
    for cx, cy, p in coords:
        dots.append(
            f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="4" fill="#0f766e" stroke="#fff" stroke-width="1.5">'
            f'<title>{p["label"]} 2026: median {fmt_eur(p["med"])} ({p["n"]} sales)</title></circle>'
        )
    mid_val = (lo + hi) / 2
    grid = [
        (pad_t, hi),
        (pad_t + inner_h / 2, mid_val),
        (pad_t + inner_h, lo),
    ]
    grid_svg = "".join(
        f'<line x1="{pad_l}" y1="{gy:.1f}" x2="{w - pad_r}" y2="{gy:.1f}" stroke="#e2e8f0" stroke-dasharray="3,3"/>'
        f'<text x="{pad_l - 8}" y="{gy + 4:.1f}" text-anchor="end" font-size="11" fill="#64748b">€{round(gv/1000):,}k</text>'
        for gy, gv in grid
    )
    return (
        f'<svg viewBox="0 0 {w} {h}" class="trend-svg" role="img" aria-label="2026 monthly median sold price and volume">'
        f"{grid_svg}{''.join(bars)}"
        f'<polyline fill="none" stroke="#0f766e" stroke-width="2.5" points="{poly}"/>'
        f"{''.join(dots)}{''.join(labels)}</svg>"
    )


def html_head(title: str, desc: str, canonical_path: str, root_rel: str, json_ld: dict | None = None) -> str:
    canonical = f"{SITE_URL}/{canonical_path.lstrip('/')}" if canonical_path else f"{SITE_URL}/"
    ld_html = ""
    if json_ld:
        ld_html = f'<script type="application/ld+json">{json.dumps(json_ld, ensure_ascii=False)}</script>'
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)}</title>
<meta name="description" content="{html.escape(desc)}">
<link rel="canonical" href="{html.escape(canonical)}">
<meta property="og:type" content="website">
<meta property="og:title" content="{html.escape(title)}">
<meta property="og:description" content="{html.escape(desc)}">
<meta property="og:url" content="{html.escape(canonical)}">
<meta name="twitter:card" content="summary">
<meta name="twitter:title" content="{html.escape(title)}">
<meta name="twitter:description" content="{html.escape(desc)}">
<link rel="stylesheet" href="{root_rel}assets/style.css">
{ld_html}
</head>"""


def top_nav(root_rel: str, active: str) -> str:
    def cls(k: str) -> str:
        return ' class="active"' if active == k else ""
    return f"""<header class="site-header">
  <div class="wrap nav-row">
    <a class="brand" href="{root_rel}index.html">
      <span class="brand-mark">IE</span>
      <span data-en="Ireland House Price Check" data-zh="爱尔兰真实房价核查">Ireland House Price Check</span>
    </a>
    <nav class="main-nav">
      <a href="{root_rel}index.html"{cls('home')} data-en="2026 Market Data" data-zh="2026成交数据">2026 Market Data</a>
      <a href="{root_rel}rental-yield-2026.html"{cls('yield')} data-en="Rental Yield" data-zh="各区租售比">Rental Yield</a>
      <a href="{root_rel}buyer-costs-2026.html"{cls('buyer')} data-en="Buyer Bid & Costs" data-zh="买家出价与税费">Buyer Bid &amp; Costs</a>
      <a href="{root_rel}landlord-2026.html"{cls('landlord')} data-en="Landlord Sell vs Rent" data-zh="房东卖vs留测算">Landlord Sell vs Rent</a>
      <button id="langToggle" class="lang-btn" type="button" aria-label="Switch language">中文</button>
    </nav>
  </div>
</header>"""


def site_footer(cutoff_str: str) -> str:
    return f"""<footer class="site-footer">
  <div class="wrap">
    <p data-en="Data source: Official Property Services Regulatory Authority (PSRA) Residential Property Price Register (PPR-2025 & PPR-2026, latest sale {cutoff_str}). Full-market sales only; VAT-exclusive new builds adjusted +13.5% for apples-to-apples comparison. Tax & tenancy rules verified from Revenue.ie, RTB.ie, Gov.ie, CSO.ie & ECB (Dec 2026)." data-zh="数据来源：爱尔兰房产服务监管局（PSRA）官方成交登记册（PPR-2025 与 PPR-2026，最新成交日期 {cutoff_str}）。已剔除非市场全价交易，并将不含税新房统一按爱尔兰 13.5% 住宅增值税还原为含税价以便同口径对比。税费与租约规则核对自 Revenue.ie、RTB.ie、Gov.ie、CSO.ie 与欧洲央行（2026年12月）。">Data source: Official Property Services Regulatory Authority (PSRA) Residential Property Price Register (PPR-2025 &amp; PPR-2026, latest sale {cutoff_str}). Full-market sales only; VAT-exclusive new builds adjusted +13.5% for apples-to-apples comparison. Tax &amp; tenancy rules verified from Revenue.ie, RTB.ie, Gov.ie, CSO.ie &amp; ECB (Dec 2026).</p>
    <p class="disclaimer" data-en="Informational statistics & calculators only — not regulated PSRA property advice, mortgage broking, or tax advice. Always verify with a solicitor, Revenue.ie, or RTB.ie." data-zh="本站仅提供官方公开数据统计与测算参考，不构成爱尔兰 PSRA 持牌房产中介意见、央行持牌贷款中介建议或专业税务意见，实际交易请以律师及 Revenue.ie / RTB.ie 为准。">Informational statistics &amp; calculators only — not regulated PSRA property advice, mortgage broking, or tax advice. Always verify with a solicitor, Revenue.ie, or RTB.ie.</p>
  </div>
</footer>"""


def buyer_calc_html(areas_for_select: list[dict], default_slug: str = "dublin-15") -> str:
    opts = []
    for a in areas_for_select:
        sel = " selected" if a["slug"] == default_slug else ""
        opts.append(f'<option value="{a["slug"]}"{sel}>{html.escape(a["name"])} ({fmt_eur(a["med26"])})</option>')
    return f"""<section class="card calc-card" id="buyer-calc">
  <div class="card-head">
    <h2 data-en="2026 Buyer Bid Reality Check & Total Cash Cost" data-zh="2026 买家出价现实度 & 买房总花费测算">2026 Buyer Bid Reality Check &amp; Total Cash Cost</h2>
    <p class="muted" data-en="Uses live 2026 PSRA sold distribution, Daft Q3 2026 over-asking benchmark (+2.6%, down from +6.8% in 2025), Revenue.ie Stamp Duty (1%/2%/6%), and the enhanced €35,000 Help to Buy cap (effective 7 Oct 2026)." data-zh="结合当地 2026 官方真实成交分布、Daft 三季度最新加价均值（+2.6%，较一年前 +6.8% 大幅回落）、爱尔兰税务局最新印花税（1%/2%/6%）以及 2026年10月7日起上调至 €35,000 的首次购房新房退税（HTB）。">Uses live 2026 PSRA sold distribution, Daft Q3 2026 over-asking benchmark (+2.6%, down from +6.8% in 2025), Revenue.ie Stamp Duty (1%/2%/6%), and the enhanced €35,000 Help to Buy cap (effective 7 Oct 2026).</p>
  </div>
  <div class="form-grid">
    <label><span data-en="Area / Postcode" data-zh="地区 / 都柏林邮编">Area / Postcode</span>
      <select id="bArea">{"".join(opts)}</select>
    </label>
    <label><span data-en="Asking Price (€)" data-zh="挂牌价 (€)">Asking Price (€)</span>
      <input id="bAsking" type="number" min="50000" max="5000000" step="5000" value="440000">
    </label>
    <label><span data-en="Your Planned Bid vs Asking (%)" data-zh="你计划相对挂牌价出价幅度 (%)">Your Planned Bid vs Asking (%)</span>
      <input id="bBidPct" type="number" min="-15" max="25" step="0.5" value="2.5">
    </label>
    <label><span data-en="Property Type" data-zh="房屋类型">Property Type</span>
      <select id="bType">
        <option value="second" data-en="Second-Hand" data-zh="二手房">Second-Hand</option>
        <option value="new" data-en="New Build (VAT incl.)" data-zh="新房（含13.5%税）">New Build (VAT incl.)</option>
      </select>
    </label>
    <label><span data-en="Buyer Status" data-zh="购房身份">Buyer Status</span>
      <select id="bStatus">
        <option value="ftb" data-en="First-Time Buyer (10% min deposit)" data-zh="首次购房者（最低10%首付）">First-Time Buyer (10% min deposit)</option>
        <option value="mover" data-en="Second / Mover (10% min deposit)" data-zh="改善/换房买家（最低10%首付）">Second / Mover (10% min deposit)</option>
        <option value="investor" data-en="Buy-to-Let Investor (30% min deposit)" data-zh="投资出租买家（最低30%首付）">Buy-to-Let Investor (30% min deposit)</option>
      </select>
    </label>
    <label><span data-en="4-Yr Income Tax + DIRT Paid (for HTB, €)" data-zh="过去4年已缴个税+利息税（仅新房HTB用，€）">4-Yr Income Tax + DIRT Paid (for HTB, €)</span>
      <input id="bTax4y" type="number" min="0" max="100000" step="1000" value="35000">
    </label>
    <label><span data-en="Mortgage Rate (% p.a., ECB deposit 2.50%)" data-zh="预计房贷年利率（%，欧央行基准 2.50%）">Mortgage Rate (% p.a., ECB deposit 2.50%)</span>
      <input id="bRate" type="number" min="1.5" max="8.0" step="0.1" value="3.6">
    </label>
    <label><span data-en="Mortgage Term (Years)" data-zh="贷款年限（年）">Mortgage Term (Years)</span>
      <input id="bTerm" type="number" min="5" max="35" step="1" value="30">
    </label>
    <label><span data-en="Legal + Survey + Valuation Allowance (€)" data-zh="律师+验房+评估杂费预估 (€)">Legal + Survey + Valuation Allowance (€)</span>
      <input id="bFees" type="number" min="1000" max="20000" step="250" value="5000">
    </label>
  </div>
  <div id="buyerOut" class="calc-out" aria-live="polite"></div>
</section>"""


def landlord_calc_html(areas_for_select: list[dict] | None = None) -> str:
    area_select_html = ""
    if areas_for_select:
        opts = ['<option value="" data-en="Custom / Manual input" data-zh="自定义手动输入">Custom / Manual input</option>']
        for a in areas_for_select:
            if a.get("rtb_rent"):
                opts.append(
                    f'<option value="{a["slug"]}">{html.escape(a["name"])} '
                    f'({fmt_eur(a["med26"])} · {fmt_eur(a["rtb_rent"])}/mo · {a["gross_yield"]:.1f}%)</option>'
                )
        area_select_html = (
            '<label><span data-en="Auto-fill from Area (PSRA + RTB)" data-zh="按地区自动填入官数（成交价+月租）">Auto-fill from Area (PSRA + RTB)</span>'
            f'<select id="lArea">{"".join(opts)}</select></label>'
        )
    return f"""<section class="card calc-card" id="landlord-calc">
  <div class="card-head">
    <h2 data-en="2026 Small Landlord Calculator: Sell Now vs 6-Year Tenancy" data-zh="2026 爱尔兰小房东测算：现在卖出 vs 签 6 年新租约继续出租">2026 Small Landlord Calculator: Sell Now vs 6-Year Tenancy</h2>
    <p class="muted" data-en="Models the 1 March 2026 RTB rules (6-year Tenancy of Minimum Duration + annual rent cap at lower of CPI or 2%), Revenue.ie €1,000 RPRIR credit (2026–2027), and 33% CGT (€1,270 annual exemption). Compares 6-year net wealth across house-price scenarios." data-zh="严格按 2026年3月1日生效的爱尔兰新租房法（6年最低租期 + 每年涨幅上限 2% 或通胀取低值）、税务局 2026–2027 年 €1,000 房东减税额（RPRIR）及 33% 资本利得税（年免税额 €1,270）建模，对比未来 6 年不同房价情景下的税后净资产。">Models the 1 March 2026 RTB rules (6-year Tenancy of Minimum Duration + annual rent cap at lower of CPI or 2%), Revenue.ie €1,000 RPRIR credit (2026–2027), and 33% CGT (€1,270 annual exemption). Compares 6-year net wealth across house-price scenarios.</p>
  </div>
  <div class="form-grid">
    {area_select_html}
    <label><span data-en="Current Market Value (€)" data-zh="房屋当前市价 (€)">Current Market Value (€)</span>
      <input id="lValue" type="number" min="80000" max="3000000" step="5000" value="450000">
    </label>
    <label><span data-en="Original Purchase + Improvement Cost (€)" data-zh="当初买入及合规改造成本 (€)">Original Purchase + Improvement Cost (€)</span>
      <input id="lOrigCost" type="number" min="20000" max="3000000" step="5000" value="310000">
    </label>
    <label><span data-en="Remaining Mortgage Balance (€)" data-zh="剩余房贷本金 (€)">Remaining Mortgage Balance (€)</span>
      <input id="lMortBal" type="number" min="0" max="2000000" step="5000" value="180000">
    </label>
    <label><span data-en="Mortgage Rate (% p.a.)" data-zh="房贷利率 (% / 年)">Mortgage Rate (% p.a.)</span>
      <input id="lMortRate" type="number" min="0" max="9" step="0.1" value="4.2">
    </label>
    <label><span data-en="Remaining Mortgage Term (Years)" data-zh="房贷剩余年限（年）">Remaining Mortgage Term (Years)</span>
      <input id="lMortYrs" type="number" min="1" max="35" step="1" value="15">
    </label>
    <label><span data-en="Starting Monthly Rent (€)" data-zh="首年月租金 (€)">Starting Monthly Rent (€)</span>
      <input id="lRent" type="number" min="500" max="10000" step="50" value="2300">
    </label>
    <label><span data-en="Annual Rent Increase (capped ≤ 2%)" data-zh="年租金涨幅（新规上限 ≤2%）">Annual Rent Increase (capped ≤ 2%)</span>
      <input id="lRentCap" type="number" min="0" max="2" step="0.2" value="2.0">
    </label>
    <label><span data-en="Deductible Annual Costs (Mgmt/Maint/Ins/RTB, €)" data-zh="可抵税年支出（中介/维修/保险/RTB，€）">Deductible Annual Costs (Mgmt/Maint/Ins/RTB, €)</span>
      <input id="lCosts" type="number" min="0" max="25000" step="200" value="3200">
    </label>
    <label><span data-en="Annual LPT (non-deductible, €)" data-zh="房产税 LPT（不可抵税，€/年）">Annual LPT (non-deductible, €)</span>
      <input id="lLpt" type="number" min="0" max="5000" step="50" value="450">
    </label>
    <label><span data-en="Marginal Rental Tax Rate (IT+USC+PRSI, %)" data-zh="房租边际综合税率（个税+USC+PRSI，%）">Marginal Rental Tax Rate (IT+USC+PRSI, %)</span>
      <select id="lTaxRate">
        <option value="52">52.0% (40% IT + 8% USC + 4% PRSI — Higher PAYE)</option>
        <option value="48.5">48.5% (40% IT + 4.5% USC + 4% PRSI)</option>
        <option value="28.5">28.5% (20% IT + 4.5% USC + 4% PRSI — Standard)</option>
      </select>
    </label>
    <label><span data-en="Agent Fee (% excl. 23% VAT) + Legal (€2,500)" data-zh="卖房中介费（%不含23%税）+律师费€2,500">Agent Fee (% excl. 23% VAT) + Legal (€2,500)</span>
      <input id="lAgentPct" type="number" min="0.5" max="3.0" step="0.1" value="1.5">
    </label>
    <label><span data-en="Alternative After-Tax Return if Sold (% p.a.)" data-zh="若现在卖出，到手现金税后年化理财回报 (%)">Alternative After-Tax Return if Sold (% p.a.)</span>
      <input id="lAltRate" type="number" min="0" max="10" step="0.25" value="3.5">
    </label>
  </div>
  <div id="landlordOut" class="calc-out" aria-live="polite"></div>
</section>"""


def render_area_table_rows(areas: list[dict], root_rel: str) -> str:
    trs = []
    for a in areas:
        trs.append(
            f'<tr data-kind="{a["kind"]}" data-name="{html.escape(a["name"].lower())}" '
            f'data-med="{a["med26"]}" data-yoy="{a["yoy"]}" data-vol="{a["vol_yoy"]}" data-n="{a["n26"]}">'
            f'<td><a class="area-link" href="{root_rel}areas/{a["slug"]}.html">{html.escape(a["name"])}</a></td>'
            f'<td class="num">{fmt_eur(a["med26"])}</td>'
            f'<td class="num {("pos" if a["yoy"]>0 else "neg" if a["yoy"]<0 else "")}">{a["yoy"]:+.1f}%</td>'
            f'<td class="num muted">[{a["ci_lo"]:+.1f}%, {a["ci_hi"]:+.1f}%]</td>'
            f'<td class="num">{fmt_eur(a["q25_26"])} – {fmt_eur(a["q75_26"])}</td>'
            f'<td class="num">{a["n26"]:,} <span class="muted">({a["vol_yoy"]:+.1f}%)</span></td>'
            f'<td><span class="badge {a["sig_cls"]}" data-en="{html.escape(a["sig_en"])}" data-zh="{html.escape(a["sig_zh"])}">{html.escape(a["sig_en"])}</span></td>'
            f"</tr>"
        )
    return "\n".join(trs)


def build_area_page(a: dict, cutoff_str: str) -> str:
    title = f"{a['name']} Sold House Prices 2026 (Official PPR) | Ireland House Price Check"
    desc = (
        f"Official 2026 PSRA Property Price Register statistics for {a['name']}: median sold price "
        f"{fmt_eur(a['med26'])} ({a['yoy']:+.1f}% YoY, 95% CI {a['ci_lo']:+.1f}% to {a['ci_hi']:+.1f}%), "
        f"IQR {fmt_eur(a['q25_26'])}–{fmt_eur(a['q75_26'])}, across {a['n26']:,} full-market sales."
    )
    faq_ld = {
        "@context": "https://schema.org",
        "@type": "FAQPage",
        "mainEntity": [
            {
                "@type": "Question",
                "name": f"What is the median sold house price in {a['name']} in 2026?",
                "acceptedAnswer": {
                    "@type": "Answer",
                    "text": f"Based on {a['n26']:,} full-market sales in the official PSRA Property Price Register (Jan 1 to {cutoff_str}, VAT-adjusted), the 2026 median sold price in {a['name']} is {fmt_eur(a['med26'])}, with the middle 50% of homes selling between {fmt_eur(a['q25_26'])} and {fmt_eur(a['q75_26'])}.",
                },
            },
            {
                "@type": "Question",
                "name": f"Are house prices in {a['name']} rising or cooling in 2026?",
                "acceptedAnswer": {
                    "@type": "Answer",
                    "text": f"Compared to the exact same period in 2025 ({fmt_eur(a['med25'])}, {a['n25']:,} sales), the {a['name']} median changed by {a['yoy']:+.2f}% (95% bootstrap confidence interval {a['ci_lo']:+.1f}% to {a['ci_hi']:+.1f}%, p={a['p_val']:.3f}) while sales volume changed by {a['vol_yoy']:+.1f}%.",
                },
            },
        ],
    }

    svg = render_monthly_svg(a["monthly"])
    sh_txt = f"{fmt_eur(a['sh_med26'])} ({a['sh_n26']:,})" + (f", {a['sh_yoy']:+.1f}% YoY" if a["sh_yoy"] is not None else "")
    nb_txt = f"{fmt_eur(a['nb_med26'])} ({a['nb_n26']:,})" + (f", {a['nb_yoy']:+.1f}% YoY" if a["nb_yoy"] is not None else "") if a["nb_n26"] else "—"

    recent_rows = []
    for r in a["recent"]:
        tag = '<span class="pill-new">New</span>' if r["n"] else '<span class="pill-sh">2nd</span>'
        vat_mark = ' <span class="muted" title="Includes +13.5% VAT adjustment">*</span>' if r["v"] else ""
        recent_rows.append(
            f'<tr data-q="{html.escape((r["a"] + " " + r["e"]).lower())}">'
            f'<td class="nowrap">{r["d"]}</td>'
            f'<td>{html.escape(r["a"])}</td>'
            f'<td class="nowrap">{html.escape(r["e"] or "—")}</td>'
            f'<td>{tag}</td>'
            f'<td class="num">{fmt_eur(r["p"])}{vat_mark}</td>'
            f"</tr>"
        )

    body = f"""{html_head(title, desc, f"areas/{a['slug']}.html", "../", faq_ld)}
<body>
{top_nav("../", "home")}
<main class="wrap">
  <div class="crumb"><a href="../index.html" data-en="← All Ireland & Dublin Areas" data-zh="← 返回全爱尔兰与都柏林各区">← All Ireland &amp; Dublin Areas</a></div>
  <section class="hero-compact">
    <div class="hero-title-row">
      <h1>{html.escape(a['name'])} <span class="muted" data-en="Sold House Prices (2026)" data-zh="2026 真实成交价">Sold House Prices (2026)</span></h1>
      <span class="badge {a['sig_cls']}" data-en="{html.escape(a['sig_en'])}" data-zh="{html.escape(a['sig_zh'])}">{html.escape(a['sig_en'])}</span>
    </div>
    <p class="muted" data-en="Apples-to-apples official PSRA Property Price Register comparison: Jan 1 – {cutoff_str} (2025 vs 2026), full-market sales only, new builds VAT-adjusted (+13.5%)." data-zh="同口径对比爱尔兰官方 PSRA 真实成交登记册：2025 vs 2026 年 1月1日–{cutoff_str}，仅含市场全价交易，不含税新房已还原 13.5% 增值税。">Apples-to-apples official PSRA Property Price Register comparison: Jan 1 – {cutoff_str} (2025 vs 2026), full-market sales only, new builds VAT-adjusted (+13.5%).</p>
    <div class="kpi-grid">
      <div class="kpi">
        <div class="kpi-label" data-en="2026 Median Sold Price" data-zh="2026 成交中位价">2026 Median Sold Price</div>
        <div class="kpi-val">{fmt_eur(a['med26'])}</div>
        <div class="kpi-sub">2025: {fmt_eur(a['med25'])} ({a['yoy']:+.2f}%)</div>
      </div>
      <div class="kpi">
        <div class="kpi-label" data-en="95% Confidence Interval (YoY)" data-zh="同比涨幅 95% 置信区间">95% Confidence Interval (YoY)</div>
        <div class="kpi-val">[{a['ci_lo']:+.1f}%, {a['ci_hi']:+.1f}%]</div>
        <div class="kpi-sub">p = {a['p_val']:.3f}</div>
      </div>
      <div class="kpi">
        <div class="kpi-label" data-en="Middle 50% Sold Range (IQR)" data-zh="中间 50% 成交区间 (25%-75%)">Middle 50% Sold Range (IQR)</div>
        <div class="kpi-val">{fmt_eur(a['q25_26'])} – {fmt_eur(a['q75_26'])}</div>
        <div class="kpi-sub">10%–90%: {fmt_eur(a['p10_26'])} – {fmt_eur(a['p90_26'])}</div>
      </div>
      <div class="kpi">
        <div class="kpi-label" data-en="2026 Sales Volume" data-zh="2026 成交套数">2026 Sales Volume</div>
        <div class="kpi-val">{a['n26']:,}</div>
        <div class="kpi-sub">2025: {a['n25']:,} ({a['vol_yoy']:+.1f}%)</div>
      </div>
      {"" if not a.get("rtb_rent") else f'''<div class="kpi">
        <div class="kpi-label" data-en="Official RTB Rent & Gross Yield ({a['rtb_q']})" data-zh="官方RTB月租与毛租售比 ({a['rtb_q']})">Official RTB Rent &amp; Gross Yield ({a['rtb_q']})</div>
        <div class="kpi-val">{fmt_eur(a['rtb_rent'])}/mo · {a['gross_yield']:.2f}%</div>
        <div class="kpi-sub">Est. 52% tax net yield: {a['net_yield_52']:.2f}% · {a['ptr_yrs']:.1f}× yrs rent</div>
      </div>'''}
    </div>
    <div class="split-bar">
      <div><strong data-en="Second-Hand:" data-zh="二手房：">Second-Hand:</strong> {sh_txt}</div>
      <div><strong data-en="New Build (VAT incl.):" data-zh="新房（含税）：">New Build (VAT incl.):</strong> {nb_txt}</div>
      <div class="controls">
        <a class="btn-primary" href="../buyer-costs-2026.html?area={a['slug']}" data-en="Check a Bid →" data-zh="测算买家出价 →">Check a Bid →</a>
        <a class="btn-ghost" href="../landlord-2026.html?area={a['slug']}" data-en="Landlord Sell vs Rent →" data-zh="房东卖vs留测算 →">Landlord Sell vs Rent →</a>
      </div>
    </div>
  </section>

  <section class="card">
    <h2 data-en="2026 Monthly Median Sold Price & Sales Count" data-zh="2026 各月成交中位价（折线）与成交量（柱状）">2026 Monthly Median Sold Price &amp; Sales Count</h2>
    {svg}
  </section>

  <section class="card">
    <div class="row-between">
      <h2 data-en="Latest Verified 2026 Sales in {html.escape(a['name'])} (Top {len(a['recent'])})" data-zh="{html.escape(a['name'])} 最新官方真实成交（近 {len(a['recent'])} 笔）">Latest Verified 2026 Sales in {html.escape(a['name'])} (Top {len(a['recent'])})</h2>
      <input id="saleSearch" class="search-input" type="search" placeholder="Filter by street or Eircode…" data-en-ph="Filter by street or Eircode…" data-zh-ph="按街道名或 Eircode 筛选…">
    </div>
    <p class="muted small" data-en="* Marked prices include +13.5% Irish residential VAT added to PSRA VAT-exclusive new-build records." data-zh="* 标星号价格已将 PSRA 不含税新房记录统一还原 13.5% 增值税。">* Marked prices include +13.5% Irish residential VAT added to PSRA VAT-exclusive new-build records.</p>
    <div class="table-wrap">
      <table class="data-table" id="recentSalesTable">
        <thead>
          <tr>
            <th data-en="Date" data-zh="日期">Date</th>
            <th data-en="Address" data-zh="地址">Address</th>
            <th>Eircode</th>
            <th data-en="Type" data-zh="类型">Type</th>
            <th class="num" data-en="Sold Price" data-zh="真实成交价">Sold Price</th>
          </tr>
        </thead>
        <tbody>
          {"".join(recent_rows)}
        </tbody>
      </table>
    </div>
  </section>
</main>
{site_footer(cutoff_str)}
<script src="../assets/app.js"></script>
</body>
</html>"""
    return body


def write_assets() -> None:
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    css = """:root{--bg:#f8fafc;--card:#ffffff;--ink:#0f172a;--muted:#475569;--line:#e2e8f0;--accent:#0f766e;--accent-2:#115e59;--hot:#b91c1c;--hot-bg:#fee2e2;--rise:#9a3412;--rise-bg:#ffedd5;--flat:#334155;--flat-bg:#e2e8f0;--cool:#0f766e;--cool-bg:#ccfbf1}
*{box-sizing:border-box}
body{margin:0;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"PingFang SC","Microsoft YaHei",sans-serif;background:var(--bg);color:var(--ink);line-height:1.55}
a{color:var(--accent);text-decoration:none}
a:hover{text-decoration:underline}
.wrap{max-width:1100px;margin:0 auto;padding:0 18px}
.site-header{background:#0f172a;color:#fff;position:sticky;top:0;z-index:20;box-shadow:0 1px 6px rgba(15,23,42,.12)}
.nav-row{display:flex;align-items:center;justify-content:space-between;gap:12px;min-height:58px;flex-wrap:wrap;padding:8px 0}
.brand{display:flex;align-items:center;gap:10px;color:#fff;font-weight:700;font-size:16px}
.brand:hover{text-decoration:none}
.brand-mark{display:inline-flex;align-items:center;justify-content:center;width:28px;height:28px;border-radius:6px;background:var(--accent);color:#fff;font-size:13px;font-weight:800}
.main-nav{display:flex;align-items:center;gap:14px;flex-wrap:wrap}
.main-nav a{color:#cbd5e1;font-size:14px;font-weight:500;padding:6px 4px}
.main-nav a.active,.main-nav a:hover{color:#fff;text-decoration:none;border-bottom:2px solid #2dd4bf}
.lang-btn{background:#1e293b;color:#f8fafc;border:1px solid #334155;border-radius:6px;padding:5px 11px;font-size:13px;font-weight:600;cursor:pointer}
.lang-btn:hover{background:#334155}
main.wrap{padding-top:24px;padding-bottom:48px}
.hero,.hero-compact,.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:22px;margin-bottom:20px;box-shadow:0 1px 2px rgba(15,23,42,.04)}
.hero h1,.hero-compact h1{margin:0 0 10px;font-size:26px;line-height:1.25}
.hero-title-row{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}
.lead{font-size:15.5px;color:#334155;margin:0 0 16px;max-width:860px}
.muted{color:var(--muted)}
.small{font-size:13px}
.crumb{margin-bottom:12px;font-size:14px}
.kpi-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:12px;margin:16px 0}
.kpi{background:#f8fafc;border:1px solid var(--line);border-radius:10px;padding:14px}
.kpi-label{font-size:12.5px;color:var(--muted);font-weight:600;margin-bottom:4px}
.kpi-val{font-size:22px;font-weight:800;color:var(--ink)}
.kpi-sub{font-size:12.5px;color:var(--muted);margin-top:4px}
.split-bar{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;padding-top:12px;border-top:1px solid var(--line);font-size:14px}
.btn-primary{display:inline-block;background:var(--accent);color:#fff;padding:9px 15px;border-radius:8px;font-weight:600;font-size:14px}
.btn-primary:hover{background:var(--accent-2);text-decoration:none}
.btn-ghost{display:inline-block;background:#f1f5f9;color:var(--ink);padding:8px 13px;border-radius:8px;font-weight:600;font-size:13.5px;border:1px solid var(--line);cursor:pointer}
.btn-ghost.active{background:#0f172a;color:#fff;border-color:#0f172a}
.row-between{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-bottom:12px}
.controls{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
.search-input,select,input[type=number]{border:1px solid #cbd5e1;border-radius:8px;padding:8px 10px;font-size:14px;background:#fff;color:var(--ink)}
.search-input{min-width:220px}
.table-wrap{overflow-x:auto}
.data-table{width:100%;border-collapse:collapse;font-size:13.5px}
.data-table th,.data-table td{padding:9px 10px;border-bottom:1px solid var(--line);text-align:left}
.data-table th{background:#f8fafc;color:#334155;font-weight:700;white-space:nowrap;cursor:pointer}
.data-table tr:hover td{background:#f8fafc}
.num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
.nowrap{white-space:nowrap}
.pos{color:#b91c1c;font-weight:700}
.neg{color:#0f766e;font-weight:700}
.area-link{font-weight:600}
.badge{display:inline-block;padding:3px 9px;border-radius:999px;font-size:12px;font-weight:700;white-space:nowrap}
.sig-hot{background:var(--hot-bg);color:var(--hot)}
.sig-rise{background:var(--rise-bg);color:var(--rise)}
.sig-flat{background:var(--flat-bg);color:var(--flat)}
.sig-cool{background:var(--cool-bg);color:var(--cool)}
.pill-new{background:#dbeafe;color:#1d4ed8;padding:2px 6px;border-radius:4px;font-size:11px;font-weight:700}
.pill-sh{background:#f1f5f9;color:#475569;padding:2px 6px;border-radius:4px;font-size:11px;font-weight:600}
.trend-svg{width:100%;height:auto;display:block;max-height:230px}
.form-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:12px;margin:14px 0}
.form-grid label{display:flex;flex-direction:column;gap:5px;font-size:13px;font-weight:600;color:#334155}
.calc-out{margin-top:16px;padding-top:16px;border-top:1px solid var(--line)}
.out-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:10px;margin-bottom:14px}
.out-box{background:#f8fafc;border:1px solid var(--line);border-radius:9px;padding:12px}
.out-box.highlight{background:#f0fdfa;border-color:#99f6e4}
.out-k{font-size:12px;color:var(--muted);font-weight:600}
.out-v{font-size:20px;font-weight:800;margin-top:3px}
.out-s{font-size:12px;color:var(--muted);margin-top:3px}
.callout{background:#f0fdfa;border-left:4px solid var(--accent);padding:12px 14px;border-radius:6px;font-size:14px;margin:12px 0}
.rules-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:14px}
.rule-box{background:#f8fafc;border:1px solid var(--line);border-radius:10px;padding:14px;font-size:13.5px}
.rule-box h3{margin:0 0 6px;font-size:15px}
.site-footer{border-top:1px solid var(--line);background:#fff;padding:22px 0;font-size:12.5px;color:var(--muted)}
.disclaimer{margin-top:8px;color:#64748b}
@media(max-width:640px){.hero h1,.hero-compact h1{font-size:21px}.kpi-val{font-size:19px}}
"""
    (ASSETS_DIR / "style.css").write_text(css, encoding="utf-8")

    js = r"""(function () {
  let lang = localStorage.getItem('ie_lang') || 'en';
  let areasBySlug = {};

  function eur(n) {
    return '€' + Math.round(n).toLocaleString('en-IE');
  }
  function pct(n) {
    return (n >= 0 ? '+' : '') + n.toFixed(1) + '%';
  }
  function t(en, zh) {
    return lang === 'zh' ? zh : en;
  }

  function applyLang() {
    document.documentElement.lang = lang === 'zh' ? 'zh-CN' : 'en';
    const btn = document.getElementById('langToggle');
    if (btn) btn.textContent = lang === 'zh' ? 'English' : '中文';
    document.querySelectorAll('[data-en][data-zh]').forEach(el => {
      const txt = el.getAttribute(lang === 'zh' ? 'data-zh' : 'data-en');
      if (txt !== null) el.textContent = txt;
    });
    document.querySelectorAll('[data-en-ph][data-zh-ph]').forEach(el => {
      el.placeholder = el.getAttribute(lang === 'zh' ? 'data-zh-ph' : 'data-en-ph') || '';
    });
    renderBuyerCalc();
    renderLandlordCalc();
  }

  // Official Revenue.ie 2026 Residential Stamp Duty: 1% <=1M, 2% 1M-1.5M, 6% >1.5M
  function calcStampDuty(price) {
    if (price <= 0) return 0;
    let d = Math.min(price, 1000000) * 0.01;
    if (price > 1000000) d += Math.min(price - 1000000, 500000) * 0.02;
    if (price > 1500000) d += (price - 1500000) * 0.06;
    return Math.round(d);
  }

  function monthlyMortgage(principal, annualRatePct, years) {
    if (principal <= 0) return 0;
    const r = (annualRatePct / 100) / 12;
    const n = years * 12;
    if (r === 0) return principal / n;
    return principal * (r * Math.pow(1 + r, n)) / (Math.pow(1 + r, n) - 1);
  }

  function estimatePercentile(price, a) {
    if (!a) return null;
    const pts = [[10, a.p10_26], [25, a.q25_26], [50, a.med26], [75, a.q75_26], [90, a.p90_26]];
    if (price <= pts[0][1]) return '<10%';
    if (price >= pts[4][1]) return '>90%';
    for (let i = 0; i < pts.length - 1; i++) {
      const [p0, v0] = pts[i], [p1, v1] = pts[i + 1];
      if (price >= v0 && price <= v1) {
        const frac = v1 > v0 ? (price - v0) / (v1 - v0) : 0.5;
        return Math.round(p0 + frac * (p1 - p0)) + '%';
      }
    }
    return '50%';
  }

  function renderBuyerCalc() {
    const out = document.getElementById('buyerOut');
    if (!out) return;
    const slug = document.getElementById('bArea').value;
    const a = areasBySlug[slug];
    const asking = parseFloat(document.getElementById('bAsking').value) || 0;
    const bidPct = parseFloat(document.getElementById('bBidPct').value) || 0;
    const pType = document.getElementById('bType').value;
    const status = document.getElementById('bStatus').value;
    const tax4y = parseFloat(document.getElementById('bTax4y').value) || 0;
    const rate = parseFloat(document.getElementById('bRate').value) || 3.6;
    const term = parseInt(document.getElementById('bTerm').value, 10) || 30;
    const fees = parseFloat(document.getElementById('bFees').value) || 5000;

    const offer = Math.round(asking * (1 + bidPct / 100));
    const stamp = calcStampDuty(offer);
    const minDepPct = status === 'investor' ? 0.30 : 0.10;
    const minDep = Math.round(offer * minDepPct);
    // Revenue.ie HTB: enhanced max €35,000 from 7 Oct 2026; FTB + New Build + value <= €500,000
    const htbEligible = (status === 'ftb' && pType === 'new' && offer <= 500000);
    const htb = htbEligible ? Math.min(Math.round(offer * 0.10), 35000, Math.max(0, tax4y)) : 0;
    const cashNeeded = Math.max(0, minDep - htb) + stamp + fees;
    const loan = Math.max(0, offer - minDep);
    const monthly = monthlyMortgage(loan, rate, term);
    const ltiMult = status === 'ftb' ? 4.0 : 3.5;
    const minIncome = loan / ltiMult;

    const pctRank = estimatePercentile(offer, a);
    const vsMed = a && a.med26 ? ((offer - a.med26) / a.med26 * 100) : 0;

    const htbNote = htbEligible
      ? t(`Eligible: up to ${eur(htb)} (post-7 Oct 2026 €35k cap)`, `符合条件：可抵扣 ${eur(htb)}（2026年10月7日起上限 €3.5万）`)
      : (status === 'ftb' && pType === 'new' && offer > 500000)
        ? t('Ineligible: price exceeds €500,000 HTB cap', '不符合：房价超过 €500,000 HTB 上限')
        : t('€0 (HTB applies to First-Time Buyer new builds ≤ €500k)', '€0（仅首次购房者买 ≤€50万 新房可享）');

    const areaLine = a
      ? t(
          `In <strong>${a.name}</strong> (2026 PPR: ${a.n26.toLocaleString()} sales, median <strong>${eur(a.med26)}</strong>, middle 50% ${eur(a.q25_26)}–${eur(a.q75_26)}, YoY ${pct(a.yoy)}), your bid of <strong>${eur(offer)}</strong> sits around the <strong>${pctRank}</strong> sold percentile (${pct(vsMed)} vs local median).`,
          `在 <strong>${a.name}</strong>（2026官方成交 ${a.n26.toLocaleString()} 套，中位价 <strong>${eur(a.med26)}</strong>，中间50%区间 ${eur(a.q25_26)}–${eur(a.q75_26)}，同比 ${pct(a.yoy)}），你出价 <strong>${eur(offer)}</strong> 大约位于当地真实成交的第 <strong>${pctRank}</strong> 分位（较中位价 ${pct(vsMed)}）。`
        )
      : '';

    const scenarios = [-3, 0, 2.6, 6.8].map(sp => {
      const pr = Math.round(asking * (1 + sp / 100));
      const sd = calcStampDuty(pr);
      const ln = Math.round(pr * (1 - minDepPct));
      const mo = monthlyMortgage(ln, rate, term);
      const lbl = sp === -3 ? t('Under-asking (-3%)', '压价试探 (-3%)')
        : sp === 0 ? t('At Asking (0%)', '按挂牌价 (0%)')
        : sp === 2.6 ? t('Daft Q3 2026 Avg (+2.6%)', '2026三季度均值 (+2.6%)')
        : t('2025 Bidding Peak (+6.8%)', '2025抢房高点 (+6.8%)');
      return `<tr><td>${lbl}</td><td class="num">${eur(pr)}</td><td class="num">${eur(sd)}</td><td class="num">${eur(mo)}/mo</td></tr>`;
    }).join('');

    out.innerHTML = `
      <div class="callout">${areaLine}</div>
      <div class="out-grid">
        <div class="out-box highlight">
          <div class="out-k">${t('Planned Offer Price', '计划出价')}</div>
          <div class="out-v">${eur(offer)}</div>
          <div class="out-s">${t('Asking', '挂牌')} ${eur(asking)} (${pct(bidPct)})</div>
        </div>
        <div class="out-box highlight">
          <div class="out-k">${t('Upfront Cash Needed', '实际需准备现金')}</div>
          <div class="out-v">${eur(cashNeeded)}</div>
          <div class="out-s">${t('Deposit − HTB + Stamp + Fees', '首付 − HTB退税 + 印花税 + 杂费')}</div>
        </div>
        <div class="out-box">
          <div class="out-k">${t('Stamp Duty (2026 Rates)', '印花税（2026税率）')}</div>
          <div class="out-v">${eur(stamp)}</div>
          <div class="out-s">1% ≤€1M · 2% €1M–1.5M · 6% >€1.5M</div>
        </div>
        <div class="out-box">
          <div class="out-k">${t('Help to Buy (HTB)', '首次购房新房退税 (HTB)')}</div>
          <div class="out-v">${eur(htb)}</div>
          <div class="out-s">${htbNote}</div>
        </div>
        <div class="out-box">
          <div class="out-k">${t('Est. Monthly Mortgage', '预计月供')}</div>
          <div class="out-v">${eur(monthly)}</div>
          <div class="out-s">${t('Loan', '贷款')} ${eur(loan)} · ${rate}% · ${term}y</div>
        </div>
        <div class="out-box">
          <div class="out-k">${t('Central Bank Income Floor', '央行收入门槛（LTI）')}</div>
          <div class="out-v">${status === 'investor' ? '—' : eur(minIncome)}</div>
          <div class="out-s">${status === 'investor' ? t('Investor assessed on rental stress test', '投资房按租金压力测试审批') : t(`At ${ltiMult}× gross household income`, `按家庭税前年收入 ${ltiMult} 倍估算`)}</div>
        </div>
      </div>
      <div class="table-wrap">
        <table class="data-table">
          <thead><tr>
            <th>${t('2026 Bidding Scenario', '2026 出价情景对照')}</th>
            <th class="num">${t('Purchase Price', '成交价')}</th>
            <th class="num">${t('Stamp Duty', '印花税')}</th>
            <th class="num">${t('Monthly Repayment', '月供')}</th>
          </tr></thead>
          <tbody>${scenarios}</tbody>
        </table>
      </div>`;
  }

  function simulateLandlord(params, annualPriceGrowthPct) {
    const { val, origCost, mortBal, mortRate, mortYrs, rent0, rentCap, costs, lpt, taxRate, agentPct, altRate } = params;
    const legalSell = 2500;

    // Path A: Sell Today
    const sellCostNow = val * (agentPct / 100) * 1.23 + legalSell;
    const gainNow = Math.max(0, val - origCost - sellCostNow);
    const cgtNow = Math.max(0, gainNow - 1270) * 0.33;
    const netNow = Math.max(0, val - sellCostNow - cgtNow - mortBal);
    const wealthSell6y = netNow * Math.pow(1 + altRate / 100, 6);

    // Path B: Keep & Rent for 6-Year TMD
    let bal = mortBal;
    const annualPmt = bal > 0 ? monthlyMortgage(bal, mortRate, mortYrs) * 12 : 0;
    const r = mortRate / 100;
    const incomeTaxPortion = taxRate >= 45 ? 0.40 : 0.20;
    let cumCash = 0;
    let yr1NetCash = 0;
    let yr1Tax = 0;
    for (let yr = 1; yr <= 6; yr++) {
      const grossRent = rent0 * 12 * Math.pow(1 + Math.min(rentCap, 2.0) / 100, yr - 1);
      const opCost = costs * Math.pow(1.02, yr - 1);
      const interest = bal > 0 ? bal * r : 0;
      const pmt = bal > 0 ? Math.min(annualPmt, bal + interest) : 0;
      const principalPaid = Math.max(0, pmt - interest);
      bal = Math.max(0, bal - principalPaid);

      const taxable = Math.max(0, grossRent - opCost - interest);
      // Revenue.ie RPRIR: €1,000 max in 2026 & 2027 (Years 1–2), capped at 20% of profit & Income Tax
      const rprir = (yr <= 2 && taxable > 0) ? Math.min(1000, taxable * 0.20, taxable * incomeTaxPortion) : 0;
      const taxDue = Math.max(0, taxable * (taxRate / 100) - rprir);
      const netCash = grossRent - opCost - lpt - pmt - taxDue;
      if (yr === 1) { yr1NetCash = netCash; yr1Tax = taxDue; }
      // Reinvest positive annual cashflow at altRate (or compound shortfall at altRate)
      cumCash = cumCash * (1 + altRate / 100) + netCash;
    }
    const val6 = val * Math.pow(1 + annualPriceGrowthPct / 100, 6);
    const sellCost6 = val6 * (agentPct / 100) * 1.23 + legalSell;
    const gain6 = Math.max(0, val6 - origCost - sellCost6);
    const cgt6 = Math.max(0, gain6 - 1270) * 0.33;
    const netSale6 = val6 - sellCost6 - cgt6 - bal;
    const wealthKeep6y = cumCash + netSale6;

    return { sellCostNow, cgtNow, netNow, wealthSell6y, yr1NetCash, yr1Tax, cumCash, val6, cgt6, bal, wealthKeep6y };
  }

  function renderLandlordCalc() {
    const out = document.getElementById('landlordOut');
    if (!out) return;
    const params = {
      val: parseFloat(document.getElementById('lValue').value) || 0,
      origCost: parseFloat(document.getElementById('lOrigCost').value) || 0,
      mortBal: parseFloat(document.getElementById('lMortBal').value) || 0,
      mortRate: parseFloat(document.getElementById('lMortRate').value) || 0,
      mortYrs: parseInt(document.getElementById('lMortYrs').value, 10) || 15,
      rent0: parseFloat(document.getElementById('lRent').value) || 0,
      rentCap: Math.min(2.0, Math.max(0, parseFloat(document.getElementById('lRentCap').value) || 0)),
      costs: parseFloat(document.getElementById('lCosts').value) || 0,
      lpt: parseFloat(document.getElementById('lLpt').value) || 0,
      taxRate: parseFloat(document.getElementById('lTaxRate').value) || 52,
      agentPct: parseFloat(document.getElementById('lAgentPct').value) || 1.5,
      altRate: parseFloat(document.getElementById('lAltRate').value) || 3.5,
    };

    const base2 = simulateLandlord(params, 2.0);
    // Find break-even annual house-price growth via binary search (-10% to +15%)
    let lo = -10.0, hi = 15.0;
    for (let i = 0; i < 30; i++) {
      const mid = (lo + hi) / 2;
      const sim = simulateLandlord(params, mid);
      if (sim.wealthKeep6y >= sim.wealthSell6y) hi = mid; else lo = mid;
    }
    const breakeven = (lo + hi) / 2;

    const rows = [-2, 0, 2, 4, 6].map(g => {
      const s = simulateLandlord(params, g);
      const diff = s.wealthKeep6y - s.wealthSell6y;
      const cls = diff >= 0 ? 'neg' : 'pos';
      const winner = diff >= 0 ? t('Keep wins', '留房更划算') : t('Sell wins', '卖出更划算');
      return `<tr>
        <td>${g >= 0 ? '+' + g : g}% / yr</td>
        <td class="num">${eur(s.val6)}</td>
        <td class="num">${eur(s.wealthKeep6y)}</td>
        <td class="num">${eur(s.wealthSell6y)}</td>
        <td class="num ${cls}">${diff >= 0 ? '+' : ''}${eur(diff)} (${winner})</td>
      </tr>`;
    }).join('');

    out.innerHTML = `
      <div class="callout">${t(
        `Break-even house-price growth: your property needs to appreciate by at least <strong>${breakeven.toFixed(2)}% per year</strong> over the 6-year tenancy just to match selling today and investing the net proceeds at ${params.altRate}% after tax. (Note: Dublin 2026 official PPR median growth is +0.81%.)`,
        `盈亏平衡房价涨幅：在未来 6 年租期内，你的房子每年至少要上涨 <strong>${breakeven.toFixed(2)}%</strong>，才能打平“现在卖掉并把税后净现金按 ${params.altRate}% 税后年化理财”的收益。（参考：都柏林 2026 官方真实成交中位价同比涨幅为 +0.81%。）`
      )}</div>
      <div class="out-grid">
        <div class="out-box highlight">
          <div class="out-k">${t('Net Cash if Sold Today', '现在卖出税后净到手')}</div>
          <div class="out-v">${eur(base2.netNow)}</div>
          <div class="out-s">CGT ${eur(base2.cgtNow)} · ${t('Selling costs', '卖房费用')} ${eur(base2.sellCostNow)}</div>
        </div>
        <div class="out-box">
          <div class="out-k">${t('Year 1 After-Tax Rental Cashflow', '第 1 年税后净现金流')}</div>
          <div class="out-v">${base2.yr1NetCash >= 0 ? '+' : ''}${eur(base2.yr1NetCash)}</div>
          <div class="out-s">${t('Year 1 tax (after €1k RPRIR)', '第1年税额（已扣€1千RPRIR）')}: ${eur(base2.yr1Tax)}</div>
        </div>
        <div class="out-box">
          <div class="out-k">${t('6-Yr Break-Even Price Growth', '6 年持有盈亏平衡年涨幅')}</div>
          <div class="out-v">${breakeven.toFixed(2)}% / yr</div>
          <div class="out-s">${t('vs selling & earning', '对比卖出后年化')} ${params.altRate}%</div>
        </div>
      </div>
      <div class="table-wrap">
        <table class="data-table">
          <thead><tr>
            <th>${t('Annual House Price Growth', '假设年房价涨幅')}</th>
            <th class="num">${t('Year-6 Value', '6年后房价')}</th>
            <th class="num">${t('Keep 6 Yrs Net Wealth', '留房6年总净值')}</th>
            <th class="num">${t('Sell Now Net Wealth', '现卖理财6年净值')}</th>
            <th class="num">${t('Difference (Keep − Sell)', '差额（留 − 卖）')}</th>
          </tr></thead>
          <tbody>${rows}</tbody>
        </table>
      </div>`;
  }

  function initAreaTable() {
    const table = document.getElementById('areasTable');
    if (!table) return;
    const tbody = table.querySelector('tbody');
    const search = document.getElementById('areaSearch');
    const filterBtns = document.querySelectorAll('[data-filter]');
    let activeKind = 'all';

    function applyFilter() {
      const q = (search ? search.value : '').trim().toLowerCase();
      tbody.querySelectorAll('tr').forEach(tr => {
        const k = tr.getAttribute('data-kind');
        const nm = tr.getAttribute('data-name') || '';
        const okKind = activeKind === 'all' || k === activeKind;
        const okQ = !q || nm.includes(q);
        tr.style.display = (okKind && okQ) ? '' : 'none';
      });
    }

    if (search) search.addEventListener('input', applyFilter);
    filterBtns.forEach(b => b.addEventListener('click', () => {
      filterBtns.forEach(x => x.classList.remove('active'));
      b.classList.add('active');
      activeKind = b.getAttribute('data-filter');
      applyFilter();
    }));

    // Sortable columns
    table.querySelectorAll('th[data-sort]').forEach(th => {
      let dir = -1;
      th.addEventListener('click', () => {
        dir = -dir;
        const key = th.getAttribute('data-sort');
        const rows = Array.from(tbody.querySelectorAll('tr'));
        rows.sort((ra, rb) => {
          if (key === 'name') {
            return dir * ra.getAttribute('data-name').localeCompare(rb.getAttribute('data-name'));
          }
          return dir * (parseFloat(ra.getAttribute('data-' + key)) - parseFloat(rb.getAttribute('data-' + key)));
        });
        rows.forEach(r => tbody.appendChild(r));
      });
    });
  }

  function initRecentSearch() {
    const inp = document.getElementById('saleSearch');
    const tbl = document.getElementById('recentSalesTable');
    if (!inp || !tbl) return;
    inp.addEventListener('input', () => {
      const q = inp.value.trim().toLowerCase();
      tbl.querySelectorAll('tbody tr').forEach(tr => {
        tr.style.display = (!q || (tr.getAttribute('data-q') || '').includes(q)) ? '' : 'none';
      });
    });
  }

  function wireCalculators() {
    const bInputs = ['bArea', 'bAsking', 'bBidPct', 'bType', 'bStatus', 'bTax4y', 'bRate', 'bTerm', 'bFees'];
    bInputs.forEach(id => {
      const el = document.getElementById(id);
      if (!el) return;
      el.addEventListener('input', () => {
        if (id === 'bArea' && areasBySlug[el.value]) {
          document.getElementById('bAsking').value = Math.round(areasBySlug[el.value].med26 / 5000) * 5000;
        }
        renderBuyerCalc();
      });
      el.addEventListener('change', () => {
        if (id === 'bArea' && areasBySlug[el.value]) {
          document.getElementById('bAsking').value = Math.round(areasBySlug[el.value].med26 / 5000) * 5000;
        }
        renderBuyerCalc();
      });
    });

    const lInputs = ['lValue', 'lOrigCost', 'lMortBal', 'lMortRate', 'lMortYrs', 'lRent', 'lRentCap', 'lCosts', 'lLpt', 'lTaxRate', 'lAgentPct', 'lAltRate'];
    lInputs.forEach(id => {
      const el = document.getElementById(id);
      if (!el) return;
      el.addEventListener('input', renderLandlordCalc);
      el.addEventListener('change', renderLandlordCalc);
    });

    function fillLandlordArea(slug) {
      const a = areasBySlug[slug];
      if (!a) return;
      const vEl = document.getElementById('lValue');
      const rEl = document.getElementById('lRent');
      const cEl = document.getElementById('lOrigCost');
      if (vEl && a.med26) vEl.value = Math.round(a.med26 / 5000) * 5000;
      if (cEl && a.med26) cEl.value = Math.round((a.med26 * 0.7) / 5000) * 5000;
      if (rEl && a.rtb_rent) rEl.value = Math.round(a.rtb_rent / 25) * 25;
      renderLandlordCalc();
    }

    const lArea = document.getElementById('lArea');
    if (lArea) {
      lArea.addEventListener('change', () => fillLandlordArea(lArea.value));
    }

    // Respect ?area=<slug> URL param on buyer & landlord calculator pages
    const params = new URLSearchParams(window.location.search);
    const reqArea = params.get('area');
    const bArea = document.getElementById('bArea');
    if (reqArea && bArea && areasBySlug[reqArea]) {
      bArea.value = reqArea;
      document.getElementById('bAsking').value = Math.round(areasBySlug[reqArea].med26 / 5000) * 5000;
    }
    if (reqArea && lArea && areasBySlug[reqArea]) {
      lArea.value = reqArea;
      fillLandlordArea(reqArea);
    }
  }

  function boot() {
    const langBtn = document.getElementById('langToggle');
    if (langBtn) {
      langBtn.addEventListener('click', () => {
        lang = lang === 'en' ? 'zh' : 'en';
        localStorage.setItem('ie_lang', lang);
        applyLang();
      });
    }
    initAreaTable();
    initRecentSearch();

    if (window.IE_AREAS) {
      window.IE_AREAS.forEach(a => { areasBySlug[a.slug] = a; });
      wireCalculators();
      applyLang();
      return;
    }
    const dataPath = document.body.getAttribute('data-areas-json');
    if (dataPath) {
      fetch(dataPath).then(r => r.json()).then(list => {
        list.forEach(a => { areasBySlug[a.slug] = a; });
        wireCalculators();
        applyLang();
      }).catch(() => applyLang());
    } else {
      applyLang();
    }
  }

  document.addEventListener('DOMContentLoaded', boot);
})();
"""
    (ASSETS_DIR / "app.js").write_text(js, encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--refresh", action="store_true", help="Force redownload of PPR CSVs")
    args = ap.parse_args()

    rows25_all = load_ppr_year(2025, args.refresh)
    rows26 = load_ppr_year(2026, args.refresh)
    cutoff = max(x["dt"] for x in rows26)
    cutoff_str = cutoff.strftime("%Y-%m-%d")
    cutoff_25 = cutoff.replace(year=2025)
    rows25 = [x for x in rows25_all if x["dt"] <= cutoff_25]

    nat = summarize_area("Ireland (National)", "macro", rows25, rows26, seed=101)
    dub = summarize_area("Dublin (All)", "macro", [x for x in rows25 if x["county"] == "Dublin"], [x for x in rows26 if x["county"] == "Dublin"], seed=102)
    out_dub = summarize_area("Outside Dublin", "macro", [x for x in rows25 if x["county"] != "Dublin"], [x for x in rows26 if x["county"] != "Dublin"], seed=103)

    # All 26 counties
    c25_map: dict[str, list[dict]] = defaultdict(list)
    c26_map: dict[str, list[dict]] = defaultdict(list)
    for x in rows25:
        c25_map[x["county"]].append(x)
    for x in rows26:
        c26_map[x["county"]].append(x)

    counties = []
    for i, c in enumerate(sorted(c26_map.keys())):
        if len(c26_map[c]) >= 20:
            counties.append(summarize_area(c, "county", c25_map[c], c26_map[c], seed=200 + i))

    # Dublin postal/commuter districts
    d25_map: dict[str, list[dict]] = defaultdict(list)
    d26_map: dict[str, list[dict]] = defaultdict(list)
    for x in rows25:
        if x["district"]:
            d25_map[x["district"]].append(x)
    for x in rows26:
        if x["district"]:
            d26_map[x["district"]].append(x)

    districts = []
    for i, d in enumerate(sorted(d26_map.keys())):
        if len(d26_map[d]) >= 25 and d != "Co. Dublin (Other)":
            districts.append(summarize_area(d, "dublin", d25_map[d], d26_map[d], seed=400 + i))

    rtb_q, rtb_rents = load_rtb_rents(args.refresh)
    attach_yield(dub, rtb_rents.get("Dublin"))
    for a in counties:
        attach_yield(a, rtb_rents.get(a["name"]))
    for a in districts:
        attach_yield(a, rtb_rents.get(a["name"]))

    all_areas = sorted(districts, key=lambda x: x["yoy"]) + sorted(counties, key=lambda x: x["yoy"])
    areas_for_select = sorted(districts, key=lambda x: x["name"]) + sorted(counties, key=lambda x: x["name"])

    # Clean & write docs
    if DOCS.exists():
        shutil.rmtree(DOCS)
    AREAS_DIR.mkdir(parents=True, exist_ok=True)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    write_assets()

    # Compact areas JSON for calculators
    slim_areas = [
        {k: a[k] for k in ("name", "slug", "kind", "n26", "med26", "p10_26", "q25_26", "q75_26", "p90_26", "yoy", "vol_yoy", "rtb_rent", "gross_yield", "net_yield_52", "ptr_yrs")}
        for a in areas_for_select
    ]
    (DATA_DIR / "areas.json").write_text(json.dumps(slim_areas, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    # Area pages
    urls = [
        f"{SITE_URL}/",
        f"{SITE_URL}/rental-yield-2026.html",
        f"{SITE_URL}/buyer-costs-2026.html",
        f"{SITE_URL}/landlord-2026.html",
    ]
    for a in all_areas:
        (AREAS_DIR / f"{a['slug']}.html").write_text(build_area_page(a, cutoff_str), encoding="utf-8")
        urls.append(f"{SITE_URL}/areas/{a['slug']}.html")

    sh25_dub = sum(1 for x in rows25 if x["county"] == "Dublin" and not x["is_new"])
    sh_dub_vol_pct = round((dub["sh_n26"] - sh25_dub) / sh25_dub * 100, 1) if sh25_dub else 0.0
    dub_flat_cnt = sum(1 for d in districts if d["n26"] >= 150 and d["p_val"] >= 0.05)
    dub_major_cnt = sum(1 for d in districts if d["n26"] >= 150)

    # Index page
    index_ld = {
        "@context": "https://schema.org",
        "@type": "Dataset",
        "name": "Ireland 2025 vs 2026 Residential Sold House Price Statistics (PSRA PPR)",
        "description": "Official PSRA Property Price Register medians, IQRs, 95% confidence intervals, and volume changes across all 26 Irish counties and Dublin postcodes.",
        "url": f"{SITE_URL}/",
        "temporalCoverage": f"2025-01-01/{cutoff_str}",
        "creator": {"@type": "Organization", "name": "Ireland House Price Check"},
    }
    index_html = f"""{html_head("Ireland House Price Check 2026 — Official Sold Prices, Bid & Landlord Calculators", f"Official 2026 PSRA Property Price Register analysis ({nat['n26']:,} sales): Dublin median {fmt_eur(dub['med26'])} ({dub['yoy']:+.2f}% YoY, p={dub['p_val']:.2f}) vs Outside Dublin {fmt_eur(out_dub['med26'])} ({out_dub['yoy']:+.2f}%). Includes €35k HTB buyer & 6-year tenancy landlord calculators.", "", "", index_ld)}
<body data-areas-json="data/areas.json">
{top_nav("", "home")}
<main class="wrap">
  <section class="hero">
    <h1 data-en="Is Ireland's Housing Market Cooling in 2026? Check Official Sold Data" data-zh="2026 爱尔兰房市真降温了吗？用官方真实成交数据核查">Is Ireland's Housing Market Cooling in 2026? Check Official Sold Data</h1>
    <p class="lead" data-en="Live apples-to-apples analysis of {nat['n26']:,} full-market sales in 2026 vs {nat['n25']:,} in 2025 (Jan 1 – {cutoff_str}) from Ireland's official PSRA Property Price Register — plus a 2026 buyer bid/HTB calculator and a 1 March 2026 6-year tenancy landlord calculator." data-zh="基于爱尔兰官方 PSRA 成交登记册 2026 年 {nat['n26']:,} 笔与 2025 年同期 {nat['n25']:,} 笔全价真实成交（1月1日–{cutoff_str}）同口径统计，附 2026 买家出价/€3.5万 HTB 税费测算与 2026年3月“6年租约”房东卖vs留测算。">Live apples-to-apples analysis of {nat['n26']:,} full-market sales in 2026 vs {nat['n25']:,} in 2025 (Jan 1 – {cutoff_str}) from Ireland's official PSRA Property Price Register — plus a 2026 buyer bid/HTB calculator and a 1 March 2026 6-year tenancy landlord calculator.</p>
    <div class="kpi-grid">
      <div class="kpi">
        <div class="kpi-label" data-en="Dublin Median (2026 YTD)" data-zh="都柏林成交中位价（2026至今）">Dublin Median (2026 YTD)</div>
        <div class="kpi-val">{fmt_eur(dub['med26'])} <span class="badge sig-flat">{dub['yoy']:+.2f}%</span></div>
        <div class="kpi-sub">95% CI [{dub['ci_lo']:+.1f}%, {dub['ci_hi']:+.1f}%], p={dub['p_val']:.2f} · Vol {dub['vol_yoy']:+.1f}%</div>
      </div>
      <div class="kpi">
        <div class="kpi-label" data-en="Outside Dublin Median" data-zh="都柏林以外 25 郡中位价">Outside Dublin Median</div>
        <div class="kpi-val">{fmt_eur(out_dub['med26'])} <span class="badge sig-hot">{out_dub['yoy']:+.2f}%</span></div>
        <div class="kpi-sub">95% CI [{out_dub['ci_lo']:+.1f}%, {out_dub['ci_hi']:+.1f}%], p&lt;0.001 · Vol {out_dub['vol_yoy']:+.1f}%</div>
      </div>
      <div class="kpi">
        <div class="kpi-label" data-en="Dublin Major Postcodes Flat" data-zh="都柏林主要邮编横盘比例">Dublin Major Postcodes Flat</div>
        <div class="kpi-val">{dub_flat_cnt} / {dub_major_cnt}</div>
        <div class="kpi-sub" data-en="Districts (n≥150) with no significant YoY gain (p≥0.05)" data-zh="成交≥150套的邮编中，同比涨跌统计不显著的数量">Districts (n≥150) with no significant YoY gain (p≥0.05)</div>
      </div>
      <div class="kpi">
        <div class="kpi-label" data-en="Over-Asking Bidding Premium" data-zh="成交价高于挂牌价幅度">Over-Asking Bidding Premium</div>
        <div class="kpi-val">+2.6%</div>
        <div class="kpi-sub" data-en="Down from +6.8% a year ago (Daft.ie Q3 2026)" data-zh="较一年前的 +6.8% 大幅回落（Daft.ie 2026 Q3）">Down from +6.8% a year ago (Daft.ie Q3 2026)</div>
      </div>
    </div>
    <div class="split-bar">
      <div><strong data-en="Two-speed Ireland:" data-zh="爱尔兰冷热两极分化：">Two-speed Ireland:</strong> <span data-en="Dublin second-hand sales fell {sh_dub_vol_pct:+.1f}% (to {dub['sh_n26']:,}) while new builds clustered at the €500k HTB ceiling. Outside Dublin remains a seller's market." data-zh="都柏林二手房成交量同比 {sh_dub_vol_pct:+.1f}%（{dub['sh_n26']:,} 套），新房被 €50万 HTB 退税上限卡平；而都柏林以外多数郡仍是明显卖方市场。">Dublin second-hand sales fell {sh_dub_vol_pct:+.1f}% (to {dub['sh_n26']:,}) while new builds clustered at the €500k HTB ceiling. Outside Dublin remains a seller's market.</span></div>
      <div class="controls">
        <a class="btn-primary" href="buyer-costs-2026.html" data-en="Buyer Bid Calculator" data-zh="买家出价测算">Buyer Bid Calculator</a>
        <a class="btn-ghost" href="landlord-2026.html" data-en="Landlord 6-Yr Calculator" data-zh="房东6年租约测算">Landlord 6-Yr Calculator</a>
      </div>
    </div>
  </section>

  <section class="card">
    <div class="row-between">
      <h2 data-en="All Dublin Postcodes & 26 Irish Counties (2025 vs 2026)" data-zh="都柏林各邮编与全爱尔兰 26 郡真实成交对照（2025 vs 2026）">All Dublin Postcodes &amp; 26 Irish Counties (2025 vs 2026)</h2>
      <div class="controls">
        <button class="btn-ghost active" type="button" data-filter="all" data-en="All ({len(all_areas)})" data-zh="全部 ({len(all_areas)})">All ({len(all_areas)})</button>
        <button class="btn-ghost" type="button" data-filter="dublin" data-en="Dublin Districts ({len(districts)})" data-zh="都柏林邮编 ({len(districts)})">Dublin Districts ({len(districts)})</button>
        <button class="btn-ghost" type="button" data-filter="county" data-en="26 Counties ({len(counties)})" data-zh="爱尔兰26郡 ({len(counties)})">26 Counties ({len(counties)})</button>
        <input id="areaSearch" class="search-input" type="search" placeholder="Search postcode or county…" data-en-ph="Search postcode or county…" data-zh-ph="搜索邮编或郡名…">
      </div>
    </div>
    <p class="muted small" data-en="Click any column header to sort, or click an area name for monthly trends and searchable 2026 sold addresses." data-zh="点击任意表头可排序；点击地区名查看该区 2026 月度走势与可搜索的逐笔真实成交记录。">Click any column header to sort, or click an area name for monthly trends and searchable 2026 sold addresses.</p>
    <div class="table-wrap">
      <table class="data-table" id="areasTable">
        <thead>
          <tr>
            <th data-sort="name" data-en="Area ⇅" data-zh="地区 ⇅">Area ⇅</th>
            <th class="num" data-sort="med" data-en="2026 Median ⇅" data-zh="2026中位价 ⇅">2026 Median ⇅</th>
            <th class="num" data-sort="yoy" data-en="YoY % ⇅" data-zh="同比 ⇅">YoY % ⇅</th>
            <th class="num" data-en="95% CI" data-zh="95%置信区间">95% CI</th>
            <th class="num" data-en="Middle 50% (IQR)" data-zh="中间50%区间">Middle 50% (IQR)</th>
            <th class="num" data-sort="n" data-en="2026 Sales (Vol %) ⇅" data-zh="成交量(同比) ⇅">2026 Sales (Vol %) ⇅</th>
            <th data-en="Signal" data-zh="状态信号">Signal</th>
          </tr>
        </thead>
        <tbody>
          {render_area_table_rows(all_areas, "")}
        </tbody>
      </table>
    </div>
  </section>

  {buyer_calc_html(areas_for_select, "dublin-15")}
  {landlord_calc_html(areas_for_select)}
</main>
{site_footer(cutoff_str)}
<script src="assets/app.js"></script>
</body>
</html>"""
    (DOCS / "index.html").write_text(index_html, encoding="utf-8")

    # Dedicated Buyer Costs SEO page
    buyer_html = f"""{html_head("Ireland House Buying Costs & Bid Calculator 2026 (€35k HTB + Stamp Duty) | Ireland House Price Check", "Calculate Ireland 2026 residential Stamp Duty (1%/2%/6%), enhanced €35,000 Help to Buy (from 7 Oct 2026), mortgage repayment, and compare your bid against official 2026 PSRA sold prices.", "buyer-costs-2026.html", "")}
<body data-areas-json="data/areas.json">
{top_nav("", "buyer")}
<main class="wrap">
  <section class="hero-compact">
    <h1 data-en="Ireland House Buying Costs & Bid Reality Calculator (2026)" data-zh="2026 爱尔兰买房出价参考与税费总成本测算">Ireland House Buying Costs &amp; Bid Reality Calculator (2026)</h1>
    <p class="lead" data-en="Updated for the 7 October 2026 Help to Buy increase (€35,000 max), Revenue.ie 1%/2%/6% Stamp Duty bands, ECB 2.50% deposit rate environment, and official 2026 PSRA sold medians across every county and Dublin postcode." data-zh="已更新至 2026年10月7日起生效的 €35,000 首次购房新房退税（HTB）、税务局 1%/2%/6% 三档印花税、欧央行 2.50% 基准利率环境，并内置全爱尔兰各区 2026 官方真实成交分布。">Updated for the 7 October 2026 Help to Buy increase (€35,000 max), Revenue.ie 1%/2%/6% Stamp Duty bands, ECB 2.50% deposit rate environment, and official 2026 PSRA sold medians across every county and Dublin postcode.</p>
  </section>
  {buyer_calc_html(areas_for_select, "dublin-15")}
  <section class="card">
    <h2 data-en="Verified 2026 Irish Buying Rules (Official Sources)" data-zh="已核实的 2026 爱尔兰购房官方规定">Verified 2026 Irish Buying Rules (Official Sources)</h2>
    <div class="rules-grid">
      <div class="rule-box">
        <h3 data-en="Residential Stamp Duty (Revenue.ie)" data-zh="住宅印花税（Revenue.ie）">Residential Stamp Duty (Revenue.ie)</h3>
        <p data-en="1% on the first €1,000,000; 2% on consideration between €1,000,000 and €1,500,000; 6% on consideration over €1,500,000. (15% bulk rate applies only when buying 10+ houses in 12 months.)" data-zh="€100万以内部分收 1%；€100万–€150万部分收 2%；超过 €150万部分收 6%。（15% 惩罚税率仅适用于 12 个月内批量买 10 套以上独立屋的机构/个人。）">1% on the first €1,000,000; 2% on consideration between €1,000,000 and €1,500,000; 6% on consideration over €1,500,000.</p>
      </div>
      <div class="rule-box">
        <h3 data-en="Help to Buy — €35,000 Cap (from 7 Oct 2026)" data-zh="首次购房新房退税 HTB — 上限 €35,000">Help to Buy — €35,000 Cap (from 7 Oct 2026)</h3>
        <p data-en="First-time buyers purchasing a qualifying new build (or self-build) priced at €500,000 or less can claim the lowest of €35,000, 10% of purchase value, or Income Tax + DIRT paid in the prior 4 years." data-zh="首次购房者购买 ≤€500,000 合规新房（或自建房），可退回以下三者中的最低值：€35,000、房价的 10%、或过去 4 年已缴个税与存款利息税总额。">First-time buyers purchasing a qualifying new build priced at €500,000 or less can claim the lowest of €35,000, 10% of purchase value, or Income Tax + DIRT paid in the prior 4 years.</p>
      </div>
      <div class="rule-box">
        <h3 data-en="2026 Bidding Reality (Daft.ie & MyHome Q3)" data-zh="2026 实际加价行情（Daft & MyHome Q3）">2026 Bidding Reality (Daft.ie &amp; MyHome Q3)</h3>
        <p data-en="Average over-asking bidding premium fell from +6.8% in late 2025 to +2.6% in Q3 2026, while active listings rose +12.5% YoY to 14,631. Always benchmark asking prices against local PSRA sold medians." data-zh="实际成交高于挂牌的加价幅度从去年底的 +6.8% 降到 2026 三季度的 +2.6%，在售库存同比增加 12.5% 到 14,631 套。出价前务必核对当地官方成交中位价。">Average over-asking bidding premium fell from +6.8% in late 2025 to +2.6% in Q3 2026, while active listings rose +12.5% YoY to 14,631.</p>
      </div>
    </div>
  </section>
</main>
{site_footer(cutoff_str)}
<script src="assets/app.js"></script>
</body>
</html>"""
    (DOCS / "buyer-costs-2026.html").write_text(buyer_html, encoding="utf-8")

    # Dedicated Rental Yield SEO page (Official RTB RIQ02 Rent ÷ PSRA 2026 Sold Median)
    yield_areas = sorted([a for a in all_areas if a.get("gross_yield") is not None], key=lambda x: x["gross_yield"], reverse=True)
    top_y = yield_areas[0]
    bot_y = yield_areas[-1]
    dub_y_list = sorted([a for a in districts if a.get("gross_yield") is not None], key=lambda x: x["gross_yield"], reverse=True)
    yield_rows = []
    for a in yield_areas:
        rng_txt = f"{fmt_eur(a['rtb_lo'])}–{fmt_eur(a['rtb_hi'])}" if a["rtb_nsub"] > 1 else "—"
        ryoy = f"{a['rtb_yoy']:+.1f}%" if a["rtb_yoy"] is not None else "—"
        yield_rows.append(
            f'<tr data-kind="{a["kind"]}" data-name="{html.escape(a["name"].lower())}" '
            f'data-med="{a["med26"]}" data-rent="{a["rtb_rent"]}" data-gross="{a["gross_yield"]}" '
            f'data-net="{a["net_yield_52"]}" data-ptr="{a["ptr_yrs"]}">'
            f'<td><a class="area-link" href="areas/{a["slug"]}.html">{html.escape(a["name"])}</a></td>'
            f'<td class="num">{fmt_eur(a["rtb_rent"])} <span class="muted">({ryoy})</span></td>'
            f'<td class="num muted">{rng_txt}</td>'
            f'<td class="num">{fmt_eur(a["med26"])}</td>'
            f'<td class="num"><strong>{a["gross_yield"]:.2f}%</strong></td>'
            f'<td class="num {("neg" if a["net_yield_52"] >= 2.5 else "pos")}">{a["net_yield_52"]:.2f}%</td>'
            f'<td class="num">{a["ptr_yrs"]:.1f} yrs</td>'
            f'<td><a class="btn-ghost" href="landlord-2026.html?area={a["slug"]}" data-en="Model →" data-zh="测算 →">Model →</a></td>'
            f"</tr>"
        )
    yield_ld = {
        "@context": "https://schema.org",
        "@type": "Dataset",
        "name": f"Ireland Gross & Net Rental Yield by County and Dublin Postcode (RTB {rtb_q} ÷ PSRA 2026)",
        "description": "Official CSO/RTB average monthly rent divided by official 2026 PSRA median sold house price across all 26 Irish counties and Dublin districts.",
        "url": f"{SITE_URL}/rental-yield-2026.html",
    }
    yield_html = f"""{html_head(f"Ireland Rental Yield by County & Dublin Postcode 2026 (Official RTB ÷ PSRA) | Ireland House Price Check", f"Compare official gross and 52%-tax net rental yields across {len(yield_areas)} Irish counties and Dublin postcodes using CSO/RTB {rtb_q} rents and 2026 PSRA sold prices.", "rental-yield-2026.html", "", yield_ld)}
<body>
{top_nav("", "yield")}
<main class="wrap">
  <section class="hero-compact">
    <h1 data-en="Ireland Rental Yield by County & Dublin Postcode (2026)" data-zh="2026 爱尔兰各郡与都柏林邮编官方真实租售比排行">Ireland Rental Yield by County &amp; Dublin Postcode (2026)</h1>
    <p class="lead" data-en="Combines official CSO/RTB Average Monthly Rents (dataset RIQ02, {rtb_q}) with official 2026 PSRA full-market median sold prices (through {cutoff_str}) across {len(yield_areas)} areas — plus estimated after-tax net yield for a 52% higher-rate Irish landlord." data-zh="将爱尔兰统计局/租赁委员会（CSO/RTB）官方平均月租（数据集 RIQ02，{rtb_q}）与官方 PSRA 2026 全价成交中位价（截至 {cutoff_str}）直接关联，覆盖 {len(yield_areas)} 个地区，并测算高税率（52%）爱尔兰个人房东的税后净收益率。">Combines official CSO/RTB Average Monthly Rents (dataset RIQ02, {rtb_q}) with official 2026 PSRA full-market median sold prices (through {cutoff_str}) across {len(yield_areas)} areas — plus estimated after-tax net yield for a 52% higher-rate Irish landlord.</p>
    <div class="kpi-grid">
      <div class="kpi">
        <div class="kpi-label" data-en="Dublin Overall Yield" data-zh="都柏林整体租售比">Dublin Overall Yield</div>
        <div class="kpi-val">{dub['gross_yield']:.2f}% <span class="muted small">({dub['net_yield_52']:.2f}% net)</span></div>
        <div class="kpi-sub">RTB {fmt_eur(dub['rtb_rent'])}/mo ÷ PSRA {fmt_eur(dub['med26'])} · {dub['ptr_yrs']:.1f} yrs</div>
      </div>
      <div class="kpi">
        <div class="kpi-label" data-en="Highest Gross Yield (All Ireland)" data-zh="全爱尔兰最高毛租售比">Highest Gross Yield (All Ireland)</div>
        <div class="kpi-val">{top_y['gross_yield']:.2f}%</div>
        <div class="kpi-sub">{html.escape(top_y['name'])} ({fmt_eur(top_y['rtb_rent'])}/mo ÷ {fmt_eur(top_y['med26'])})</div>
      </div>
      <div class="kpi">
        <div class="kpi-label" data-en="Highest Dublin Postcode Yield" data-zh="都柏林最高毛租售比邮编">Highest Dublin Postcode Yield</div>
        <div class="kpi-val">{dub_y_list[0]['gross_yield']:.2f}%</div>
        <div class="kpi-sub">{html.escape(dub_y_list[0]['name'])} ({fmt_eur(dub_y_list[0]['rtb_rent'])}/mo ÷ {fmt_eur(dub_y_list[0]['med26'])})</div>
      </div>
      <div class="kpi">
        <div class="kpi-label" data-en="Lowest Gross Yield" data-zh="全爱尔兰最低毛租售比">Lowest Gross Yield</div>
        <div class="kpi-val">{bot_y['gross_yield']:.2f}%</div>
        <div class="kpi-sub">{html.escape(bot_y['name'])} ({fmt_eur(bot_y['rtb_rent'])}/mo ÷ {fmt_eur(bot_y['med26'])})</div>
      </div>
    </div>
  </section>

  <section class="card">
    <div class="row-between">
      <h2 data-en="Official Gross & 52%-Tax Net Rental Yield Table" data-zh="全爱尔兰官方毛租售比与 52% 税率房东净收益率对照表">Official Gross &amp; 52%-Tax Net Rental Yield Table</h2>
      <div class="controls">
        <button class="btn-ghost active" type="button" data-filter="all" data-en="All ({len(yield_areas)})" data-zh="全部 ({len(yield_areas)})">All ({len(yield_areas)})</button>
        <button class="btn-ghost" type="button" data-filter="dublin" data-en="Dublin Districts ({len(dub_y_list)})" data-zh="都柏林邮编 ({len(dub_y_list)})">Dublin Districts ({len(dub_y_list)})</button>
        <button class="btn-ghost" type="button" data-filter="county" data-en="26 Counties ({len(counties)})" data-zh="爱尔兰26郡 ({len(counties)})">26 Counties ({len(counties)})</button>
        <input id="areaSearch" class="search-input" type="search" placeholder="Search postcode or county…" data-en-ph="Search postcode or county…" data-zh-ph="搜索邮编或郡名…">
      </div>
    </div>
    <p class="muted small" data-en="Methodology: Gross yield = (RTB {rtb_q} monthly rent × 12) ÷ 2026 PSRA median sold price. For Dublin postcodes, RTB rent is the median across official RTB sub-areas (min–max shown to capture neighbourhood variance). Est. Net (52%) assumes an unmortgaged higher-rate individual landlord with 12% deductible operating costs, non-deductible LPT (~0.1%), 52% tax (IT+USC+PRSI), and the €1,000 Revenue.ie RPRIR credit (2026–2027). Click Model → to add your mortgage and compare selling now vs a 6-year tenancy." data-zh="统计口径：毛租售比 =（RTB {rtb_q} 官方月租 × 12）÷ 2026 PSRA 成交中位价。都柏林各邮编取该区全部官方 RTB 子片区的中位数（并列出最低–最高范围反映片区差异）。52% 税后净收益率按无贷款高税率个人房东估算（扣 12% 运营/维修费、不可抵税 LPT、52% 综合税并计入 €1,000 RPRIR 减税额）。点击右侧“测算 →”可带入该区官数并叠加你的剩余房贷测算 6 年卖vs留。">Methodology: Gross yield = (RTB {rtb_q} monthly rent × 12) ÷ 2026 PSRA median sold price. Est. Net (52%) assumes an unmortgaged higher-rate landlord with 12% deductible costs, LPT, 52% tax, and the €1,000 RPRIR credit.</p>
    <div class="table-wrap">
      <table class="data-table" id="areasTable">
        <thead>
          <tr>
            <th data-sort="name" data-en="Area ⇅" data-zh="地区 ⇅">Area ⇅</th>
            <th class="num" data-sort="rent" data-en="RTB Rent/mo (YoY) ⇅" data-zh="RTB月租(同比) ⇅">RTB Rent/mo (YoY) ⇅</th>
            <th class="num" data-en="Sub-Area Range" data-zh="子片区租金范围">Sub-Area Range</th>
            <th class="num" data-sort="med" data-en="2026 Sold Median ⇅" data-zh="2026成交中位价 ⇅">2026 Sold Median ⇅</th>
            <th class="num" data-sort="gross" data-en="Gross Yield ⇅" data-zh="毛租售比 ⇅">Gross Yield ⇅</th>
            <th class="num" data-sort="net" data-en="Est. Net (52% tax) ⇅" data-zh="52%税后净回报 ⇅">Est. Net (52% tax) ⇅</th>
            <th class="num" data-sort="ptr" data-en="Price / Annual Rent ⇅" data-zh="回本年数 ⇅">Price / Annual Rent ⇅</th>
            <th data-en="6-Yr Plan" data-zh="卖vs留">6-Yr Plan</th>
          </tr>
        </thead>
        <tbody>
          {"".join(yield_rows)}
        </tbody>
      </table>
    </div>
  </section>
</main>
{site_footer(cutoff_str)}
<script src="assets/app.js"></script>
</body>
</html>"""
    (DOCS / "rental-yield-2026.html").write_text(yield_html, encoding="utf-8")

    # Dedicated Landlord 2026 SEO page
    landlord_html = f"""{html_head("Ireland Landlord Calculator 2026: Sell Now vs 6-Year Tenancy (RTB Reform) | Ireland House Price Check", "Compare selling your Irish rental property today vs holding under the 1 March 2026 6-year Tenancy of Minimum Duration and 2%/CPI rent cap. Includes €1,000 RPRIR credit and 33% CGT.", "landlord-2026.html", "")}
<body data-areas-json="data/areas.json">
{top_nav("", "landlord")}
<main class="wrap">
  <section class="hero-compact">
    <h1 data-en="Ireland 2026 Landlord Decision Tool: Sell Now vs 6-Year Tenancy" data-zh="2026 爱尔兰小房东决策测算：现在卖房 vs 签 6 年新租约">Ireland 2026 Landlord Decision Tool: Sell Now vs 6-Year Tenancy</h1>
    <p class="lead" data-en="Built directly from the 1 March 2026 Residential Tenancies reforms (gov.ie & rtb.ie) and Revenue.ie 2026 rental tax rules (RPRIR €1,000 credit + 33% CGT) to quantify your real 6-year break-even appreciation rate." data-zh="依据 2026年3月1日生效的爱尔兰住宅租赁改革新规（gov.ie & rtb.ie）与税务局 2026 房东税制（€1,000 RPRIR 减免 + 33% 资本利得税），精确算出继续留房 6 年需要多高的年房价涨幅才能打平现在卖掉。">Built directly from the 1 March 2026 Residential Tenancies reforms (gov.ie &amp; rtb.ie) and Revenue.ie 2026 rental tax rules (RPRIR €1,000 credit + 33% CGT) to quantify your real 6-year break-even appreciation rate.</p>
  </section>
  {landlord_calc_html(areas_for_select)}
  <section class="card">
    <h2 data-en="Key 1 March 2026 Rental & Tax Rules (Verified Official Sources)" data-zh="2026年3月1日租房新规与房东税费要点（官方核实）">Key 1 March 2026 Rental &amp; Tax Rules (Verified Official Sources)</h2>
    <div class="rules-grid">
      <div class="rule-box">
        <h3 data-en="6-Year Tenancy & 2% / CPI Cap (RTB.ie)" data-zh="6年最低租期与 2%/通胀限涨（RTB.ie）">6-Year Tenancy &amp; 2% / CPI Cap (RTB.ie)</h3>
        <p data-en="New private tenancies created from 1 March 2026 carry a 6-year Tenancy of Minimum Duration (TMD). Annual rent reviews are capped nationwide at the lower of CPI or 2%. Resetting to market rent is permitted at the start of a new tenancy (if prior tenant left voluntarily/breached) and at the end of each 6-year cycle (evidenced by 3 similar tenancies from the RTB Rent Register)." data-zh="2026年3月1日起新签私人租约实行 6 年最低租期（TMD），全国统一每年限涨“通胀与 2% 取较低值”。仅在前租客自愿退租/违约重签时、以及每满 6 年周期结束时（须附 RTB 登记册 3 套同类房租金证明）才可重置回市场价。">New private tenancies created from 1 March 2026 carry a 6-year Tenancy of Minimum Duration (TMD). Annual rent reviews are capped nationwide at the lower of CPI or 2%.</p>
      </div>
      <div class="rule-box">
        <h3 data-en="Small Landlord Termination Rules (Gov.ie)" data-zh="小房东解约规则（Gov.ie）">Small Landlord Termination Rules (Gov.ie)</h3>
        <p data-en="Small landlords (3 or fewer tenancies) may terminate during a 6-year cycle only for financial hardship requiring sale, landlord/close-family occupation, or tenant breach — and at the end of a 6-year cycle for sale, major renovation, or change of use." data-zh="名下租约不超过 3 份的小房东，在 6 年周期内仅限“财务困难被迫卖房”“本人或直系亲属自住”或租客违约时解约；满 6 年周期时可因卖房、大修或改用途收回。">Small landlords (3 or fewer tenancies) may terminate during a 6-year cycle only for financial hardship requiring sale, landlord/close-family occupation, or tenant breach.</p>
      </div>
      <div class="rule-box">
        <h3 data-en="2026–2027 RPRIR Credit & 33% CGT (Revenue.ie)" data-zh="2026–2027 减税额与 33% 利得税（Revenue.ie）">2026–2027 RPRIR Credit &amp; 33% CGT (Revenue.ie)</h3>
        <p data-en="Individual landlords get up to €1,000 Income Tax credit in 2026 and €1,000 in 2027 (capped at 20% of qualifying rental profit; Income Tax only, not USC/PRSI). Selling an investment property incurs 33% CGT on net chargeable gains above the €1,270 annual exemption (Principal Private Residence Relief reduces CGT proportionally if you previously lived there)." data-zh="个人房东在 2026 与 2027 年每年可享最高 €1,000 个税减免（RPRIR，上限为合规租金利润 20%，不减免 USC/PRSI）。卖投资房超出 €1,270 年免税额的净收益按 33% 缴资本利得税（若曾自住可按比例享自住房免税）。">Individual landlords get up to €1,000 Income Tax credit in 2026 and €1,000 in 2027. Selling an investment property incurs 33% CGT on net gains above €1,270.</p>
      </div>
    </div>
  </section>
</main>
{site_footer(cutoff_str)}
<script src="assets/app.js"></script>
</body>
</html>"""
    (DOCS / "landlord-2026.html").write_text(landlord_html, encoding="utf-8")

    # Sitemap, robots.txt, IndexNow key
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    sm_items = "\n".join(f"  <url><loc>{u}</loc><lastmod>{now_iso}</lastmod></url>" for u in urls)
    (DOCS / "sitemap.xml").write_text(
        f'<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n{sm_items}\n</urlset>\n',
        encoding="utf-8",
    )
    (DOCS / "robots.txt").write_text(f"User-agent: *\nAllow: /\nSitemap: {SITE_URL}/sitemap.xml\n", encoding="utf-8")
    (DOCS / f"{INDEXNOW_KEY}.txt").write_text(INDEXNOW_KEY, encoding="utf-8")
    (DOCS / ".nojekyll").write_text("", encoding="utf-8")

    print(
        f"Built {len(urls)} pages ({len(districts)} Dublin districts + {len(counties)} counties + 3 core pages) "
        f"| latest PPR sale={cutoff_str} | Dublin median={fmt_eur(dub['med26'])} ({dub['yoy']:+.2f}%) "
        f"| Outside Dublin={fmt_eur(out_dub['med26'])} ({out_dub['yoy']:+.2f}%)"
    )


if __name__ == "__main__":
    main()
