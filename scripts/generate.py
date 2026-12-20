#!/usr/bin/env python3
"""Generate the profile card + contribution graph SVGs.

Outputs (repo root): light_mode.svg, dark_mode.svg, graph_light.svg, graph_dark.svg
Also bumps the ?v= cache-buster in README.md so GitHub refreshes the images.

Usage:
    python scripts/generate.py           # live data (set GITHUB_TOKEN for best results)
    python scripts/generate.py --demo    # fake data, no network (for testing the look)
"""
import calendar
import datetime as dt
import json
import os
import random
import re
import sys
import time
from html import escape
from pathlib import Path

from PIL import Image, ImageFilter, ImageOps

ROOT = Path(__file__).resolve().parent.parent
CFG = json.loads((ROOT / "profile.json").read_text(encoding="utf-8"))
USER = os.environ.get("GH_USER") or CFG["github"]
TOKEN = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
DEMO = "--demo" in sys.argv
NBSP = "\u00a0"
FONT = "'JetBrains Mono','Fira Code','DejaVu Sans Mono',Consolas,Menlo,monospace"

# Catppuccin Mocha (dark) / Latte (light)
THEMES = {
    "dark": dict(
        bg="#1e1e2e", art="#b4befe", head="#89b4fa", key="#cdd6f4", dot="#6c7086",
        val="#89b4fa", rule="#585b70", title="#cba6f7", text="#cdd6f4", sub="#a6adc8",
        bar="#cba6f7", axis="#6c7086", grid="#313244",
        swatch=["#45475a", "#f38ba8", "#a6e3a1", "#f9e2af", "#89b4fa", "#cba6f7", "#94e2d5", "#bac2de"],
    ),
    "light": dict(
        bg="#eff1f5", art="#5c5f77", head="#1e66f5", key="#4c4f69", dot="#9ca0b0",
        val="#1e66f5", rule="#bcc0cc", title="#8839ef", text="#4c4f69", sub="#6c6f85",
        bar="#8839ef", axis="#8c8fa1", grid="#ccd0da",
        swatch=["#acb0be", "#d20f39", "#40a02b", "#df8e1d", "#1e66f5", "#8839ef", "#179299", "#5c5f77"],
    ),
}

# --------------------------------------------------------------------------- data
def api(path, **kw):
    import requests
    h = {"Accept": "application/vnd.github+json", "User-Agent": "profile-readme"}
    if TOKEN:
        h["Authorization"] = f"Bearer {TOKEN}"
    r = requests.get(f"https://api.github.com{path}", headers=h, timeout=30, **kw)
    r.raise_for_status()
    return r.json()


def graphql(query, variables):
    import requests
    r = requests.post(
        "https://api.github.com/graphql",
        json={"query": query, "variables": variables},
        headers={"Authorization": f"Bearer {TOKEN}", "User-Agent": "profile-readme"},
        timeout=30,
    )
    r.raise_for_status()
    data = r.json()
    if "errors" in data:
        raise RuntimeError(data["errors"])
    return data["data"]


def fetch_stats():
    s = dict(repos=None, contributed=None, stars=None, commits=None, followers=None, created=None)
    if DEMO:
        return dict(repos=24, contributed=3, stars=12, commits=1450, followers=9,
                    created=dt.datetime(2021, 8, 1, tzinfo=dt.timezone.utc))
    try:
        u = api(f"/users/{USER}")
        s["repos"] = u["public_repos"]
        s["followers"] = u["followers"]
        s["created"] = dt.datetime.fromisoformat(u["created_at"].replace("Z", "+00:00"))
    except Exception as e:
        print("user fetch failed:", e)
    try:
        page, stars = 1, 0
        while True:
            repos = api(f"/users/{USER}/repos", params={"per_page": 100, "page": page, "type": "owner"})
            stars += sum(r["stargazers_count"] for r in repos)
            if len(repos) < 100:
                break
            page += 1
        s["stars"] = stars
    except Exception as e:
        print("stars fetch failed:", e)
    try:
        s["commits"] = api("/search/commits", params={"q": f"author:{USER}", "per_page": 1})["total_count"]
    except Exception as e:
        print("commit count failed:", e)
    if TOKEN:
        try:
            d = graphql(
                "query($l:String!){user(login:$l){repositoriesContributedTo(first:1,"
                "contributionTypes:[COMMIT,PULL_REQUEST,ISSUE,REPOSITORY],includeUserRepositories:false)"
                "{totalCount}}}", {"l": USER})
            s["contributed"] = d["user"]["repositoriesContributedTo"]["totalCount"]
        except Exception as e:
            print("contributed-to failed:", e)
    return s


def fetch_contribs():
    """Return {date: count} for roughly the last year."""
    today = dt.datetime.now(dt.timezone.utc).date()
    if DEMO:
        rnd = random.Random(7)
        out = {}
        for i in range(370):
            d = today - dt.timedelta(days=i)
            out[d] = 0 if rnd.random() < 0.45 else int(rnd.random() ** 2.2 * 140)
        return out
    if TOKEN:
        try:
            frm = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=364)
            d = graphql(
                "query($l:String!,$f:DateTime!,$t:DateTime!){user(login:$l){contributionsCollection"
                "(from:$f,to:$t){contributionCalendar{weeks{contributionDays{date contributionCount}}}}}}",
                {"l": USER, "f": frm.isoformat(), "t": dt.datetime.now(dt.timezone.utc).isoformat()})
            out = {}
            for w in d["user"]["contributionsCollection"]["contributionCalendar"]["weeks"]:
                for day in w["contributionDays"]:
                    out[dt.date.fromisoformat(day["date"])] = day["contributionCount"]
            return out
        except Exception as e:
            print("graphql contributions failed, falling back to scrape:", e)
    import requests
    html_text = requests.get(f"https://github.com/users/{USER}/contributions",
                             headers={"User-Agent": "profile-readme"}, timeout=30).text
    ids = {m.group(2): m.group(1) for m in re.finditer(
        r'data-date="(\d{4}-\d{2}-\d{2})"[^>]*?id="(contribution-day-component-\d+-\d+)"', html_text)}
    ids.update({m.group(1): m.group(2) for m in re.finditer(
        r'id="(contribution-day-component-\d+-\d+)"[^>]*?data-date="(\d{4}-\d{2}-\d{2})"', html_text)})
    out = {}
    for m in re.finditer(r'<tool-tip[^>]*for="(contribution-day-component-\d+-\d+)"[^>]*>([^<]*)</tool-tip>', html_text):
        date = ids.get(m.group(1))
        if not date:
            continue
        n = re.match(r"(\d+) contribution", m.group(2).strip())
        out[dt.date.fromisoformat(date)] = int(n.group(1)) if n else 0
    return out


# --------------------------------------------------------------------------- ASCII art
def ascii_art(path, cols=64, invert=False):
    """Return list of strings. invert=False: bright pixel -> dense char (for dark bg)."""
    import numpy as np
    im = Image.open(path).convert("L")
    cw, ch = 5.42, 10.0  # char cell at font-size 9
    rows = max(1, round(cols * (im.height / im.width) * (cw / ch)))
    im = ImageOps.equalize(im)
    im = im.filter(ImageFilter.UnsharpMask(radius=3, percent=250, threshold=1))
    im = im.resize((cols, rows), Image.LANCZOS)
    p = np.asarray(im, dtype=float) / 255.0
    if invert:
        p = 1.0 - p
    p = np.clip((p - 0.22) / 0.78, 0, 1) ** 1.35
    ramp = " .'`^,:;-~=+*?#%&@"
    return ["".join(ramp[min(len(ramp) - 1, int(v * len(ramp)))] for v in row).rstrip() for row in p]


# --------------------------------------------------------------------------- card
def _hex(c):
    c = c.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def avatar_data_uri(theme, w_px, h_px, mode="dither", scale=3):
    """Avatar cropped to w:h. mode: "dither" | "ascii" (ascii-art png recolored to the card) | "image"."""
    import base64, io
    import numpy as np
    src = Image.open(ROOT / CFG["avatar"]).convert("RGB")
    l, tp, r, bt = CFG.get("avatar_trim", [0, 0, 0, 0])          # fractions to cut off each side
    src = src.crop((round(l * src.width), round(tp * src.height),
                    round(src.width * (1 - r)), round(src.height * (1 - bt))))
    ch = round(src.width * h_px / w_px)
    if ch > src.height:
        cw_ = round(src.height * w_px / h_px)
        src = src.crop(((src.width - cw_) // 2, 0, (src.width + cw_) // 2, src.height))
    else:
        top = round(CFG.get("avatar_top", 0.1) * (src.height - ch))   # 0 = keep top, 1 = keep bottom
        src = src.crop((0, top, src.width, top + ch))
    t = THEMES[theme]
    buf = io.BytesIO()

    if mode == "image":
        src.resize((w_px * 2, h_px * 2), Image.LANCZOS).save(buf, "PNG", optimize=True)
        return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()

    if mode == "ascii":
        # treat the ascii-art png as an ink mask: card background -> accent color
        g = np.asarray(src.resize((w_px * 2, h_px * 2), Image.LANCZOS), dtype=float).max(axis=2)
        lo_v, hi_v = np.percentile(g, 40), np.percentile(g, 99.7)
        m = np.clip((g - lo_v) / max(hi_v - lo_v, 1), 0, 1)[..., None]
        bg, ink = np.array(_hex(t["bg"])), np.array(_hex(t["title"]))
        out = (bg + (ink - bg) * m).round().astype("uint8")
        im = Image.fromarray(out).quantize(colors=64, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
        im.save(buf, "PNG", optimize=True)
        return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()

    nw, nh = w_px // scale, h_px // scale
    g = ImageOps.autocontrast(src.convert("L").resize((nw, nh), Image.LANCZOS), cutoff=1)
    v = np.asarray(g, dtype=float) / 255.0
    v = v ** (0.8 if theme == "dark" else 1.2)
    if theme == "light":
        v = 1.0 - v
    bm = np.array([[0]])
    for _ in range(3):
        bm = np.block([[4 * bm, 4 * bm + 2], [4 * bm + 3, 4 * bm + 1]])
    thr = np.tile((bm + 0.5) / 64.0, (nh // 8 + 1, nw // 8 + 1))[:nh, :nw]
    L = 5
    idx = np.clip(np.floor(v * (L - 1) + thr), 0, L - 1).astype(int)
    lo, hi = _hex(t["bg"]), _hex(t["art"] if theme == "dark" else t["text"])
    pal = [tuple(round(lo[k] + (hi[k] - lo[k]) * (i / (L - 1)) ** 1.1) for k in range(3)) for i in range(L)]
    out = np.zeros((nh, nw, 3), dtype="uint8")
    for i, col in enumerate(pal):
        out[idx == i] = col
    Image.fromarray(out).resize((nw * scale, nh * scale), Image.NEAREST).save(buf, "PNG", optimize=True)
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def uptime(created):
    if not created:
        return "-"
    now = dt.datetime.now(dt.timezone.utc)
    months = (now.year - created.year) * 12 + now.month - created.month
    if now.day < created.day:
        months -= 1
    y, m = divmod(months, 12)
    anchor_year, anchor_month = created.year + (created.month - 1 + months) // 12, (created.month - 1 + months) % 12 + 1
    days = (now.date() - dt.date(anchor_year, anchor_month, min(created.day, calendar.monthrange(anchor_year, anchor_month)[1]))).days
    parts = []
    if y: parts.append(f"{y} year{'s' if y != 1 else ''}")
    if m: parts.append(f"{m} month{'s' if m != 1 else ''}")
    parts.append(f"{days} day{'s' if days != 1 else ''}")
    return ", ".join(parts)


def build_card(theme, stats):
    t = THEMES[theme]
    W = 58  # info column width in chars
    fs, cw_info, lh = 12, 12 * 0.602, 16
    style = CFG.get("avatar_style", "dither")  # "dither", "image" or "none"
    IMG_W, IMG_H = 300, 300
    art_w = IMG_W if style != "none" else 0
    art_h = IMG_H if style != "none" else 0

    rows = []  # list of list[(text, colorkey)]

    def kv(label, val, width=W):
        left = f". {label}:"
        dots = max(2, width - len(left) - len(val) - 2)
        return [(left, "key"), (" " + "." * dots + " ", "dot"), (val, "val")]

    def section(title):
        pre = f"- {title} "
        return [(pre, "key"), (" " * (W - len(pre)), "rule")]

    head = f"{CFG['name']}@{CFG['host']} "
    rows.append([(head, "head"), (" " * (W - len(head)), "rule")])
    items = list(CFG["about"]) + [["GitHub", USER]]
    if CFG.get("show_uptime", True) and stats.get("created"):
        items.insert(1, ["Uptime", uptime(stats["created"])])
    for k, v in items:
        rows.append(kv(k, v))
    contact = [(k, v) for k, v in CFG.get("contact", []) if v]
    if contact:
        rows.append(section("Contact"))
        for k, v in contact:
            rows.append(kv(k, v))
    rows.append(section("GitHub Stats"))
    f = lambda v: "-" if v is None else f"{v:,}"
    stat_rows = [
        ("Repos", f"{f(stats['repos'])} {{Contributed: {f(stats['contributed'])}}}", "Stars", f(stats["stars"])),
        ("Commits", f(stats["commits"]), "Followers", f(stats["followers"])),
    ]
    seg1_min = max(len(f". {l1}:") + len(str(v1)) + 3 for l1, v1, _, _ in stat_rows)
    seg2_min = max(len(f"{l2}:") + len(str(v2)) + 3 for _, _, l2, v2 in stat_rows)
    pipe = seg1_min + max(0, (W - 3 - seg1_min - seg2_min) // 2)  # shared separator column

    def pair(l1, v1, l2, v2):
        a, b = f". {l1}:", f"{l2}:"
        v1, v2 = str(v1), str(v2)
        d1 = max(1, pipe - len(a) - len(v1) - 2)
        d2 = max(1, W - pipe - 3 - len(b) - len(v2) - 2)
        return [(a, "key"), (" " + "." * d1 + " ", "dot"), (v1, "val"), (" | ", "dot"),
                (b, "key"), (" " + "." * d2 + " ", "dot"), (v2, "val")]

    for l1, v1, l2, v2 in stat_rows:
        rows.append(pair(l1, v1, l2, v2))
    rows.append(None)  # swatches

    pad = 46
    info_h = len(rows) * lh
    inner_h = max(info_h, art_h)
    height = int(inner_h + pad * 2)
    gap = 54 if style != "none" else 0
    info_x = pad + art_w + gap
    width = int(info_x + W * cw_info + pad)

    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" '
           f'role="img" aria-label="{escape(CFG["name"])} profile card">',
           f'<rect width="{width}" height="{height}" rx="18" fill="{t["bg"]}"/>']

    # avatar picture
    if style != "none":
        gx, ay = pad, pad + (inner_h - art_h) / 2
        svg.append(f'<defs><clipPath id="av"><rect x="{gx}" y="{ay:.1f}" width="{IMG_W}" height="{IMG_H}" rx="22"/></clipPath></defs>')
        svg.append(f'<image x="{gx}" y="{ay:.1f}" width="{IMG_W}" height="{IMG_H}" preserveAspectRatio="none" '
                   f'{"style=" + chr(34) + "image-rendering:pixelated" + chr(34) if style == "dither" else ""} clip-path="url(#av)" '
                   f'href="{avatar_data_uri(theme, IMG_W, IMG_H, style)}"/>')

    # info
    iy = pad + (inner_h - info_h) / 2 + fs
    for i, row in enumerate(rows):
        y = iy + i * lh
        if row is None:
            sw = t["swatch"]
            for j, c in enumerate(sw):
                svg.append(f'<rect x="{info_x + j * 23}" y="{y - 6:.1f}" width="23" height="14" fill="{c}"/>')
            continue
        svg.append(f'<text x="{info_x}" y="{y:.1f}" font-family="{FONT}" font-size="{fs}" xml:space="preserve">')
        off, lines = 0, []
        for text, ck in row:
            if ck == "rule":
                lines.append((off, len(text)))
                text = NBSP * len(text)
            svg.append(f'<tspan fill="{t[ck if ck != "rule" else "dot"]}">{escape(text.replace(" ", NBSP))}</tspan>')
            off += len(text)
        svg.append("</text>")
        for o, n in lines:
            lx = info_x + (o + 0.3) * cw_info
            svg.append(f'<line x1="{lx:.1f}" x2="{lx + (n - 0.6) * cw_info:.1f}" y1="{y - 4.5:.1f}" y2="{y - 4.5:.1f}" '
                       f'stroke="{t["rule"]}" stroke-width="1"/>')
    svg.append("</svg>")
    return re.sub(r"\n(?=<tspan|</text>)", "", "\n".join(svg))


# --------------------------------------------------------------------------- graph
PIXEL_ARROW = (
    "...###...",
    "...###...",
    "...###...",
    "...###...",
    "#########",
    ".#######.",
    "..#####..",
    "...###...",
    "....#....",
)


def pixel_arrow(cx, y, cell=2, color="#fff"):
    """8-bit down arrow centred on cx, starting at y."""
    w = len(PIXEL_ARROW[0])
    return "".join(
        f'<rect x="{cx + (c - w / 2) * cell:.1f}" y="{y + r * cell:.1f}" width="{cell}" height="{cell}" fill="{color}"/>'
        for r, row in enumerate(PIXEL_ARROW) for c, ch in enumerate(row) if ch == "#")


def nice_top(m):
    for step in (5, 10, 20, 25, 50, 100, 200, 250, 500, 1000, 2000, 5000):
        top = -(-max(m, 1) // step) * step
        if top / step <= 4 or step == 5000:
            if top >= m:
                return top
    return m


def build_graph(theme, contribs):
    t = THEMES[theme]
    today = dt.datetime.now(dt.timezone.utc).date()
    dim = calendar.monthrange(today.year, today.month)[1]
    days = [dt.date(today.year, today.month, d) for d in range(1, dim + 1)]
    counts = [contribs.get(d, 0) if d <= today else None for d in days]
    past = [c for c in counts if c is not None]
    total = sum(past)
    best = max(past) if past else 0
    best_day = days[counts.index(best)] if best else None
    avg = total / today.day
    active = sum(1 for c in past if c > 0)
    # streak (today may still be empty)
    streak, d = 0, today
    if contribs.get(d, 0) == 0:
        d -= dt.timedelta(days=1)
    while contribs.get(d, 0) > 0:
        streak += 1
        d -= dt.timedelta(days=1)

    W, H = 980, 380
    M = 30  # shared left/right content margin
    x0, x1, base, ph = 62, W - M, 322, 168
    top = nice_top(best)
    slot = (x1 - x0) / dim
    bw = slot * 0.7

    s = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img" '
         f'aria-label="Daily GitHub contributions for the current month">',
         f'<defs><pattern id="dots" width="3" height="3" patternUnits="userSpaceOnUse">'
         f'<rect width="1.5" height="1.5" fill="{t["bar"]}"/></pattern>'
         f'<pattern id="vdots" width="3" height="3" patternUnits="userSpaceOnUse">'
         f'<rect width="1.3" height="1.3" fill="{t["sub"]}"/></pattern></defs>',
         f'<rect width="{W}" height="{H}" rx="18" fill="{t["bg"]}"/>',
         f'<text x="30" y="44" font-family="{FONT}" font-size="17" font-weight="700" fill="{t["title"]}">Contribution Graph</text>',
         f'<text x="{W - 30}" y="42" text-anchor="end" font-family="{FONT}" font-size="12" fill="{t["sub"]}">'
         f'daily · {today.strftime("%B %Y")}</text>']

    stats = [
        (f"{total:,}", "This Month"),
        (f"{best:,}", f"Best Day ({best_day.strftime('%b') + ' ' + str(best_day.day) if best_day else '-'})"),
        (f"{avg:.1f}", "Daily Average"),
        (f"{active}", "Active Days"),
        (f"{streak}d", "Current Streak"),
    ]
    for i, (v, l) in enumerate(stats):
        x = M + i * 174
        s.append(f'<rect x="{x}" y="66" width="5" height="40" fill="url(#vdots)"/>')
        s.append(f'<text x="{x + 16}" y="92" font-family="{FONT}" font-size="27" fill="{t["text"]}">{escape(v)}</text>')
        s.append(f'<text x="{x + 16}" y="109" font-family="{FONT}" font-size="12" fill="{t["sub"]}">{escape(l)}</text>')

    # y axis
    for val in (0, top / 2, top):
        y = base - ph * (val / top if top else 0)
        label = f"{val:.0f}"
        s.append(f'<text x="{M}" y="{y + 4:.1f}" text-anchor="start" font-family="{FONT}" font-size="11" fill="{t["axis"]}">{label}</text>')
        if val:
            s.append(f'<line x1="{x0 - 4}" x2="{x1}" y1="{y:.1f}" y2="{y:.1f}" stroke="{t["grid"]}" stroke-dasharray="2 4"/>')
    s.append(f'<line x1="{x0 - 4}" x2="{x1}" y1="{base}" y2="{base}" stroke="{t["axis"]}" stroke-width="1.2"/>')

    # bars
    for i, c in enumerate(counts):
        if not c:
            continue
        h = max(3, ph * c / top)
        x = x0 + i * slot + (slot - bw) / 2
        solid = best and c >= 0.6 * best
        fill = t["bar"] if solid else "url(#dots)"
        s.append(f'<rect x="{x:.1f}" y="{base - h:.1f}" width="{bw:.1f}" height="{h:.1f}" fill="{fill}"/>')
        if not solid:  # solid cap so small bars stay visible
            s.append(f'<rect x="{x:.1f}" y="{base - h:.1f}" width="{bw:.1f}" height="1.6" fill="{t["bar"]}"/>')

    # x labels + today marker
    marks = [1, 5, 10, 15, 20, 25, 30]
    if dim not in marks:
        marks.append(dim)
    marks = [m for m in marks if m <= dim]
    for m in marks:
        cx = x0 + (m - 1) * slot + slot / 2
        col = t["title"] if m == today.day else t["axis"]
        s.append(f'<text x="{cx:.1f}" y="{base + 20}" text-anchor="middle" font-family="{FONT}" font-size="11" fill="{col}">{m}</text>')
    tx = x0 + (today.day - 1) * slot + slot / 2
    tc = counts[today.day - 1] or 0
    ty = base - max(3, ph * tc / top) - 12 if tc else base - 22
    bob = ('<animateTransform attributeName="transform" type="translate" values="0 0;0 -6;0 0;0 6;0 0" '
           'keyTimes="0;0.25;0.5;0.75;1" dur="1.2s" repeatCount="indefinite" calcMode="discrete"/>')
    s.append(f"<g>{bob}")
    s.append(f'<text x="{tx:.1f}" y="{ty - 13:.1f}" text-anchor="middle" font-family="{FONT}" font-size="11" font-weight="700" fill="{t["text"]}">Today</text>')
    s.append(pixel_arrow(tx, ty - 10, 2, t["text"]))
    s.append("</g>")
    s.append("</svg>")
    return "\n".join(s)


# --------------------------------------------------------------------------- main
def main():
    stats = fetch_stats()
    contribs = fetch_contribs()
    stats["uptime"] = uptime(stats["created"])
    for theme in ("dark", "light"):
        (ROOT / f"{theme}_mode.svg").write_text(build_card(theme, stats), encoding="utf-8")
        (ROOT / f"graph_{theme}.svg").write_text(build_graph(theme, contribs), encoding="utf-8")
    readme = ROOT / "README.md"
    if readme.exists():
        txt = readme.read_text(encoding="utf-8")
        readme.write_text(re.sub(r"\?v=\d+", f"?v={int(time.time())}", txt), encoding="utf-8")
    print("done:", {k: v for k, v in stats.items() if k != "created"})


if __name__ == "__main__":
    main()
