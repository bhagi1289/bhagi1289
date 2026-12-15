#!/usr/bin/env python3
"""
profile/render.py - renders every animated SVG card for the GitHub profile README.

  GITHUB_TOKEN=... python profile/render.py   live data from the GitHub API
  STATIC=1 python profile/render.py           final frame only, no animation
  OFFLINE=1 python profile/render.py          skip the network, use labelled sample data
  FONT_DIR=/some/dir python profile/render.py use local font files when downloads fail

Cards are written to profile/cards/. Everything a viewer sees is plain SVG:
an inline <style> with CSS keyframes, SMIL, embedded subset WOFF fonts, no JavaScript.
"""
from __future__ import annotations

import base64
import datetime as dt
import io
import json
import logging
import math
import os
import random
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

from fontTools import subset as ftsubset
from fontTools.ttLib import TTFont
from PIL import Image, ImageDraw, ImageFont

logging.getLogger("fontTools").setLevel(logging.ERROR)
HERE = Path(__file__).resolve().parent
OUT = HERE / "cards"
STATIC = os.environ.get("STATIC") == "1"
OFFLINE = os.environ.get("OFFLINE") == "1"
TOKEN = os.environ.get("GITHUB_TOKEN", "").strip()

# ----------------------------------------------------------------------------
# Palette
# ----------------------------------------------------------------------------
BG = "#0F1012"
BORDER = "#26292E"
PANEL = "#15171A"
TEXT = "#F3EEE6"
MUTED = "#A29C94"
TANG = "#FF8A3D"
BUTTER = "#FFD45C"
SAGE = "#8FD694"
BLUSH = "#FF9EB1"
INK = "#1A1310"
HEAT = ["#1C1E22", "#2E4429", "#4C7A38", "#8FD694", "#FFD45C", "#FF8A3D"]
ACCENTS = [TANG, BUTTER, SAGE, BLUSH]

# ----------------------------------------------------------------------------
# About me - edit freely
# ----------------------------------------------------------------------------
ME = {
    "login": "bhagi1289",
    "name": "Bhagyaraju Pati",
    "short": "Bhagyaraju",
    "roles": [
        "Senior Full Stack Engineer",
        "Node.js Developer (MERN)",
        "Python & Django Developer",
        "LLM Chatbot Builder (RAG · NL2SQL)",
        "Cloud & Linux Deployer",
    ],
    "location": "Hyderabad, India",
    "college": "IIIT Nuzvid (RGUKT) · B.Tech CSE · 2011–2015",
    "learning": "Learning LLM apps (RAG · NL2SQL) & System Design",
    "status": "building an NL2SQL bot",
    # 8 logos that orbit the avatar
    "orbit": ["nodedotjs", "express", "react", "mongodb", "python", "django", "docker", "microsoftazure"],
    # About card: alternating question / answer bubbles
    "chat": [
        "hey! who's this?",
        "Bhagyaraju — a full stack engineer from Hyderabad, writing production code since 2015.",
        "what are you building right now?",
        "An ETL platform and its NL2SQL chatbot at Zoetis — about 1,000 people use it every day.",
        "favourite stack?",
        "MERN when I want to move fast, Django when Python fits, and Linux under everything.",
        "what's next?",
        "Going deeper into system design and LLM apps — RAG, agents and evals.",
    ],
    # Tech stack: three rings of 12
    "stack": [
        ("LANGUAGES & FRONTEND", TANG, ["python", "javascript", "typescript", "html5", "css", "react",
                                        "redux", "vuedotjs", "tailwindcss", "bootstrap", "vite", "jest"]),
        ("BACKEND & DATA", BUTTER, ["nodedotjs", "express", "django", "fastapi", "flask", "mongodb",
                                    "postgresql", "mysql", "redis", "influxdb", "graphql", "langchain"]),
        ("CLOUD & DEVOPS", SAGE, ["docker", "kubernetes", "microsoftazure", "amazonaws", "googlecloud", "linux",
                                  "ubuntu", "nginx", "git", "githubactions", "vercel", "postman"]),
    ],
    # Project cards. If the repo has an About text / language on GitHub, those win.
    "projects": [
        {"repo": "mental-math-trainer", "color": TANG, "lang": "JavaScript",
         "desc": "A web app for practising mental arithmetic with quick timed drills. Built end to end and live on Vercel.",
         "tech": ["react", "nodedotjs", "vercel"]},
        {"repo": "simple-rag-webapp", "color": BLUSH, "lang": "Python",
         "desc": "A small retrieval-augmented generation web app: load your documents, ask questions, get grounded answers.",
         "tech": ["python", "langchain", "fastapi"]},
        {"repo": "system-design-journey", "color": SAGE, "lang": "Markdown",
         "desc": "Hands-on system design, one building block at a time, starting with load balancers.",
         "tech": ["nginx", "docker", "nodedotjs"]},
        {"repo": "system-design-concepts", "color": BUTTER, "lang": "Markdown",
         "desc": "Core system design concepts — caching, sharding, queues and consistency — explained with notes and examples.",
         "tech": ["redis", "apachekafka", "postgresql"]},
    ],
    # Set solved/easy/medium/hard to numbers whenever you want them public.
    "leetcode": {"username": "bhagyaraju", "solved": None, "easy": None, "medium": None, "hard": None},
    "links": [
        ("Email", "gmail"), ("LinkedIn", "linkedin"), ("GitHub", "github"),
        ("LeetCode", "leetcode"), ("Medium", "medium"),
    ],
    "footer": "Thanks for stopping by — let's build something that scales.",
}

# Brands that simple-icons no longer ships get a neat lettered badge instead.
MONOGRAMS = {
    "microsoftazure": ("Az", "0078D4"),
    "amazonaws": ("aws", "FF9900"),
    "linkedin": ("in", "0A66C2"),
    "openai": ("AI", "10A37F"),
}

# ----------------------------------------------------------------------------
# Small helpers
# ----------------------------------------------------------------------------

def esc(s) -> str:
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def n(v) -> str:
    """Compact number for SVG attributes."""
    if isinstance(v, int):
        return str(v)
    s = f"{v:.2f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def pct(t, total) -> str:
    return n(max(0.0, min(100.0, t / total * 100))) + "%"


def fmt_int(v) -> str:
    return f"{int(v):,}"


def fmt_short(v) -> str:
    v = int(v)
    if v >= 1_000_000:
        return n(round(v / 1_000_000, 1)) + "M"
    if v >= 10_000:
        return n(round(v / 1000, 1)) + "k"
    return f"{v:,}"


def hex_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def rgb_hex(r, g, b):
    return "#%02X%02X%02X" % tuple(max(0, min(255, int(round(x)))) for x in (r, g, b))


def mix(a, b, t):
    ra, ga, ba = hex_rgb(a)
    rb, gb, bb = hex_rgb(b)
    return rgb_hex(ra + (rb - ra) * t, ga + (gb - ga) * t, ba + (bb - ba) * t)


def luminance(h):
    def ch(c):
        c /= 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = hex_rgb(h)
    return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)


def on_light(h):
    """Brand colour that stays readable on a cream surface."""
    h = "#" + h.lstrip("#")
    while luminance(h) > 0.32:
        h = mix(h, "#000000", 0.18)
    return h


def on_dark(h):
    """Brand colour that stays readable on charcoal."""
    h = "#" + h.lstrip("#")
    if luminance(h) < 0.06:
        return TEXT
    while luminance(h) < 0.16:
        h = mix(h, "#FFFFFF", 0.18)
    return h


def date_label(d: dt.date) -> str:
    return f"{d.strftime('%b')} {d.day}"


def date_long(d: dt.date) -> str:
    return f"{d.strftime('%b')} {d.day}, {d.year}"


# ----------------------------------------------------------------------------
# Network
# ----------------------------------------------------------------------------

def fetch(url, data=None, headers=None, timeout=25):
    if OFFLINE:
        return None
    h = {"User-Agent": "profile-cards-renderer"}
    h.update(headers or {})
    try:
        req = urllib.request.Request(url, data=data, headers=h)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    except Exception as e:  # noqa: BLE001 - any failure means "use the fallback"
        print(f"  ! fetch failed {url[:90]}: {e}", file=sys.stderr)
        return None


# ----------------------------------------------------------------------------
# Fonts: download from the @fontsource npm packages, subset, embed as WOFF
# ----------------------------------------------------------------------------
FONT_SPECS = {
    "B5": ("bricolage-grotesque", 500),
    "B7": ("bricolage-grotesque", 700),
    "B8": ("bricolage-grotesque", 800),
    "FM": ("fragment-mono", 400),
}
# (must-contain, must-not-contain) filename rules for local fallbacks
LOCAL_RULES = {
    "B5": [("bricolagegrotesque-medium", ""), ("bricolagegrotesque-regular", ""), ("bricolage", "bold")],
    "B7": [("bricolagegrotesque-bold", "extra"), ("bricolage", "extra")],
    "B8": [("bricolagegrotesque-extrabold", ""), ("bricolagegrotesque-bold", ""), ("bricolage", "")],
    "FM": [("fragmentmono", ""), ("fragment", ""), ("geistmono-regular", ""), ("dmmono-regular", ""),
           ("jetbrainsmono-regular", "")],
}
SYSTEM_FALLBACK = {"B5": "DejaVuSans.ttf", "B7": "DejaVuSans-Bold.ttf",
                   "B8": "DejaVuSans-Bold.ttf", "FM": "DejaVuSansMono.ttf"}
SYSTEM_DIRS = ["/usr/share/fonts", "/usr/local/share/fonts", "/Library/Fonts", "C:/Windows/Fonts"]


class Face:
    def __init__(self, key, data: bytes, source: str):
        self.key, self.data, self.source = key, data, source
        self.tt = TTFont(io.BytesIO(data))
        self.upm = self.tt["head"].unitsPerEm
        self.cmap = self.tt.getBestCmap()
        self.hmtx = self.tt["hmtx"].metrics
        os2 = self.tt["OS/2"]
        self.cap = (getattr(os2, "sCapHeight", 0) or int(self.upm * 0.7)) / self.upm
        self.cache = {}

    def width(self, text, size, ls=0.0) -> float:
        adv = 0
        for ch in text:
            g = self.cmap.get(ord(ch)) or self.cmap.get(0x3F)
            adv += self.hmtx[g][0] if g in self.hmtx else self.upm // 2
        return adv * size / self.upm + ls * max(len(text) - 1, 0)

    def woff_b64(self, chars) -> str:
        key = "".join(sorted(chars))
        if key in self.cache:
            return self.cache[key]
        opts = ftsubset.Options()
        opts.flavor = "woff"
        opts.layout_features = []          # no kerning/ligatures: widths match hmtx exactly
        opts.hinting = False
        opts.desubroutinize = True
        opts.notdef_outline = True
        opts.name_IDs = [1, 2]
        font = TTFont(io.BytesIO(self.data))
        sub = ftsubset.Subsetter(opts)
        sub.populate(text=key or " ")
        sub.subset(font)
        font.flavor = "woff"
        buf = io.BytesIO()
        font.save(buf)
        self.cache[key] = base64.b64encode(buf.getvalue()).decode()
        return self.cache[key]


def _find_local(key):
    dirs = [d for d in [os.environ.get("FONT_DIR"), str(HERE / "fonts")] if d and os.path.isdir(d)]
    files = []
    for d in dirs:
        for root, _, fs in os.walk(d):
            files += [os.path.join(root, f) for f in fs if f.lower().endswith((".ttf", ".otf", ".woff"))]
    for must, avoid in LOCAL_RULES[key]:
        for f in sorted(files):
            name = os.path.basename(f).lower().replace(" ", "")
            if must in name and not (avoid and avoid in name):
                return f
    return None


def _find_system(key):
    want = SYSTEM_FALLBACK[key].lower()
    for d in SYSTEM_DIRS:
        if not os.path.isdir(d):
            continue
        for root, _, fs in os.walk(d):
            for f in fs:
                if f.lower() == want:
                    return os.path.join(root, f)
    return None


def load_fonts():
    fonts = {}
    for key, (pkg, weight) in FONT_SPECS.items():
        data, source = None, None
        fname = f"{pkg}-latin-{weight}-normal.woff"
        for base in (f"https://cdn.jsdelivr.net/npm/@fontsource/{pkg}@5/files/",
                     f"https://unpkg.com/@fontsource/{pkg}@5/files/"):
            data = fetch(base + fname)
            if data and data[:4] == b"wOFF":
                source = f"@fontsource/{pkg} {weight}"
                break
            data = None
        if not data:
            f = _find_local(key) or _find_system(key)
            if f:
                data, source = Path(f).read_bytes(), "local " + os.path.basename(f)
        if not data:
            sys.exit(f"No font available for {key}. Set FONT_DIR or allow network access.")
        fonts[key] = Face(key, data, source)
        print(f"  font {key}: {source}")
    return fonts


FONTS: dict = {}

# ----------------------------------------------------------------------------
# Icons (simple-icons path data stored in profile/icons.json)
# ----------------------------------------------------------------------------
ICONS: dict = {}


def load_icons():
    global ICONS
    p = HERE / "icons.json"
    ICONS = json.loads(p.read_text()) if p.exists() else {}
    wanted = set(ME["orbit"]) | {s for _, _, items in ME["stack"] for s in items}
    wanted |= {s for pr in ME["projects"] for s in pr["tech"]} | {s for _, s in ME["links"]} | {"leetcode"}
    missing = [s for s in sorted(wanted) if s not in ICONS and s not in MONOGRAMS]
    changed = False
    for s in missing:  # fill gaps from the simple-icons npm package when online
        raw = fetch(f"https://cdn.jsdelivr.net/npm/simple-icons@latest/icons/{s}.svg")
        if raw:
            d = re.findall(r'<path d="([^"]+)"', raw.decode("utf8", "ignore"))
            if d:
                ICONS[s] = {"hex": "888888", "path": " ".join(d)}
                changed = True
    if changed:
        p.write_text(json.dumps(ICONS, separators=(",", ":"), sort_keys=True))


def brand_hex(slug):
    if slug in ICONS:
        return "#" + ICONS[slug]["hex"]
    if slug in MONOGRAMS:
        return "#" + MONOGRAMS[slug][1]
    return MUTED


# ----------------------------------------------------------------------------
# Card: collects markup, CSS and the characters each font has to carry
# ----------------------------------------------------------------------------
class Card:
    def __init__(self, name, w, h, label, frame=BG, border=BORDER):
        self.name, self.w, self.h, self.label = name, w, h, label
        self.frame, self.border = frame, border
        self.defs, self.body, self.css, self.acss = [], [], [], []
        self.chars = {k: set() for k in FONT_SPECS}
        self.logos = set()
        self._uid = 0

    # ids -----------------------------------------------------------------
    def uid(self, p="u"):
        self._uid += 1
        return f"{p}{self._uid}"

    # text ----------------------------------------------------------------
    def t(self, x, y, s, face="B5", size=16, fill=TEXT, anchor=None, ls=0, cls="", attrs="", opacity=None):
        self.chars[face].update(s)
        a = f' text-anchor="{anchor}"' if anchor else ""
        l = f' letter-spacing="{n(ls)}"' if ls else ""
        o = f' fill-opacity="{n(opacity)}"' if opacity is not None else ""
        c = f"{face} {cls}".strip()
        extra = f" {attrs}" if attrs else ""
        return (f'<text x="{n(x)}" y="{n(y)}" class="{c}" font-size="{n(size)}" fill="{fill}"{o}{a}{l}{extra}>'
                f"{esc(s)}</text>")

    def tspans(self, x, y, parts, face="B5", size=16, anchor=None, attrs=""):
        """parts = [(text, fill), ...] on one line."""
        inner = ""
        for s, fill in parts:
            self.chars[face].update(s)
            inner += f'<tspan fill="{fill}">{esc(s)}</tspan>'
        a = f' text-anchor="{anchor}"' if anchor else ""
        extra = f" {attrs}" if attrs else ""
        return (f'<text x="{n(x)}" y="{n(y)}" class="{face}" font-size="{n(size)}" xml:space="preserve"{a}{extra}>'
                f"{inner}</text>")

    def tw(self, s, face="B5", size=16, ls=0):
        return FONTS[face].width(s, size, ls)

    def fit(self, s, face, size, maxw, minsize=10):
        while size > minsize and self.tw(s, face, size) > maxw:
            size -= 1
        return size

    def wrap(self, s, face, size, maxw, max_lines=None):
        words, lines, cur = s.split(), [], ""
        for wd in words:
            trial = (cur + " " + wd).strip()
            if self.tw(trial, face, size) <= maxw or not cur:
                cur = trial
            else:
                lines.append(cur)
                cur = wd
        if cur:
            lines.append(cur)
        if max_lines and len(lines) > max_lines:
            lines = lines[:max_lines]
            last = lines[-1]
            while last and self.tw(last + "…", face, size) > maxw:
                last = last[:-1].rstrip()
            lines[-1] = last + "…"
        return lines

    # animation -------------------------------------------------------------
    def anim(self, css):
        if not STATIC:
            self.acss.append(css)

    def smil(self, s):
        return "" if STATIC else s

    def motion(self, animated, still):
        """SMIL content cannot be paused by CSS, so reduced-motion viewers get a still copy."""
        if STATIC:
            return still
        return f'<g class="am">{animated}</g><g class="sm">{still}</g>'

    # logos -----------------------------------------------------------------
    def logo(self, slug):
        """Defines the logo once in <defs> (24x24 box) and returns its id."""
        lid = "i-" + slug
        if slug not in self.logos:
            self.logos.add(slug)
            if slug in ICONS:
                self.defs.append(f'<path id="{lid}" d="{ICONS[slug]["path"]}"/>')
            else:
                txt, _ = MONOGRAMS.get(slug, (slug[:2].title(), "888888"))
                size = 11 if len(txt) <= 2 else 8.5
                self.chars["B8"].update(txt)
                self.defs.append(
                    f'<g id="{lid}"><rect x="1" y="1" width="22" height="22" rx="5"/>'
                    f'<text x="12" y="{n(12 + size * 0.36)}" class="B8" font-size="{size}" fill="#FFFFFF" '
                    f'text-anchor="middle">{esc(txt)}</text></g>')
        return lid

    def use_logo(self, slug, cx, cy, size, fill, extra=""):
        lid = self.logo(slug)
        k = size / 24
        return (f'<use href="#{lid}" transform="translate({n(cx - size / 2)} {n(cy - size / 2)}) scale({n(k)})" '
                f'fill="{fill}"{(" " + extra) if extra else ""}/>')

    # output ----------------------------------------------------------------
    def svg(self):
        faces = []
        for key, chars in self.chars.items():
            if chars:
                faces.append(f"@font-face{{font-family:{key};src:url(data:font/woff;base64,"
                             f"{FONTS[key].woff_b64(chars)}) format('woff')}}")
        weights = {"B5": 500, "B7": 700, "B8": 800, "FM": 400}
        cls = "".join(f".{k}{{font-family:{k},{'monospace' if k == 'FM' else 'sans-serif'};font-weight:{weights[k]}}}"
                      for k, c in self.chars.items() if c)
        base = ("text{font-kerning:none;font-variant-ligatures:none}"
                ".sm{display:none}")
        style = "".join(faces) + cls + base + "".join(self.css)
        if not STATIC and self.acss:
            style += "".join(self.acss)
            style += ("@media (prefers-reduced-motion:reduce){*{animation:none!important}"
                      ".am{display:none}.sm{display:inline}}")
        frame = (f'<clipPath id="frame"><rect width="{self.w}" height="{self.h}" rx="18"/></clipPath>')
        stroke = f' stroke="{self.border}"' if self.border else ""
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.w}" height="{self.h}" '
            f'viewBox="0 0 {self.w} {self.h}" role="img" aria-label="{esc(self.label)}">'
            f"<title>{esc(self.label)}</title><style>{style}</style>"
            f"<defs>{frame}{''.join(self.defs)}</defs>"
            f'<rect x=".5" y=".5" width="{self.w - 1}" height="{self.h - 1}" rx="18" fill="{self.frame}"{stroke}/>'
            f'<g clip-path="url(#frame)">{"".join(self.body)}</g></svg>')

    def add(self, *parts):
        self.body.extend(parts)

    def save(self):
        OUT.mkdir(parents=True, exist_ok=True)
        p = OUT / f"{self.name}.svg"
        p.write_text(self.svg(), encoding="utf8")
        print(f"  wrote {p.relative_to(HERE.parent)}  ({p.stat().st_size / 1024:.0f} KB)")


def header(c: Card, title, sub=None, y=62, x=40):
    """Card title row: tangerine marker, title, muted subtitle on the right, sample chip if needed."""
    parts = [f'<rect x="{x}" y="{y - 18}" width="11" height="11" rx="3" fill="{TANG}"/>',
             c.t(x + 22, y - 7, title, "B7", 26, TEXT, attrs='dominant-baseline="middle"')]
    right = c.w - x
    if sub:
        parts.append(c.t(right, y - 7, sub, "FM", 13, MUTED, anchor="end", attrs='dominant-baseline="middle"'))
        right -= c.tw(sub, "FM", 13)
    is_sample = getattr(c, "sample", DATA.get("sample")) if getattr(c, "data_card", False) else False
    if is_sample:
        label = "SAMPLE DATA"
        tw = c.tw(label, "FM", 11, 1)
        bx = right - (24 if sub else 0) - tw - 20
        parts.append(f'<rect x="{n(bx)}" y="{y - 19}" width="{n(tw + 20)}" height="24" rx="12" fill="none" '
                     f'stroke="{BUTTER}" stroke-opacity=".6"/>')
        parts.append(c.t(bx + 10, y - 7, label, "FM", 11, BUTTER, ls=1, attrs='dominant-baseline="middle"'))
    c.add(*parts)


def rrect(x, y, w, h, tl, tr, br, bl):
    return (f"M{n(x + tl)} {n(y)}H{n(x + w - tr)}Q{n(x + w)} {n(y)} {n(x + w)} {n(y + tr)}"
            f"V{n(y + h - br)}Q{n(x + w)} {n(y + h)} {n(x + w - br)} {n(y + h)}"
            f"H{n(x + bl)}Q{n(x)} {n(y + h)} {n(x)} {n(y + h - bl)}V{n(y + tl)}Q{n(x)} {n(y)} {n(x + tl)} {n(y)}Z")


# ----------------------------------------------------------------------------
# Data: GitHub GraphQL + achievements page + avatar, or labelled sample data
# ----------------------------------------------------------------------------
DATA: dict = {}

MAIN_QUERY = """
query($login:String!){
  user(login:$login){
    name login createdAt
    followers{totalCount}
    repositories(ownerAffiliations:OWNER, isFork:false, first:100, orderBy:{field:STARGAZERS,direction:DESC}){
      totalCount
      nodes{ name description stargazerCount primaryLanguage{name}
             languages(first:12, orderBy:{field:SIZE,direction:DESC}){ edges{ size node{name} } } }
    }
    repositoriesContributedTo(contributionTypes:[COMMIT,PULL_REQUEST,ISSUE,REPOSITORY], includeUserRepositories:false){totalCount}
    pullRequests{totalCount}
    issues{totalCount}
    contributionsCollection{
      totalCommitContributions restrictedContributionsCount
      contributionCalendar{ totalContributions weeks{ contributionDays{ date contributionCount } } }
    }
  }
}"""


def gql(query, variables):
    body = json.dumps({"query": query, "variables": variables}).encode()
    raw = fetch("https://api.github.com/graphql", data=body,
                headers={"Authorization": f"bearer {TOKEN}", "Content-Type": "application/json"})
    if not raw:
        return None
    js = json.loads(raw)
    if js.get("errors"):
        print("  ! GraphQL errors:", js["errors"][:2], file=sys.stderr)
    return js.get("data")


def year_collections(login, years):
    """All-time calendar, four years per request."""
    days, commits, totals = {}, 0, 0
    for i in range(0, len(years), 4):
        chunk = years[i:i + 4]
        fields = "".join(
            f'y{y}: contributionsCollection(from:"{y}-01-01T00:00:00Z", to:"{y}-12-31T23:59:59Z"){{'
            f"totalCommitContributions restrictedContributionsCount "
            f"contributionCalendar{{totalContributions weeks{{contributionDays{{date contributionCount}}}}}}}}"
            for y in chunk)
        d = gql(f"query($login:String!){{user(login:$login){{{fields}}}}}", {"login": login})
        if not d or not d.get("user"):
            raise RuntimeError("year query failed")
        for y in chunk:
            col = d["user"][f"y{y}"]
            commits += col["totalCommitContributions"]
            totals += col["contributionCalendar"]["totalContributions"]
            for w in col["contributionCalendar"]["weeks"]:
                for day in w["contributionDays"]:
                    days[dt.date.fromisoformat(day["date"])] = day["contributionCount"]
    return days, commits, totals


def scrape_achievements(login):
    raw = fetch(f"https://github.com/{login}?tab=achievements")
    if not raw:
        return None
    html = raw.decode("utf8", "ignore")
    hits = [(m.start(), m.group(1)) for m in re.finditer(r'alt="Achievement: ([^"]+)"', html)]
    out, seen = [], set()
    for i, (pos, name) in enumerate(hits):
        if name in seen:
            continue
        seen.add(name)
        end = hits[i + 1][0] if i + 1 < len(hits) else pos + 4000
        m = re.search(r"achievement-tier-label[^>]*>\s*(x\d+)", html[pos:end])
        out.append((name.replace("&#39;", "'").replace("&amp;", "&"), m.group(1) if m else ""))
    return out


def load_avatar(login):
    local = HERE / "avatar.png"   # your own picture wins over the GitHub one
    if local.exists():
        return Image.open(local).convert("RGB"), False
    raw = fetch(f"https://avatars.githubusercontent.com/{login}?s=460")
    if raw:
        try:
            return Image.open(io.BytesIO(raw)).convert("RGB"), False
        except Exception:  # noqa: BLE001
            pass
    return sample_avatar(), True


def sample_avatar():
    """Clearly fake stand-in: warm gradient with initials."""
    size = 360
    img = Image.new("RGB", (size, size), "#2B211B")
    px = img.load()
    for y in range(size):
        for x in range(size):
            u, v = x / size, y / size
            a = math.exp(-((u - .3) ** 2 + (v - .25) ** 2) * 6)
            b = math.exp(-((u - .8) ** 2 + (v - .7) ** 2) * 5)
            c = math.exp(-((u - .2) ** 2 + (v - .9) ** 2) * 7)
            r = 30 + 225 * a + 200 * b + 80 * c
            g = 24 + 138 * a + 200 * b + 190 * c
            bl = 20 + 61 * a + 80 * b + 130 * c
            px[x, y] = (min(255, int(r)), min(255, int(g)), min(255, int(bl)))
    d = ImageDraw.Draw(img)
    try:
        f = ImageFont.truetype(io.BytesIO(FONTS["B8"].data), 150)
    except Exception:  # noqa: BLE001
        f = ImageFont.load_default()
    initials = "".join(p[0] for p in ME["name"].split()[:2]).upper()
    bb = d.textbbox((0, 0), initials, font=f)
    d.text(((size - bb[2] - bb[0]) / 2, (size - bb[3] - bb[1]) / 2 - 6), initials, font=f, fill="#1A1310")
    return img


def sample_days(today):
    rnd = random.Random(1289)
    days, d = {}, dt.date(2016, 1, 4)
    while d <= today:
        age = (today - d).days
        base = 0.35 if age > 900 else 0.6
        burst = 1.0 + 2.2 * (math.sin(d.toordinal() / 19.0) > 0.55)
        weekday = 1.0 if d.weekday() < 5 else 0.45
        if rnd.random() < base * weekday:
            days[d] = max(1, int(rnd.expovariate(1 / (3.2 * burst))))
        else:
            days[d] = 0
        d += dt.timedelta(days=1)
    # a clean current streak so the streak card has something to show
    for i in range(23):
        days[today - dt.timedelta(days=i)] = max(days.get(today - dt.timedelta(days=i), 0), 1 + (i * 7) % 5)
    return days


def streaks(days, today):
    ds = sorted(d for d in days if d <= today)
    active = {d for d in ds if days[d] > 0}
    # current: today counts if active, otherwise start from yesterday
    cur_end = today if today in active else today - dt.timedelta(days=1)
    cur, d = 0, cur_end
    while d in active:
        cur += 1
        d -= dt.timedelta(days=1)
    cur_start = cur_end - dt.timedelta(days=cur - 1) if cur else None
    best, best_rng, run, run_start, prev = 0, (None, None), 0, None, None
    for d in ds:
        if d in active:
            if prev is not None and (d - prev).days == 1 and run:
                run += 1
            else:
                run, run_start = 1, d
            if run > best:
                best, best_rng = run, (run_start, d)
            prev = d
        else:
            run = 0
            prev = d
    first = min(active) if active else today
    return {"current": cur, "current_range": (cur_start, cur_end if cur else None),
            "longest": best, "longest_range": best_rng, "first": first}


def build_data():
    today = dt.datetime.now(dt.timezone.utc).date()
    login = ME["login"]
    data = None
    if TOKEN and not OFFLINE:
        try:
            data = live_data(login, today)
        except Exception as e:  # noqa: BLE001
            print(f"  ! live data failed ({e}); using sample data", file=sys.stderr)
    if data is None:
        data = sample_data(today)
    ach = scrape_achievements(login)
    if ach:
        data["achievements"] = ach
        data["ach_sample"] = False
    avatar, fake = load_avatar(login)
    data["avatar"] = avatar
    data["avatar_sample"] = fake
    finish_data(data, today)
    return data


def live_data(login, today):
    d = gql(MAIN_QUERY, {"login": login})
    if not d or not d.get("user"):
        raise RuntimeError("no user in GraphQL response")
    u = d["user"]
    created = dt.datetime.fromisoformat(u["createdAt"].replace("Z", "+00:00")).date()
    repos = u["repositories"]["nodes"]
    langs = {}
    for r in repos:
        for e in r["languages"]["edges"]:
            langs[e["node"]["name"]] = langs.get(e["node"]["name"], 0) + e["size"]
    cal = u["contributionsCollection"]["contributionCalendar"]
    year_days = {}
    for w in cal["weeks"]:
        for day in w["contributionDays"]:
            year_days[dt.date.fromisoformat(day["date"])] = day["contributionCount"]
    all_days, commits, total_all = year_collections(login, list(range(created.year, today.year + 1)))
    all_days.update(year_days)
    return {
        "sample": False,
        "name": u["name"] or ME["name"],
        "created": created,
        "followers": u["followers"]["totalCount"],
        "repos": u["repositories"]["totalCount"],
        "stars": sum(r["stargazerCount"] for r in repos),
        "prs": u["pullRequests"]["totalCount"],
        "issues": u["issues"]["totalCount"],
        "contributed": u["repositoriesContributedTo"]["totalCount"],
        "commits": commits,
        "year_total": cal["totalContributions"],
        "total_all": total_all,
        "days": all_days,
        "languages": sorted(langs.items(), key=lambda kv: -kv[1]),
        "repo_meta": {r["name"]: {"desc": r["description"], "lang": (r["primaryLanguage"] or {}).get("name"),
                                  "stars": r["stargazerCount"]} for r in repos},
        "achievements": [],
        "ach_sample": True,
    }


def sample_data(today):
    days = sample_days(today)
    year = {d: c for d, c in days.items() if (today - d).days < 365}
    return {
        "sample": True,
        "name": ME["name"],
        "created": dt.date(2015, 8, 21),
        "followers": 48, "repos": 24, "stars": 36, "prs": 61, "issues": 19, "contributed": 9,
        "commits": 1840,
        "year_total": sum(year.values()),
        "total_all": sum(days.values()),
        "days": days,
        "languages": [("JavaScript", 380), ("Python", 270), ("Vue", 120), ("HTML", 90), ("CSS", 70), ("Shell", 40),
                      ("Dockerfile", 30)],
        "repo_meta": {},
        "achievements": [("Pull Shark", "x2"), ("Quickdraw", ""), ("YOLO", ""), ("Starstruck", ""),
                         ("Pair Extraordinaire", ""), ("Arctic Code Vault Contributor", "")],
        "ach_sample": True,
    }


def finish_data(data, today):
    days = data["days"]
    # 53-week grid ending this week (Sunday-first like GitHub)
    end = today
    start = end - dt.timedelta(days=(end.weekday() + 1) % 7) - dt.timedelta(weeks=52)
    grid = []
    for c in range(53):
        col = []
        for r in range(7):
            d = start + dt.timedelta(days=c * 7 + r)
            col.append((d, days.get(d, 0)) if d <= end else None)
        grid.append(col)
    data["grid"] = grid
    data["today"] = today
    weekly = [sum(cell[1] for cell in col if cell) for col in grid]
    data["weekly"] = weekly[-52:]
    data["last60"] = [(today - dt.timedelta(days=59 - i), days.get(today - dt.timedelta(days=59 - i), 0))
                      for i in range(60)]
    data["streak"] = streaks(days, today)
    data["years"] = max(1, round((today - data["created"]).days / 365.25, 1))
    nz = sorted(c for col in grid for cell in col if cell and (c := cell[1]) > 0)
    if nz:
        qs = [nz[min(len(nz) - 1, int(len(nz) * q))] for q in (0.25, 0.5, 0.75, 0.92)]
    else:
        qs = [1, 2, 3, 4]
    data["quantiles"] = qs


def heat_level(v):
    if v <= 0:
        return 0
    qs = DATA["quantiles"]
    for i, q in enumerate(qs):
        if v <= q:
            return i + 1
    return 5


# ============================================================================
# (1) Header
# ============================================================================

def card_header():
    D = DATA
    c = Card("01-header", 1280, 540, f"{ME['name']} — GitHub profile header")
    cx, cy, R = 262, 272, 126

    c.defs.append(
        f'<radialGradient id="glow"><stop offset="0" stop-color="{TANG}" stop-opacity=".18"/>'
        f'<stop offset=".6" stop-color="{TANG}" stop-opacity=".04"/><stop offset="1" stop-color="{TANG}" stop-opacity="0"/></radialGradient>'
        f'<linearGradient id="ringg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="{TANG}"/>'
        f'<stop offset=".5" stop-color="{BUTTER}"/><stop offset="1" stop-color="{SAGE}"/></linearGradient>'
        f'<linearGradient id="scang" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#FFF6E8" stop-opacity="0"/>'
        f'<stop offset=".5" stop-color="#FFF6E8" stop-opacity=".55"/><stop offset="1" stop-color="#FFF6E8" stop-opacity="0"/></linearGradient>'
        f'<radialGradient id="disc" cx=".38" cy=".32" r=".8"><stop offset="0" stop-color="#FFFFFF"/>'
        f'<stop offset=".55" stop-color="#EDE6DA"/><stop offset="1" stop-color="#BDB3A4"/></radialGradient>'
        f'<clipPath id="av"><circle cx="{cx}" cy="{cy}" r="{R}"/></clipPath>')
    c.add(f'<circle cx="{cx}" cy="{cy}" r="330" fill="url(#glow)"/>',
          f'<circle cx="1180" cy="40" r="260" fill="url(#glow)" opacity=".5"/>')

    # halo: 52 weekly bars --------------------------------------------------
    weekly = D["weekly"]
    wmax = max(weekly) or 1
    qs = sorted(v for v in weekly if v > 0) or [1]
    def wlevel(v):
        if v <= 0:
            return 0
        r = qs.index(v) / max(1, len(qs) - 1) if v in qs else 0
        return 1 + min(4, int(r * 5))
    r0 = 150
    bars = []
    for i, v in enumerate(weekly):
        ang = -90 + i * 360 / len(weekly)
        L = 5 + 30 * (v / wmax) ** 0.75 if v else 4
        col = HEAT[wlevel(v)] if v else "#24272C"
        bars.append(f'<g transform="rotate({n(ang + 90)} {cx} {cy})"><rect class="hb" x="{n(cx - 2.6)}" '
                    f'y="{n(cy - r0 - L)}" width="5.2" height="{n(L)}" rx="2.6" fill="{col}" '
                    f'style="animation-delay:{n(0.4 + i * 0.025)}s,{n(2 + i * 0.06)}s"/></g>')
    c.add("<g>" + "".join(bars) + "</g>")
    c.anim(".hb{transform-box:fill-box;transform-origin:50% 100%;"
           "animation:hb 1s cubic-bezier(.2,.9,.3,1.25) both,hbp 4s ease-in-out infinite}"
           "@keyframes hb{from{transform:scaleY(0)}}@keyframes hbp{50%{opacity:.55}}")

    # orbit track + spinning gradient ring ----------------------------------
    Ro = 214
    c.add(f'<circle cx="{cx}" cy="{cy}" r="{Ro}" fill="none" stroke="#3A3D42" stroke-dasharray="2 7"/>',
          f'<circle cx="{cx}" cy="{cy}" r="{R + 3}" fill="#121316" stroke="#26292E"/>',
          f'<circle class="ring" cx="{cx}" cy="{cy}" r="{R + 11}" fill="none" stroke="url(#ringg)" stroke-width="5" '
          f'stroke-linecap="round" stroke-dasharray="210 22 120 16 60 14 300 18"/>')
    c.anim(".ring{transform-box:fill-box;transform-origin:center;animation:spin 14s linear infinite}"
           "@keyframes spin{to{transform:rotate(360deg)}}")

    # avatar: photo + mosaic tiles -------------------------------------------
    img = D["avatar"]
    side = min(img.size)
    img = img.crop(((img.width - side) // 2, (img.height - side) // 2,
                    (img.width + side) // 2, (img.height + side) // 2))
    photo = img.resize((2 * R + 8, 2 * R + 8), Image.LANCZOS)
    buf = io.BytesIO()
    photo.save(buf, "JPEG", quality=84)
    b64 = base64.b64encode(buf.getvalue()).decode()
    c.avatar_b64 = b64
    rnd = random.Random(7)
    tiles = []
    if not STATIC:
        g = 24
        s = 2 * R / g
        small = img.resize((g, g), Image.BOX)
        for j in range(g):
            for i in range(g):
                tx, ty = cx - R + i * s, cy - R + j * s
                if math.hypot(tx + s / 2 - cx, ty + s / 2 - cy) > R - s * 0.35:
                    continue
                col = rgb_hex(*small.getpixel((i, j)))
                ang = math.atan2(ty - cy, tx - cx) + rnd.uniform(-0.9, 0.9)
                dist = rnd.uniform(150, 330)
                tiles.append(
                    f'<rect class="tl" x="{n(tx + .4)}" y="{n(ty + .4)}" width="{n(s - .8)}" height="{n(s - .8)}" '
                    f'rx="1.8" fill="{col}" style="--dx:{n(math.cos(ang) * dist)}px;--dy:{n(math.sin(ang) * dist)}px;'
                    f'--r:{rnd.randint(-200, 200)}deg;animation-delay:{n(rnd.uniform(0, .9))}s"/>')
        c.add("<g>" + "".join(tiles) + "</g>")
        c.tile_count = len(tiles)
    c.add(f'<g clip-path="url(#av)"><image class="ph" href="data:image/jpeg;base64,{b64}" x="{cx - R - 4}" '
          f'y="{cy - R - 4}" width="{2 * R + 8}" height="{2 * R + 8}"/>'
          f'<rect class="scan" x="{cx - R}" y="{cy - R - 44}" width="{2 * R}" height="44" fill="url(#scang)" '
          f'style="opacity:0"/></g>')
    c.anim(".tl{transform-box:fill-box;transform-origin:center;animation:tl 14s cubic-bezier(.2,.8,.2,1) infinite both}"
           "@keyframes tl{0%{transform:translate(var(--dx),var(--dy)) rotate(var(--r)) scale(.2);opacity:0}"
           "12%{transform:translate(0,0) rotate(0) scale(1);opacity:1}30%{opacity:1}32%{opacity:0}"
           "63%{opacity:0}64%{opacity:1;transform:translate(0,0) rotate(0) scale(1)}"
           "79%{opacity:1;transform:translate(0,0) rotate(0) scale(1)}"
           "92%,100%{transform:translate(var(--dx),var(--dy)) rotate(var(--r)) scale(.2);opacity:0}}"
           ".ph{animation:ph 14s ease-in-out infinite both}"
           "@keyframes ph{0%,20%{opacity:0}26%,72%{opacity:1}78%,100%{opacity:0}}"
           f".scan{{animation:scan 14s linear infinite both}}"
           f"@keyframes scan{{0%,30%{{transform:translateY(0);opacity:0}}31%{{opacity:1}}"
           f"44%{{transform:translateY({2 * R + 44}px);opacity:1}}45%,100%{{transform:translateY({2 * R + 44}px);opacity:0}}}}")

    # orbiting logos ----------------------------------------------------------
    orb = []
    for k, slug in enumerate(ME["orbit"][:8]):
        a = math.radians(-90 + k * 45)
        x, y = cx + Ro * math.cos(a), cy + Ro * math.sin(a)
        orb.append(f'<g transform="translate({n(x)} {n(y)})"><g class="cr">'
                   f'<ellipse cx="0" cy="17" rx="13" ry="3.5" fill="#000" opacity=".35"/>'
                   f'<circle r="19" fill="url(#disc)"/>'
                   f'{c.use_logo(slug, 0, 0, 21, on_light(brand_hex(slug)))}</g></g>')
    c.add(f'<g class="orb" style="transform-origin:{cx}px {cy}px">' + "".join(orb) + "</g>")
    c.anim(".orb{animation:spin 48s linear infinite}"
           ".cr{transform-box:fill-box;transform-origin:center;animation:spin 48s linear infinite reverse}")

    # status bubble -----------------------------------------------------------
    st = ME["status"]
    sw = c.tw(st, "FM", 13) + 42
    sx, sy = cx + 64, cy + 112
    c.add(f'<g><rect x="{sx}" y="{sy}" width="{n(sw)}" height="30" rx="15" fill="#1A1C20" stroke="#34373D"/>'
          f'<circle cx="{sx + 17}" cy="{sy + 15}" r="5" fill="{SAGE}"/>'
          f'<circle class="pulse" cx="{sx + 17}" cy="{sy + 15}" r="5" fill="none" stroke="{SAGE}"/>'
          + c.t(sx + 30, sy + 19.5, st, "FM", 13, TEXT) + "</g>")
    c.anim(".pulse{transform-box:fill-box;transform-origin:center;animation:pulse 2s ease-out infinite}"
           "@keyframes pulse{0%{transform:scale(1);opacity:.9}100%{transform:scale(2.6);opacity:0}}")

    # right column ------------------------------------------------------------
    x0 = 560
    c.add(c.tspans(x0, 98, [("~/github", SAGE), (" $ ", MUTED), ("whoami", TEXT)], "FM", 18))
    ns = c.fit(D["name"], "B8", 70, 1240 - x0)
    c.add(c.t(x0 - 3, 174, D["name"], "B8", ns, TEXT, cls="rise", attrs='style="animation-delay:.1s"'))

    # typewriter
    pre = "› "
    c.add(c.t(x0, 226, pre, "FM", 24, TANG))
    xr = x0 + c.tw(pre, "FM", 24)
    roles = ME["roles"]
    per = 5.0
    T = per * len(roles)
    cw = c.tw("M", "FM", 24)
    anim_tw, still_tw = [], []
    for k, role in enumerate(roles):
        W = c.tw(role, "FM", 24)
        steps = len(role)
        step_w = W / steps
        a, b, e1, e2 = k * per, k * per + 1.7, k * per + 3.9, k * per + 4.6
        kt = [(0.0, 0.0)]
        for j in range(steps + 1):
            kt.append((a + j * (b - a) / steps, j * step_w))
        for j in range(1, steps + 1):
            kt.append((e1 + j * (e2 - e1) / steps, (steps - j) * step_w))
        clean = []
        for t_, v_ in kt:  # strictly increasing key times
            if clean and t_ <= clean[-1][0] + 1e-6:
                clean[-1] = (clean[-1][0], v_)
            else:
                clean.append((t_, v_))
        times = ";".join(n(round(t_ / T, 5)) for t_, _ in clean)
        vals = [n(v_) for _, v_ in clean]
        cid = c.uid("tw")
        if not STATIC:
                c.defs.append(f'<clipPath id="{cid}"><rect x="{n(xr)}" y="196" width="0" height="44">'
                          f'<animate attributeName="width" values="{";".join(vals)}" keyTimes="{times}" calcMode="discrete" '
                          f'dur="{n(T)}s" repeatCount="indefinite"/></rect></clipPath>')
        anim_tw.append(f'<g clip-path="url(#{cid})">' + c.t(xr, 226, role, "FM", 24, TEXT) + "</g>")
        vis = f"0;1;0" if k else "1;0"
        vis_t = f"0;{n(round(a / T, 5))};{n(round((e2 + .05) / T, 5))}" if k else f"0;{n(round((e2 + .05) / T, 5))}"
        anim_tw.append(
            f'<g opacity="0"><animate attributeName="opacity" values="{vis}" keyTimes="{vis_t}" calcMode="discrete" '
            f'dur="{n(T)}s" repeatCount="indefinite"/><g>'
            f'<animateTransform attributeName="transform" type="translate" values="{";".join(v + ",0" for v in vals)}" '
            f'keyTimes="{times}" calcMode="discrete" dur="{n(T)}s" repeatCount="indefinite"/>'
            f'<rect class="blink" x="{n(xr + 1)}" y="205" width="{n(cw * .62)}" height="27" rx="2" fill="{TANG}"/></g></g>')
        if k == 0:
            still_tw.append(c.t(xr, 226, role, "FM", 24, TEXT)
                            + f'<rect x="{n(xr + W + 1)}" y="205" width="{n(cw * .62)}" height="27" rx="2" fill="{TANG}"/>')
    c.add(c.motion("".join(anim_tw), "".join(still_tw)))
    c.anim(".blink{animation:blink 1s steps(1,end) infinite}@keyframes blink{50%{opacity:0}}")

    # info lines with drawn icons
    lines = [
        ("pin", ME["location"]),
        ("cap", ME["college"]),
        ("book", ME["learning"]),
    ]
    icons = {
        "pin": lambda x, y: (f'<path d="M{x} {y + 9}c-4.6-5.2-7-8.8-7-12a7 7 0 0 1 14 0c0 3.2-2.4 6.8-7 12z" '
                             f'fill="none" stroke="{TANG}" stroke-width="2" stroke-linejoin="round"/>'
                             f'<circle cx="{x}" cy="{y - 3}" r="2.4" fill="{TANG}"/>'),
        "cap": lambda x, y: (f'<path d="M{x - 10} {y - 3}l10-5 10 5-10 5z" fill="none" stroke="{BUTTER}" '
                             f'stroke-width="2" stroke-linejoin="round"/><path d="M{x - 5} {y}v4.5c3 2.4 7 2.4 10 0V{y}" '
                             f'fill="none" stroke="{BUTTER}" stroke-width="2"/><path d="M{x + 10} {y - 3}v6" '
                             f'stroke="{BUTTER}" stroke-width="2" stroke-linecap="round"/>'),
        "book": lambda x, y: (f'<path d="M{x - 9} {y - 8}h6a3 3 0 0 1 3 3v12a2.5 2.5 0 0 0-2.5-2.5H{x - 9}z'
                              f'M{x + 9} {y - 8}h-6a3 3 0 0 0-3 3v12a2.5 2.5 0 0 1 2.5-2.5H{x + 9}z" fill="none" '
                              f'stroke="{SAGE}" stroke-width="2" stroke-linejoin="round"/>'),
    }
    for i, (ic, txt) in enumerate(lines):
        y = 282 + i * 36
        size = c.fit(txt, "B5", 19, 1240 - x0 - 34)
        c.add(f'<g class="rise" style="animation-delay:{n(.5 + i * .12)}s">'
              + icons[ic](x0 + 10, y - 6) + c.t(x0 + 32, y, txt, "B5", size, "#D9D3CA") + "</g>")

    # stat tiles
    stats = [(fmt_short(D["followers"]), "FOLLOWERS", TANG), (fmt_short(D["stars"]), "STARS", BUTTER),
             (fmt_short(D["repos"]), "REPOS", SAGE), (fmt_short(D["year_total"]), f"CONTRIBS {D['today'].year}", BLUSH)]
    tw_, gap = 160, 13
    for i, (val, lab, col) in enumerate(stats):
        x = x0 + i * (tw_ + gap)
        c.add(f'<g class="rise" style="animation-delay:{n(.8 + i * .1)}s">'
              f'<rect x="{x}" y="398" width="{tw_}" height="86" rx="14" fill="{PANEL}" stroke="{BORDER}"/>'
              f'<rect x="{x + 18}" y="414" width="22" height="3" rx="1.5" fill="{col}"/>'
              + c.t(x + 18, 454, val, "B7", 32, col) + c.t(x + 18, 474, lab, "FM", 11, MUTED, ls=1) + "</g>")
    if D["sample"] or D.get("avatar_sample"):
        lab = "SAMPLE DATA"
        tw2 = c.tw(lab, "FM", 11, 1) + 20
        c.add(f'<rect x="{n(1240 - tw2)}" y="34" width="{n(tw2)}" height="24" rx="12" fill="none" stroke="{BUTTER}" '
              f'stroke-opacity=".6"/>' + c.t(1240 - tw2 + 10, 50, lab, "FM", 11, BUTTER, ls=1))
    c.anim(".rise{animation:rise .9s cubic-bezier(.2,.8,.2,1) both}"
           "@keyframes rise{from{opacity:0;transform:translateY(14px)}}")
    return c


# ============================================================================
# (2) About as a chat app
# ============================================================================

def card_about(avatar_b64):
    msgs = ME["chat"]
    face, size, lh = "B5", 18.5, 27
    maxw = 640
    tmp = Card("02-about", 1280, 100, "About me")
    layouts = []
    y = 150
    for i, m in enumerate(msgs):
        lines = tmp.wrap(m, face, size, maxw)
        bw = max(tmp.tw(l, face, size) for l in lines) + 36
        bh = len(lines) * lh + 22
        layouts.append((i, lines, bw, bh, y))
        y += bh + 14
    H = y + 20 + 58 + 40
    c = Card("02-about", 1280, H, f"About {ME['short']}, as a chat")
    c.add(f'<rect x="40" y="36" width="1200" height="{H - 72}" rx="16" fill="#131518" stroke="{BORDER}"/>')
    # top bar
    c.defs.append(f'<clipPath id="mini"><circle cx="86" cy="80" r="22"/></clipPath>')
    c.add(f'<image href="data:image/jpeg;base64,{avatar_b64}" x="64" y="58" width="44" height="44" clip-path="url(#mini)"/>',
          f'<circle cx="103" cy="96" r="7" fill="{SAGE}" stroke="#131518" stroke-width="3"/>',
          c.t(122, 76, ME["short"], "B7", 20, TEXT),
          c.t(122, 98, "online · usually replies in a commit", "FM", 13, MUTED))
    for k in range(3):
        c.add(f'<circle cx="{1196 + k * 10}" cy="80" r="2.4" fill="{MUTED}"/>')
    c.add(f'<line x1="40" y1="122" x2="1240" y2="122" stroke="{BORDER}"/>')

    T = 22.0
    for i, lines, bw, bh, y in layouts:
        q = i % 2 == 0
        x = 72 if q else 1208 - bw
        fill = "#24272C" if q else TANG
        tc = TEXT if q else INK
        path = rrect(x, y, bw, bh, 18, 18, 18 if q else 5, 5 if q else 18)
        txt = "".join(c.t(x + 18, y + 11 + lh * (j + 1) - 7, l, face, size, tc) for j, l in enumerate(lines))
        org = "0% 100%" if q else "100% 100%"
        c.add(f'<g class="cb{i}" style="transform-origin:{org}"><path d="{path}" fill="{fill}"/>{txt}</g>')
        a = 0.7 + i * 1.95
        c.anim(f".cb{i}{{transform-box:fill-box;animation:cb{i} {n(T)}s cubic-bezier(.2,.9,.3,1.2) infinite both}}"
               f"@keyframes cb{i}{{0%,{pct(a, T)}{{opacity:0;transform:translateY(10px) scale(.92)}}"
               f"{pct(a + .4, T)},{pct(20.6, T)}{{opacity:1;transform:translateY(0) scale(1)}}"
               f"{pct(21.3, T)},100%{{opacity:0;transform:translateY(0) scale(1)}}}}")
        # typing indicator in the same spot
        ix = 72 if q else 1208 - 72
        dots = "".join(f'<circle class="dt" cx="{ix + 20 + k * 16}" cy="{y + 19}" r="4.5" fill="{MUTED if q else INK}" '
                       f'style="animation-delay:{n(k * .15)}s"/>' for k in range(3))
        ifill = "#24272C" if q else TANG
        c.add(f'<g class="ci{i}" style="opacity:0"><path d="{rrect(ix, y, 72, 38, 18, 18, 18 if q else 5, 5 if q else 18)}" '
              f'fill="{ifill}"/>{dots}</g>')
        c.anim(f".ci{i}{{animation:ci{i} {n(T)}s linear infinite both}}"
               f"@keyframes ci{i}{{0%,{pct(a - 1.05, T)}{{opacity:0}}{pct(a - .9, T)},{pct(a - .08, T)}{{opacity:1}}"
               f"{pct(a, T)},100%{{opacity:0}}}}")
    c.anim(".dt{transform-box:fill-box;transform-origin:center;animation:dt .9s ease-in-out infinite}"
           "@keyframes dt{0%,60%,100%{transform:translateY(0)}30%{transform:translateY(-6px)}}")
    # composer
    by = H - 36 - 70
    c.add(f'<line x1="40" y1="{by - 12}" x2="1240" y2="{by - 12}" stroke="{BORDER}"/>',
          f'<rect x="64" y="{by}" width="1088" height="48" rx="24" fill="#1B1D21" stroke="{BORDER}"/>',
          c.t(90, by + 30, "Type a message…", "B5", 17, "#6F6A64"),
          f'<circle cx="1192" cy="{by + 24}" r="24" fill="{TANG}"/>'
          f'<path d="M1182 {by + 24}h18m-7-7 7 7-7 7" fill="none" stroke="{INK}" stroke-width="2.6" '
          f'stroke-linecap="round" stroke-linejoin="round"/>')
    return c


# ============================================================================
# (3) Tech stack: three tilted 3D rings
# ============================================================================

def card_stack():
    c = Card("03-tech-stack", 1280, 452, "Tech stack: 36 tools on three rotating rings")
    total = sum(len(items) for _, _, items in ME["stack"])
    header(c, "Tech Stack", f"{total} tools · {len(ME['stack'])} orbits")
    c.defs.append(
        '<radialGradient id="sph" cx=".38" cy=".32" r=".78"><stop offset="0" stop-color="#FFFFFF"/>'
        '<stop offset=".42" stop-color="#F3EDE3"/><stop offset=".82" stop-color="#D2C9BB"/>'
        '<stop offset="1" stop-color="#B7AD9E"/></radialGradient>'
        '<radialGradient id="rim" cx=".5" cy=".5" r=".5"><stop offset=".74" stop-color="#3C2D1E" stop-opacity="0"/>'
        '<stop offset="1" stop-color="#3C2D1E" stop-opacity=".38"/></radialGradient>'
        '<radialGradient id="spec" cx=".5" cy=".5" r=".5"><stop offset="0" stop-color="#FFFFFF" stop-opacity=".95"/>'
        '<stop offset="1" stop-color="#FFFFFF" stop-opacity="0"/></radialGradient>'
        '<radialGradient id="shd" cx=".5" cy=".5" r=".5"><stop offset="0" stop-color="#000" stop-opacity=".55"/>'
        '<stop offset="1" stop-color="#000" stop-opacity="0"/></radialGradient>'
        '<radialGradient id="core" cx=".4" cy=".35" r=".7"><stop offset="0" stop-color="#2E3137"/>'
        '<stop offset="1" stop-color="#111214"/></radialGradient>'
        '<g id="ball"><ellipse cx="0" cy="29" rx="20" ry="5" fill="url(#shd)"/>'
        '<circle r="25" fill="url(#sph)"/><circle r="25" fill="url(#rim)"/>'
        '<ellipse cx="-8.5" cy="-11" rx="9" ry="5.5" fill="url(#spec)" transform="rotate(-32 -8.5 -11)"/></g>')
    centers = [226, 640, 1054]
    cy, rx, ry = 292, 168, 76
    tilts = [-11, 11, -11]
    durs = [42, 48, 42]
    N = 36  # samples per revolution

    def pose(phi):
        s = math.sin(phi)
        return rx * math.cos(phi), ry * s, 0.6 + 0.4 * (1 + s) / 2, 0.42 + 0.58 * (1 + s) / 2

    for ri, (title, col, items) in enumerate(ME["stack"]):
        ccx, tilt, dur = centers[ri], tilts[ri], durs[ri]
        d = 1 if ri % 2 == 0 else -1
        c.add(c.t(ccx, 150, title, "FM", 12.5, col, anchor="middle", ls=1.5),
              f'<rect x="{ccx - 18}" y="161" width="36" height="2" rx="1" fill="{col}" opacity=".7"/>')
        cb, cf = c.uid("cb"), c.uid("cf")
        c.defs.append(f'<clipPath id="{cb}"><rect x="-260" y="-260" width="520" height="260"/></clipPath>'
                      f'<clipPath id="{cf}"><rect x="-260" y="0" width="520" height="260"/></clipPath>')
        anim_items, still_items = [], []
        for k, slug in enumerate(items):
            phi0 = 2 * math.pi * k / len(items)
            fill = on_light(brand_hex(slug))
            inner = f'<use href="#ball"/>{c.use_logo(slug, 0, 0, 26, fill)}'
            x0_, y0_, s0_, o0_ = pose(phi0)
            still_items.append(f'<g transform="translate({n(x0_)} {n(y0_)})" opacity="{n(o0_)}">'
                               f'<g transform="rotate({-tilt})"><g transform="scale({n(s0_)})">{inner}</g></g></g>')
            if STATIC:
                continue
            tr, sc, op = [], [], []
            for j in range(N + 1):
                x, y, s, o = pose(phi0 + d * 2 * math.pi * j / N)
                tr.append(f"{n(x)},{n(y)}")
                sc.append(n(s))
                op.append(n(o))
            anim_items.append(
                f'<g transform="translate({n(x0_)} {n(y0_)})">'
                f'<animateTransform attributeName="transform" type="translate" values="{";".join(tr)}" '
                f'dur="{dur}s" repeatCount="indefinite"/>'
                f'<g opacity="{n(o0_)}"><animate attributeName="opacity" values="{";".join(op)}" dur="{dur}s" '
                f'repeatCount="indefinite"/><g transform="rotate({-tilt})"><g transform="scale({n(s0_)})">'
                f'<animateTransform attributeName="transform" type="scale" values="{";".join(sc)}" dur="{dur}s" '
                f'repeatCount="indefinite"/>{inner}</g></g></g></g>')
        track = (f'<ellipse rx="{rx + 16}" ry="{ry + 20}" fill="{col}" opacity=".04"/>'
                 f'<ellipse rx="{rx}" ry="{ry}" fill="none" stroke="#2C2F35" stroke-width="1.5" stroke-dasharray="3 6"/>')
        core = (f'<g transform="rotate({-tilt})"><circle r="44" fill="url(#core)" stroke="{col}" stroke-opacity=".55"/>'
                f'<circle r="36" fill="none" stroke="#2A2D33"/>'
                + c.t(0, 6, str(len(items)), "B8", 30, TEXT, anchor="middle")
                + c.t(0, 24, "TOOLS", "FM", 9.5, MUTED, anchor="middle", ls=1.5) + "</g>")

        def layer(items_markup):
            return (f'<g clip-path="url(#{cb})">{"".join(items_markup)}</g>{core}'
                    f'<g clip-path="url(#{cf})">{"".join(items_markup)}</g>')
        ring = c.motion(layer(anim_items), layer(still_items))
        c.add(f'<g transform="translate({ccx} {cy}) rotate({tilt})">{track}{ring}</g>')
    return c


# ============================================================================
# (4a) GitHub stats: isometric bars + rank coin
# ============================================================================

def exp_cdf(x):
    return 1 - 2 ** (-x)


def lognorm_cdf(x):
    return x / (1 + x)


def rank_of(D):
    """github-readme-stats style weighted percentile, clamped to S..B."""
    parts = [(2, exp_cdf(D["commits"] / 250)), (3, exp_cdf(D["prs"] / 50)), (1, exp_cdf(D["issues"] / 25)),
             (4, lognorm_cdf(D["stars"] / 50)), (1, lognorm_cdf(D["followers"] / 10))]
    tot = sum(w for w, _ in parts)
    p = (1 - sum(w * v for w, v in parts) / tot) * 100
    for th, lvl in [(1, "S"), (12.5, "A+"), (25, "A"), (37.5, "A-"), (50, "B+")]:
        if p <= th:
            return lvl, p
    return "B", p


def iso_bar(cx, fy, s, h, col):
    """Isometric prism standing on the floor point (cx, fy)."""
    a, b = s * 0.866, s * 0.5
    L, P, Rr, B = (cx - a, fy - b), (cx, fy), (cx + a, fy - b), (cx, fy - 2 * b)
    def up(p):
        return (p[0], p[1] - h)
    def poly(pts, f):
        return f'<polygon points="{" ".join(f"{n(x)},{n(y)}" for x, y in pts)}" fill="{f}"/>'
    return (poly([L, P, up(P), up(L)], col) + poly([P, Rr, up(Rr), up(P)], mix(col, "#000000", .3))
            + poly([up(P), up(Rr), up(B), up(L)], mix(col, "#FFFFFF", .28)))


def card_stats():
    D = DATA
    c = Card("04-stats", 630, 380, "GitHub stats with rank")
    c.data_card = True
    header(c, "GitHub Stats")
    metrics = [("COMMITS", D["commits"]), ("PRS", D["prs"]), ("ISSUES", D["issues"]), ("STARS", D["stars"]),
               ("REPOS", D["repos"]), ("CONTRIB", D["contributed"])]
    cols = [TANG, BUTTER, SAGE, BLUSH, "#FFB27A", "#C8E3A0"]
    vmax = max(v for _, v in metrics) or 1
    fy, s = 300, 22
    for i, (lab, v) in enumerate(metrics):
        x = 70 + i * 58
        h = 16 + 150 * math.log10(1 + v) / math.log10(1 + vmax)
        a, b = s * .866, s * .5
        cid = c.uid("bc")
        c.defs.append(f'<clipPath id="{cid}"><polygon points="{n(x - a - 1)},40 {n(x + a + 1)},40 {n(x + a + 1)},{n(fy - b)} '
                      f'{n(x)},{n(fy)} {n(x - a - 1)},{n(fy - b)}"/></clipPath>')
        plinth = (f'<polygon points="{n(x - a - 6)},{n(fy - b + 3)} {n(x)},{n(fy + 6)} {n(x + a + 6)},{n(fy - b + 3)} '
                  f'{n(x)},{n(fy - 2 * b - 0)}" fill="#1C1E22" stroke="#2A2D32"/>')
        delay = .2 + i * .12
        c.add(plinth,
              f'<g clip-path="url(#{cid})"><g class="bar" style="--h:{n(h + 2 * b)}px;animation-delay:{n(delay)}s">'
              f'{iso_bar(x, fy, s, h, cols[i])}</g></g>',
              f'<g class="pop" style="animation-delay:{n(delay + .75)}s">'
              + c.t(x, fy - 2 * b - h - 10, fmt_short(v), "B7", 16, TEXT, anchor="middle") + "</g>",
              c.t(x, fy + 32, lab, "FM", 10.5, MUTED, anchor="middle", ls=.5))
    c.anim(".bar{animation:bar 1.1s cubic-bezier(.2,.8,.2,1) both}@keyframes bar{from{transform:translateY(var(--h))}}"
           ".pop{transform-box:fill-box;transform-origin:50% 100%;animation:pop .5s cubic-bezier(.2,.9,.3,1.5) both}"
           "@keyframes pop{from{opacity:0;transform:scale(.3)}}")

    # rank coin
    lvl, p = rank_of(D)
    ccx, ccy, r = 512, 196, 62
    c.defs.append(
        '<radialGradient id="gold" cx=".38" cy=".32" r=".8"><stop offset="0" stop-color="#FFF3C4"/>'
        '<stop offset=".45" stop-color="#F6C453"/><stop offset=".85" stop-color="#C98A24"/>'
        '<stop offset="1" stop-color="#9A6417"/></radialGradient>'
        '<linearGradient id="goldedge" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#7A4E12"/>'
        '<stop offset=".5" stop-color="#C98A24"/><stop offset="1" stop-color="#6B430F"/></linearGradient>'
        f'<clipPath id="coinc"><circle cx="{ccx}" cy="{ccy}" r="{r}"/></clipPath>'
        '<linearGradient id="shine" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#FFF" stop-opacity="0"/>'
        '<stop offset=".5" stop-color="#FFF" stop-opacity=".7"/><stop offset="1" stop-color="#FFF" stop-opacity="0"/></linearGradient>')
    ls = c.fit(lvl, "B8", 54, 80)
    c.add(f'<ellipse cx="{ccx}" cy="{ccy + r + 16}" rx="{r - 10}" ry="7" fill="#000" opacity=".45"/>',
          f'<g class="coin" style="transform-origin:{ccx}px {ccy}px">'
          f'<circle cx="{ccx + 6}" cy="{ccy + 3}" r="{r}" fill="url(#goldedge)"/>'
          f'<circle cx="{ccx}" cy="{ccy}" r="{r}" fill="url(#gold)"/>'
          f'<circle cx="{ccx}" cy="{ccy}" r="{r - 9}" fill="none" stroke="#9A6417" stroke-opacity=".55" stroke-width="2"/>'
          f'<circle cx="{ccx}" cy="{ccy}" r="{r - 14}" fill="none" stroke="#FFF3C4" stroke-opacity=".5" stroke-dasharray="2 5"/>'
          + c.t(ccx + 1.5, ccy + ls * .36 + 1.5, lvl, "B8", ls, "#FFF3C4", anchor="middle", opacity=.6)
          + c.t(ccx, ccy + ls * .36, lvl, "B8", ls, "#5A3A0E", anchor="middle")
          + f'<g clip-path="url(#coinc)"><rect class="cshine" x="{ccx - r - 40}" y="{ccy - r}" width="34" '
            f'height="{2 * r}" fill="url(#shine)" transform="skewX(-18)" style="opacity:0"/></g></g>',
          c.t(ccx, ccy + r + 58, "RANK", "FM", 11, MUTED, anchor="middle", ls=2),
          c.t(ccx, ccy + r + 78, f"top {n(round(max(p, .1), 1))}%", "B7", 15, BUTTER, anchor="middle"))
    c.anim(".coin{animation:coin 6s cubic-bezier(.5,0,.5,1) infinite}"
           "@keyframes coin{0%,78%{transform:scaleX(1)}86%{transform:scaleX(.02)}94%,100%{transform:scaleX(1)}}"
           f".cshine{{animation:cshine 6s ease-in-out infinite}}"
           f"@keyframes cshine{{0%,20%{{transform:skewX(-18deg) translateX(0);opacity:0}}22%{{opacity:1}}"
           f"40%{{transform:skewX(-18deg) translateX({2 * r + 90}px);opacity:1}}41%,100%{{opacity:0}}}}")
    return c


# ============================================================================
# (4b) Languages: tilted 3D donut
# ============================================================================

def card_langs():
    D = DATA
    c = Card("04-languages", 630, 380, "Most used languages")
    c.data_card = True
    header(c, "Most Used Languages")
    langs = D["languages"]
    tot = sum(v for _, v in langs) or 1
    top = langs[:5]
    other = tot - sum(v for _, v in top)
    rows = [(k, v / tot) for k, v in top]
    if other > 0:
        rows.append(("Other", other / tot))
    cols = [TANG, BUTTER, SAGE, BLUSH, "#E8DCC8", "#5A5E66"]
    cx, cy, RX, RY, IX, IY, dep = 180, 214, 128, 72, 66, 37, 24

    def P(t, rx, ry, dy=0.0):
        return cx + rx * math.cos(t), cy + ry * math.sin(t) + dy

    def arc(t1, t2, rx, ry, dy=0.0, rev=False):
        """Path segment along the ellipse from t1 to t2 (sampled, robust for any span)."""
        steps = max(2, int(abs(t2 - t1) / 0.06))
        pts = [P(t1 + (t2 - t1) * i / steps, rx, ry, dy) for i in range(steps + 1)]
        if rev:
            pts = pts[::-1]
        return " ".join(f"{n(x)},{n(y)}" for x, y in pts)

    groups = []
    c.defs.append(f'<clipPath id="hole"><ellipse cx="{cx}" cy="{cy}" rx="{IX}" ry="{IY}"/></clipPath>')
    t = -math.pi / 2
    for i, (name, f) in enumerate(rows):
        t1, t2 = t, t + f * 2 * math.pi
        t = t2
        col = cols[i % len(cols)]
        parts = []
        # inner walls visible through the hole (far side: sin < 0)
        for a, b in [(max(t1, math.pi), min(t2, 2 * math.pi)), (max(t1, -math.pi), min(t2, 0))]:
            if b > a:
                parts.append(f'<polygon points="{arc(a, b, IX, IY)} {arc(a, b, IX, IY, dep, rev=True)}" '
                             f'fill="{mix(col, "#000000", .55)}" clip-path="url(#hole)"/>')
        # outer front walls (near side: sin > 0)
        for a, b in [(max(t1, 0), min(t2, math.pi)), (max(t1, 2 * math.pi), min(t2, 3 * math.pi))]:
            if b > a:
                parts.append(f'<polygon points="{arc(a, b, RX, RY)} {arc(a, b, RX, RY, dep, rev=True)}" '
                             f'fill="{mix(col, "#000000", .38)}"/>')
        top_face = (f'<polygon points="{arc(t1, t2, RX, RY)} {arc(t1, t2, IX, IY, rev=True)}" fill="{col}" '
                    f'stroke="{BG}" stroke-width="1.5" stroke-linejoin="round"/>')
        groups.append((i, parts, top_face))
    c.add(f'<ellipse cx="{cx}" cy="{cy + dep + 30}" rx="{RX + 6}" ry="{RY * .42}" fill="#000" opacity=".28"/>')
    # draw walls first for every slice, then the tops
    for layer in (1, 2):
        for i, parts, top_face in groups:
            lift = ' class="lift"' if i == 0 else ""
            inner = "".join(parts) if layer == 1 else top_face
            c.add(f'<g class="drop" style="animation-delay:{n(.2 + i * .14)}s"><g{lift}>{inner}</g></g>')
    c.anim(".drop{animation:drop .8s cubic-bezier(.2,.9,.3,1.3) both}"
           "@keyframes drop{from{opacity:0;transform:translateY(-46px)}}"
           ".lift{animation:lift 5s ease-in-out 1.6s infinite}"
           "@keyframes lift{0%,60%,100%{transform:translateY(0)}70%,88%{transform:translateY(-12px)}}")
    # legend
    lx, ly = 362, 118
    for i, (name, f) in enumerate(rows):
        y = ly + i * 40
        col = cols[i % len(cols)]
        bw = max(4, 200 * f / rows[0][1])
        c.add(f'<g class="rise" style="animation-delay:{n(.4 + i * .1)}s">'
              f'<rect x="{lx}" y="{y - 11}" width="12" height="12" rx="3.5" fill="{col}"/>'
              + c.t(lx + 22, y, name, "B5", 16.5, TEXT)
              + c.t(590, y, f"{f * 100:.1f}%", "FM", 13.5, MUTED, anchor="end")
              + f'<rect x="{lx + 22}" y="{y + 9}" width="206" height="4" rx="2" fill="#1E2024"/>'
              f'<rect x="{lx + 22}" y="{y + 9}" width="{n(bw)}" height="4" rx="2" fill="{col}" opacity=".85"/></g>')
    c.anim(".rise{animation:rise .9s cubic-bezier(.2,.8,.2,1) both}"
           "@keyframes rise{from{opacity:0;transform:translateY(12px)}}")
    return c


# ============================================================================
# (5) Streak
# ============================================================================

def card_streak():
    D = DATA
    st = D["streak"]
    c = Card("05-streak", 1280, 300, "Contribution streaks")
    c.data_card = True
    header(c, "Streak", f"since {date_long(st['first'])}")
    today = D["today"]

    def rng(a, b):
        if not a:
            return "no streak yet"
        return f"{date_label(a)}, {a.year} – " + ("Present" if b == today or b == today - dt.timedelta(days=1)
                                                  else f"{date_label(b)}, {b.year}")
    cols = [213, 640, 1067]
    c.add(f'<line x1="426" y1="100" x2="426" y2="266" stroke="{BORDER}"/>',
          f'<line x1="853" y1="100" x2="853" y2="266" stroke="{BORDER}"/>')
    # total
    x = cols[0]
    c.add(f'<g class="rise" style="animation-delay:.1s">'
          + c.t(x, 178, fmt_int(D["total_all"]), "B8", 54, TEXT, anchor="middle")
          + c.t(x, 232, "Total Contributions", "B7", 18, TANG, anchor="middle")
          + c.t(x, 260, f"{date_label(st['first'])}, {st['first'].year} – Present", "FM", 12.5, MUTED, anchor="middle")
          + "</g>")
    # current streak with ring and flame
    x, ry, rr = cols[1], 150, 48
    frac = st["current"] / max(st["longest"], 1)
    circ = 2 * math.pi * rr
    c.defs.append(f'<linearGradient id="sg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="{BUTTER}"/>'
                  f'<stop offset="1" stop-color="{TANG}"/></linearGradient>'
                  f'<linearGradient id="fl" x1="0" y1="1" x2="0" y2="0"><stop offset="0" stop-color="{TANG}"/>'
                  f'<stop offset=".7" stop-color="{BUTTER}"/><stop offset="1" stop-color="#FFF3C4"/></linearGradient>')
    off = circ * (1 - min(1, frac))
    c.add(f'<circle cx="{x}" cy="{ry}" r="{rr}" fill="none" stroke="#1E2024" stroke-width="9"/>',
          f'<circle class="ringp" cx="{x}" cy="{ry}" r="{rr}" fill="none" stroke="url(#sg)" stroke-width="9" '
          f'stroke-linecap="round" stroke-dasharray="{n(circ)}" stroke-dashoffset="{n(off)}" '
          f'transform="rotate(-90 {x} {ry})" style="--c:{n(circ)};--o:{n(off)}"/>',
          f'<circle cx="{x}" cy="{ry - rr}" r="19" fill="{BG}"/>',
          f'<g class="flame" style="transform-origin:{x}px {ry - rr + 12}px">'
          f'<path d="M{x} {ry - rr - 18}c7 8 13 13 13 21a13 13 0 0 1-26 0c0-5 3-9 6-12 0 5 2 7 4 8-1-6 0-11 3-17z" '
          f'fill="url(#fl)"/><path d="M{x} {ry - rr - 2}c3 3 6 6 6 10a6 6 0 0 1-12 0c0-3 3-6 6-10z" fill="#FFF3C4" '
          f'opacity=".9"/></g>',
          f'<g class="rise" style="animation-delay:.3s">'
          + c.t(x, ry + 13, str(st["current"]), "B8", 36, TEXT, anchor="middle") + "</g>",
          c.t(x, 232, "Current Streak", "B7", 18, BUTTER, anchor="middle"),
          c.t(x, 260, rng(*st["current_range"]) if st["current"] else "start one today", "FM", 12.5, MUTED,
              anchor="middle"))
    c.anim(".ringp{animation:ringp 1.6s cubic-bezier(.2,.8,.2,1) .3s both}"
           "@keyframes ringp{from{stroke-dashoffset:var(--c)}}"
           ".flame{animation:flame 1.4s ease-in-out infinite}"
           "@keyframes flame{0%,100%{transform:scale(1) skewX(0)}25%{transform:scale(1.06,1.1) skewX(-3deg)}"
           "50%{transform:scale(.97,1.02) skewX(2deg)}75%{transform:scale(1.04,1.08) skewX(-1deg)}}")
    # longest
    x = cols[2]
    lr = st["longest_range"]
    c.add(f'<g class="rise" style="animation-delay:.5s">'
          + c.t(x, 178, str(st["longest"]), "B8", 54, TEXT, anchor="middle")
          + c.t(x, 232, "Longest Streak", "B7", 18, SAGE, anchor="middle")
          + c.t(x, 260, rng(*lr) if lr[0] else "—", "FM", 12.5, MUTED, anchor="middle") + "</g>")
    c.anim(".rise{animation:rise .9s cubic-bezier(.2,.8,.2,1) both}"
           "@keyframes rise{from{opacity:0;transform:translateY(14px)}}")
    return c


# ============================================================================
# (6) Contribution Tetris
# ============================================================================

def card_tetris():
    D = DATA
    grid = D["grid"]
    c = Card("06-tetris", 1280, 440, "Contribution Tetris: the last year of contributions")
    c.data_card = True
    year_total = sum(cell[1] for col in grid for cell in col if cell)
    header(c, "Contribution Tetris", f"{fmt_int(year_total)} contributions in the last year")
    x0, y0, cs, st = 118, 204, 16, 20
    T = 16.0
    colx = [x0 + i * st for i in range(53)]
    # gantry
    rail_y = 120
    c.add(f'<rect x="56" y="{rail_y - 4}" width="1168" height="8" rx="3" fill="#2C2F34"/>',
          "".join(f'<circle cx="{x}" cy="{rail_y}" r="1.6" fill="#4A4E55"/>' for x in range(68, 1220, 24)),
          f'<path d="M62 {rail_y + 4}V350M1218 {rail_y + 4}V350" stroke="#2C2F34" stroke-width="6" stroke-linecap="round"/>',
          f'<path d="M62 {rail_y + 30}l16-22M1218 {rail_y + 30}l-16-22" stroke="#2C2F34" stroke-width="3"/>',
          f'<rect x="50" y="348" width="24" height="6" rx="2" fill="#2C2F34"/><rect x="1206" y="348" width="24" height="6" rx="2" fill="#2C2F34"/>')
    # empty slots
    slots = []
    for ci, col in enumerate(grid):
        for r, cell in enumerate(col):
            if cell:
                slots.append(f'<rect x="{colx[ci]}" y="{y0 + r * st}" width="{cs}" height="{cs}" rx="3.5" fill="#17191C"/>')
    c.add("".join(slots))
    # columns
    t_of = [0.3 + i * 0.14 for i in range(53)]
    c.defs.append(f'<clipPath id="drop"><rect x="0" y="186" width="1280" height="240"/></clipPath>')
    cols_markup = []
    busiest, bmax = None, -1
    for ci, col in enumerate(grid):
        cells = []
        for r, cell in enumerate(col):
            if not cell:
                continue
            d, v = cell
            if v > bmax:
                busiest, bmax = (ci, r, d, v), v
            cells.append(f'<rect class="cl" x="{colx[ci]}" y="{y0 + r * st}" width="{cs}" height="{cs}" rx="3.5" '
                         f'fill="{HEAT[heat_level(v)]}" style="animation-delay:{n(ci * .012 + r * .03)}s"/>')
        tc = t_of[ci]
        c.anim(f"@keyframes k{ci}{{0%,{pct(tc, T)}{{transform:translateY(-168px);animation-timing-function:cubic-bezier(.55,0,1,.45)}}"
               f"{pct(tc + .3, T)}{{transform:translateY(0);animation-timing-function:ease-out}}"
               f"{pct(tc + .4, T)}{{transform:translateY(-9px);animation-timing-function:ease-in}}"
               f"{pct(tc + .5, T)},{pct(14.2, T)}{{transform:translateY(0)}}"
               f"{pct(14.25, T)},100%{{transform:translateY(-168px)}}}}"
               f".k{ci}{{animation:k{ci} {n(T)}s linear infinite}}")
        cols_markup.append(f'<g class="k{ci}">{"".join(cells)}</g>')
    c.add('<g clip-path="url(#drop)">' + "".join(cols_markup) + "</g>")
    c.anim(".cl{transform-box:fill-box;transform-origin:center;animation:clr 16s ease-in-out infinite}"
           "@keyframes clr{0%,76%{transform:scale(1);opacity:1}79%{transform:scale(1.4);opacity:1}"
           "83%,99.9%{transform:scale(0);opacity:0}100%{transform:scale(1);opacity:1}}")
    # light sweep through the squares
    mask = "".join(f'<rect x="{colx[ci]}" y="{y0 + r * st}" width="{cs}" height="{cs}" rx="3.5" fill="#fff"/>'
                   for ci, col in enumerate(grid) for r, cell in enumerate(col) if cell)
    c.defs.append(f'<mask id="gm">{mask}</mask>'
                  '<linearGradient id="sw" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#FFF" stop-opacity="0"/>'
                  '<stop offset=".5" stop-color="#FFF8EC" stop-opacity=".75"/><stop offset="1" stop-color="#FFF" stop-opacity="0"/></linearGradient>')
    c.add(f'<g mask="url(#gm)"><rect class="sweep" x="-60" y="{y0 - 10}" width="160" height="160" fill="url(#sw)" '
          f'transform="skewX(-20)" style="opacity:0"/></g>')
    c.anim(".sweep{animation:sweep 16s linear infinite}"
           "@keyframes sweep{0%,51%{transform:skewX(-20deg) translateX(0);opacity:0}52%{opacity:1}"
           "70%{transform:skewX(-20deg) translateX(1400px);opacity:1}71%,100%{opacity:0}}")
    # today pulse
    last = None
    for ci in range(52, -1, -1):
        for r in range(6, -1, -1):
            if grid[ci][r]:
                last = (ci, r)
                break
        if last:
            break
    lx, ly = colx[last[0]] + cs / 2, y0 + last[1] * st + cs / 2
    c.add(f'<rect class="today" x="{n(lx - 11)}" y="{n(ly - 11)}" width="22" height="22" rx="6" fill="none" '
          f'stroke="{TANG}" stroke-width="2"/>')
    c.anim(".today{transform-box:fill-box;transform-origin:center;animation:today 1.6s ease-out infinite}"
           "@keyframes today{0%{transform:scale(.8);opacity:1}100%{transform:scale(1.5);opacity:0}}")
    # busiest-day tooltip
    if busiest and bmax > 0:
        ci, r, d, v = busiest
        label = f"{v} contributions · {date_label(d)}"
        tw = c.tw(label, "FM", 12.5) + 24
        bx = colx[ci] + cs / 2 - tw / 2
        bx = max(60, min(1220 - tw, bx))
        above = r >= 2
        by = y0 + r * st - 40 if above else y0 + r * st + cs + 10
        px = colx[ci] + cs / 2
        tip = (f'<path d="M{n(px - 6)} {n(by + 30)}l6 7 6-7z" fill="{TANG}"/>' if above
               else f'<path d="M{n(px - 6)} {n(by)}l6-7 6 7z" fill="{TANG}"/>')
        c.add(f'<g class="tip"><rect x="{n(bx)}" y="{n(by)}" width="{n(tw)}" height="30" rx="8" fill="{TANG}"/>{tip}'
              + c.t(bx + 12, by + 19.5, label, "FM", 12.5, INK) + "</g>")
        c.anim(".tip{animation:tip 16s ease-in-out infinite}"
               "@keyframes tip{0%,52%{opacity:0;transform:translateY(6px)}55%,74%{opacity:1;transform:translateY(0)}"
               "77%,100%{opacity:0;transform:translateY(6px)}}")
    # crane trolley
    xa, xb = colx[0] + cs / 2, colx[52] + cs / 2
    trolley = (f'<g class="crane" style="transform:translateX({n(xb - xa)}px)">'
               f'<rect x="{n(xa - 19)}" y="{rail_y - 13}" width="38" height="15" rx="4" fill="{BUTTER}"/>'
               f'<rect x="{n(xa - 19)}" y="{rail_y - 13}" width="38" height="4" rx="2" fill="#FFF0B8"/>'
               f'<circle cx="{n(xa - 10)}" cy="{rail_y + 5}" r="4" fill="#3A3D42" stroke="{BUTTER}" stroke-width="1.5"/>'
               f'<circle cx="{n(xa + 10)}" cy="{rail_y + 5}" r="4" fill="#3A3D42" stroke="{BUTTER}" stroke-width="1.5"/>'
               f'<line x1="{n(xa)}" y1="{rail_y + 2}" x2="{n(xa)}" y2="164" stroke="#8A857E" stroke-width="1.5" stroke-dasharray="3 2"/>'
               f'<rect x="{n(xa - 9)}" y="162" width="18" height="6" rx="2" fill="{BUTTER}"/>'
               f'<path d="M{n(xa - 8)} 168l-4 8 4 9M{n(xa + 8)} 168l4 8-4 9" fill="none" stroke="{BUTTER}" '
               f'stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>'
               f'<rect class="held" x="{n(xa - 8)}" y="170" width="16" height="16" rx="3.5" fill="{HEAT[4]}" style="opacity:0"/></g>')
    c.add(trolley)
    c.anim(f".crane{{animation:crane {n(T)}s linear infinite}}"
           f"@keyframes crane{{0%,{pct(t_of[0], T)}{{transform:translateX(0)}}"
           f"{pct(t_of[52], T)},{pct(12.4, T)}{{transform:translateX({n(xb - xa)}px);animation-timing-function:ease-in-out}}"
           f"{pct(15.6, T)},100%{{transform:translateX(0)}}}}"
           f".held{{animation:held {n(T)}s linear infinite}}"
           f"@keyframes held{{0%{{opacity:0}}{pct(.2, T)},{pct(t_of[52] + .1, T)}{{opacity:1}}{pct(t_of[52] + .3, T)},100%{{opacity:0}}}}")
    # labels
    for r, lab in [(1, "Mon"), (3, "Wed"), (5, "Fri")]:
        c.add(c.t(x0 - 12, y0 + r * st + 12, lab, "FM", 11.5, MUTED, anchor="end"))
    prev = None
    for ci, col in enumerate(grid):
        first = next((cell for cell in col if cell), None)
        if not first:
            continue
        m = first[0].month
        if m != prev and (ci == 0 or first[0].day <= 7) and ci < 51:
            c.add(c.t(colx[ci], y0 + 7 * st + 18, first[0].strftime("%b"), "FM", 11.5, MUTED))
        prev = m
    ly2 = 402
    c.add(c.t(x0, ly2 + 4, "drops in column by column, holds, then clears the year", "FM", 12, "#6F6A64"))
    lx2 = 1174 - 6 * 20 + 4
    c.add(c.t(lx2 - 10, ly2 + 4, "Less", "FM", 12, MUTED, anchor="end"),
          "".join(f'<rect x="{lx2 + i * 20}" y="{ly2 - 9}" width="16" height="16" rx="3.5" fill="{HEAT[i]}"/>'
                  for i in range(6)),
          c.t(lx2 + 6 * 20 + 6, ly2 + 4, "More", "FM", 12, MUTED))
    return c


# ============================================================================
# (7) Contribution activity: 3D extruded ribbon, last 60 days
# ============================================================================

def card_activity():
    D = DATA
    pts = D["last60"]
    c = Card("07-activity", 1280, 420, "Contribution activity over the last 60 days")
    c.data_card = True
    header(c, "Contribution Activity", "last 60 days")
    vmax = max(v for _, v in pts) or 1
    fy, Hm, ddx, ddy = 346, 172, 33, -22
    xs = [100 + i * (1040 / 59) for i in range(60)]
    hs = [max(2.0, Hm * v / vmax) for _, v in pts]
    c.defs.append(f'<linearGradient id="ff" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{TANG}" stop-opacity=".95"/>'
                  f'<stop offset="1" stop-color="#3A2414" stop-opacity=".35"/></linearGradient>')
    # floor grid
    def F(u, w):
        return 70 + u * 1100 + w * 66, 372 - w * 44
    floor = [F(0, 0), F(1, 0), F(1, 1), F(0, 1)]
    g = [f'<polygon points="{" ".join(f"{n(x)},{n(y)}" for x, y in floor)}" fill="#131518"/>']
    for k in range(5):
        a, b = F(0, k / 4), F(1, k / 4)
        g.append(f'<line x1="{n(a[0])}" y1="{n(a[1])}" x2="{n(b[0])}" y2="{n(b[1])}" stroke="#23262B"/>')
    for k in range(23):
        a, b = F(k / 22, 0), F(k / 22, 1)
        g.append(f'<line x1="{n(a[0])}" y1="{n(a[1])}" x2="{n(b[0])}" y2="{n(b[1])}" stroke="#1E2125"/>')
    c.add("".join(g))
    # value guides
    for frac in (0.5, 1.0):
        y = fy - Hm * frac
        c.add(f'<line x1="100" y1="{n(y)}" x2="1164" y2="{n(y)}" stroke="#23262B" stroke-dasharray="4 6"/>',
              c.t(88, y + 4, fmt_short(round(vmax * frac)), "FM", 11, MUTED, anchor="end"))
    c.add(c.t(88, fy + 4, "0", "FM", 11, MUTED, anchor="end"))
    # ribbon
    front = [(xs[i], fy - hs[i]) for i in range(60)]
    back = [(x + ddx, y + ddy) for x, y in front]
    roof = []
    for i in range(59):
        t = (hs[i] + hs[i + 1]) / 2 / Hm
        col = mix(BUTTER, TANG, min(1, t * 1.2))
        if hs[i + 1] < hs[i]:
            col = mix(col, "#000000", .12)
        q = [front[i], front[i + 1], back[i + 1], back[i]]
        roof.append(f'<polygon points="{" ".join(f"{n(x)},{n(y)}" for x, y in q)}" fill="{col}" stroke="{col}" '
                    f'stroke-width=".6" stroke-linejoin="round"/>')
    cap = [(xs[59], fy), front[59], back[59], (xs[59] + ddx, fy + ddy)]
    face = [(xs[0], fy)] + front + [(xs[59], fy)]
    ribbon = ("".join(roof)
              + f'<polygon points="{" ".join(f"{n(x)},{n(y)}" for x, y in cap)}" fill="#6B3B18"/>'
              + f'<polygon points="{" ".join(f"{n(x)},{n(y)}" for x, y in face)}" fill="url(#ff)"/>'
              + f'<polyline points="{" ".join(f"{n(x)},{n(y)}" for x, y in front)}" fill="none" stroke="#FFE2C7" '
                f'stroke-width="1.4" stroke-linejoin="round" opacity=".85"/>')
    c.add(f'<g class="ribbon">{ribbon}</g>')
    c.anim(".ribbon{transform-box:fill-box;transform-origin:50% 100%;animation:ribbon 1.5s cubic-bezier(.2,.8,.2,1) both}"
           "@keyframes ribbon{from{transform:scaleY(0)}}")
    # peak tag
    pi_ = max(range(60), key=lambda i: pts[i][1])
    px, py = (front[pi_][0] + back[pi_][0]) / 2, (front[pi_][1] + back[pi_][1]) / 2
    label = f"Peak · {pts[pi_][1]} on {date_label(pts[pi_][0])}"
    tw = c.tw(label, "FM", 12.5) + 24
    bx = max(100, min(1180 - tw, px - tw / 2))
    by = max(84, py - 54)
    c.add(f'<g class="rise" style="animation-delay:1.4s"><line x1="{n(px)}" y1="{n(by + 30)}" x2="{n(px)}" y2="{n(py - 6)}" '
          f'stroke="{BUTTER}" stroke-dasharray="2 3"/><rect x="{n(bx)}" y="{n(by)}" width="{n(tw)}" height="30" rx="8" '
          f'fill="#1A1C20" stroke="{BUTTER}"/>' + c.t(bx + 12, by + 19.5, label, "FM", 12.5, BUTTER) + "</g>")
    # dot riding the ridge
    ridge = " ".join(f"{'M' if i == 0 else 'L'}{n((front[i][0] + back[i][0]) / 2)} {n((front[i][1] + back[i][1]) / 2)}"
                     for i in range(60))
    dot = (f'<g><circle r="11" fill="{TANG}" opacity=".25"/><circle r="5.5" fill="#FFF3E2" stroke="{TANG}" stroke-width="2.5"/>'
           f'<animateMotion path="{ridge}" dur="10s" begin="1.6s" repeatCount="indefinite" calcMode="linear"/></g>')
    still = (f'<g transform="translate({n(px)} {n(py)})"><circle r="11" fill="{TANG}" opacity=".25"/>'
             f'<circle r="5.5" fill="#FFF3E2" stroke="{TANG}" stroke-width="2.5"/></g>')
    c.add(c.motion(dot, still))
    for i in range(0, 60, 10):
        c.add(c.t(xs[i], 396, date_label(pts[i][0]), "FM", 11.5, MUTED, anchor="middle"))
    c.add(c.t(xs[59], 396, "today", "FM", 11.5, TANG, anchor="middle"))
    c.anim(".rise{animation:rise .8s cubic-bezier(.2,.8,.2,1) both}"
           "@keyframes rise{from{opacity:0;transform:translateY(10px)}}")
    return c


# ============================================================================
# (8) Trophy cabinet
# ============================================================================
METALS = {
    "gold": ["#7A4E12", "#E9B949", "#FFF1B8", "#F2C14E", "#A86F1C", "#6E4610"],
    "silver": ["#55585E", "#BFC4CA", "#F6F8FA", "#C9CED4", "#7D828A", "#45484D"],
    "bronze": ["#5E3219", "#C27A45", "#F3C29A", "#CD8650", "#8A4E26", "#4E2914"],
}
METAL_TONE = {"gold": BUTTER, "silver": "#D5DAE0", "bronze": "#E39A62"}


def card_trophies():
    D = DATA
    c = Card("08-trophies", 1280, 452, "Trophy cabinet")
    c.data_card = True
    header(c, "Trophy Cabinet", "auto-ranked")
    spec = [("COMMITS", D["commits"], (100, 500, 2000)), ("STARS", D["stars"], (10, 50, 200)),
            ("PULL REQS", D["prs"], (10, 50, 200)), ("REPOS", D["repos"], (10, 30, 80)),
            ("FOLLOWERS", D["followers"], (10, 50, 200)), ("ISSUES", D["issues"], (5, 25, 100)),
            ("YEARS", D["years"], (2, 5, 10))]
    rows = []
    for lab, v, th in spec:
        lvl = sum(v >= t for t in th)
        lo = 0 if lvl == 0 else th[lvl - 1]
        prog = 1.0 if lvl == 3 else (v - lo) / (th[lvl] - lo)
        metal = ["bronze", "bronze", "silver", "gold"][lvl]
        rows.append((lvl, prog, lab, v, th, metal))
    rows.sort(key=lambda r: (-r[0], -r[1]))
    for m, stops in METALS.items():
        offs = [0, .22, .45, .6, .85, 1]
        c.defs.append(f'<linearGradient id="m-{m}" x1="0" y1="0" x2="1" y2="0">'
                      + "".join(f'<stop offset="{o}" stop-color="{s}"/>' for o, s in zip(offs, stops))
                      + "</linearGradient>")
    c.defs.append('<linearGradient id="spot" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#FFF4DA" stop-opacity=".2"/>'
                  '<stop offset="1" stop-color="#FFF4DA" stop-opacity="0"/></linearGradient>'
                  '<linearGradient id="ped" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#25282D"/>'
                  '<stop offset="1" stop-color="#141518"/></linearGradient>'
                  '<linearGradient id="band" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#FFF" stop-opacity="0"/>'
                  '<stop offset=".5" stop-color="#FFF" stop-opacity=".65"/><stop offset="1" stop-color="#FFF" stop-opacity="0"/></linearGradient>')
    ranks = ["C", "B", "A", "S"]
    for i, (lvl, prog, lab, v, th, metal) in enumerate(rows):
        cx = 124 + i * 172
        top = 150
        grad = f"url(#m-{metal})"
        tone = METAL_TONE[metal]
        bowl = (f"M{cx - 34} {top}H{cx + 34}C{cx + 34} {top + 40} {cx + 20} {top + 60} {cx + 9} {top + 66}"
                f"H{cx - 9}C{cx - 20} {top + 60} {cx - 34} {top + 40} {cx - 34} {top}Z")
        base = f"{cx - 16},{top + 84} {cx + 16},{top + 84} {cx + 24},{top + 98} {cx - 24},{top + 98}"
        sil = c.uid("ts")
        c.defs.append(f'<clipPath id="{sil}"><path d="{bowl}"/><rect x="{cx - 5}" y="{top + 64}" width="10" height="22"/>'
                      f'<polygon points="{base}"/><rect x="{cx - 28}" y="{top + 97}" width="56" height="10"/></clipPath>')
        dim = ' opacity=".7"' if lvl == 0 else ""
        rk = ranks[lvl]
        trophy = (
            f'<path d="M{cx - 32} {top + 10}C{cx - 58} {top + 8} {cx - 58} {top + 46} {cx - 20} {top + 52}" fill="none" '
            f'stroke="{grad}" stroke-width="6" stroke-linecap="round"/>'
            f'<path d="M{cx + 32} {top + 10}C{cx + 58} {top + 8} {cx + 58} {top + 46} {cx + 20} {top + 52}" fill="none" '
            f'stroke="{grad}" stroke-width="6" stroke-linecap="round"/>'
            f'<path d="{bowl}" fill="{grad}"/>'
            f'<rect x="{cx - 5}" y="{top + 64}" width="10" height="22" fill="{grad}"/>'
            f'<ellipse cx="{cx}" cy="{top + 76}" rx="9" ry="4" fill="{grad}"/>'
            f'<polygon points="{base}" fill="{grad}"/>'
            f'<rect x="{cx - 28}" y="{top + 97}" width="56" height="10" rx="2" fill="{grad}"/>'
            f'<ellipse cx="{cx}" cy="{top}" rx="34" ry="6" fill="{METALS[metal][2]}"/>'
            f'<ellipse cx="{cx}" cy="{top + .5}" rx="29" ry="3.8" fill="{METALS[metal][5]}"/>'
            + c.t(cx + 1, top + 43, rk, "B8", 24, METALS[metal][2], anchor="middle", opacity=.7)
            + c.t(cx, top + 42, rk, "B8", 24, METALS[metal][5], anchor="middle")
            + f'<g clip-path="url(#{sil})"><rect class="sheen" x="{cx - 70}" y="{top - 10}" width="18" height="130" '
              f'fill="url(#band)" style="animation-delay:{n(i * .35)}s"/></g>')
        c.add(f'<polygon points="{cx - 9},92 {cx + 9},92 {cx + 66},334 {cx - 66},334" fill="url(#spot)"/>',
              f'<rect x="{cx - 13}" y="84" width="26" height="8" rx="3" fill="#2E3136"/>',
              f'<ellipse class="shd" cx="{cx}" cy="332" rx="30" ry="5" fill="#000" opacity=".55" '
              f'style="animation-delay:{n(i * .4)}s"/>',
              f'<path d="M{cx - 62} 332V388A62 11 0 0 0 {cx + 62} 388V332Z" fill="url(#ped)"/>',
              f'<ellipse cx="{cx}" cy="332" rx="62" ry="11" fill="#2B2E34" stroke="#34373D"/>',
              f'<g class="flt" style="animation-delay:{n(i * .4)}s"{dim}>{trophy}</g>',
              c.t(cx, 362, lab, "FM", 10.5, MUTED, anchor="middle", ls=1.5),
              c.t(cx, 386, fmt_short(v) if lab != "YEARS" else n(v), "B7", 19, TEXT, anchor="middle"))
        bw = 116
        nxt = "max tier" if lvl == 3 else f"next {fmt_short(th[lvl])}"
        c.add(f'<rect x="{cx - bw / 2}" y="408" width="{bw}" height="6" rx="3" fill="#1E2024"/>',
              f'<rect class="grow" x="{cx - bw / 2}" y="408" width="{n(max(4, bw * min(1, prog)))}" height="6" rx="3" '
              f'fill="{tone}" style="animation-delay:{n(.4 + i * .1)}s"/>',
              c.t(cx, 432, nxt, "FM", 10.5, "#6F6A64", anchor="middle"))
    c.anim(".flt{animation:flt 4s ease-in-out infinite}@keyframes flt{0%,100%{transform:translateY(0)}50%{transform:translateY(-8px)}}"
           ".shd{transform-box:fill-box;transform-origin:center;animation:shd 4s ease-in-out infinite}"
           "@keyframes shd{0%,100%{transform:scale(1);opacity:.55}50%{transform:scale(.8);opacity:.35}}"
           ".sheen{animation:sheen 5s ease-in-out infinite}"
           "@keyframes sheen{0%,35%{transform:translateX(0)}75%,100%{transform:translateX(130px)}}"
           ".grow{transform-box:fill-box;transform-origin:0 50%;animation:grow 1.2s cubic-bezier(.2,.8,.2,1) both}"
           "@keyframes grow{from{transform:scaleX(0)}}")
    return c


# ============================================================================
# (9) Achievements: hexagon badges with drawn glyphs
# ============================================================================

def glyph(name, col):
    s = f'fill="none" stroke="{col}" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round"'
    f = f'fill="{col}"'
    key = name.lower()
    if "shark" in key:
        return (f'<path d="M-16 8C-10 6-4-2 2-16c2 9 6 17 14 24" {s}/>'
                f'<path d="M-20 14c4-3 8-3 12 0s8 3 12 0 8-3 12 0" {s}/>')
    if "starstruck" in key or "star" in key:
        pts = " ".join(f"{n(math.cos(math.radians(-90 + k * 36)) * (18 if k % 2 == 0 else 8))},"
                       f"{n(math.sin(math.radians(-90 + k * 36)) * (18 if k % 2 == 0 else 8))}" for k in range(10))
        return f'<polygon points="{pts}" {f}/>'
    if "quickdraw" in key:
        return (f'<circle cx="0" cy="3" r="14" {s}/><path d="M0 3V-5M0 3l6 5M-4-15h8M0-15v4M11-9l3-3" {s}/>')
    if "yolo" in key:
        return f'<path d="M4-18-10 3h9l-4 15L13-4H3z" {f}/>'
    if "pair" in key:
        return (f'<circle cx="-7" cy="-6" r="6" {s}/><circle cx="8" cy="-6" r="6" {s}/>'
                f'<path d="M-18 14c0-7 5-11 11-11s11 4 11 11M-2 3c3-2 5-2 10-2 6 0 11 4 11 11" {s}/>')
    if "galaxy" in key or "brain" in key:
        return (f'<ellipse rx="19" ry="7" transform="rotate(-25)" {s}/><ellipse rx="19" ry="7" transform="rotate(35)" {s}/>'
                f'<circle r="3.5" {f}/>')
    if "arctic" in key or "vault" in key:
        arms = "".join(f'<g transform="rotate({k * 60})"><path d="M0 0V-18M0-11l-5-5M0-11l5-5" {s}/></g>' for k in range(6))
        return arms
    if "sponsor" in key or "heart" in key:
        return f'<path d="M0 15C-16 5-18-4-14-10c4-6 11-5 14 1 3-6 10-7 14-1 4 6 2 15-14 25z" {f}/>'
    if "sourcerer" in key or "open" in key:
        return "".join(f'<circle cx="{n(math.cos(math.radians(k * 45)) * 14)}" cy="{n(math.sin(math.radians(k * 45)) * 14)}" '
                       f'r="{3.4 if k % 2 == 0 else 2.2}" {f}/>' for k in range(8)) + f'<circle r="4" {f}/>'
    if "mars" in key:
        return (f'<path d="M-18-12H18M0-12V-2" {s}/><rect x="-7" y="-2" width="14" height="12" rx="4" {s}/>'
                f'<path d="M-7 14h14" {s}/>')
    return f'<path d="M0-16 4-4 16 0 4 4 0 16-4 4-16 0-4-4z" {f}/>'


def card_achievements():
    D = DATA
    ach = D.get("achievements") or []
    c = Card("09-achievements", 1280, 330, "GitHub achievements")
    c.data_card = True
    c.sample = D.get("ach_sample", True)
    header(c, "GitHub Achievements", f"{len(ach)} unlocked")
    if not ach:
        c.add(c.t(640, 190, "Achievements will appear here after the first live run.", "B5", 18, MUTED, anchor="middle"))
        return c
    ach = ach[:9]
    sp = min(150, 1160 / len(ach))
    start = 640 - sp * (len(ach) - 1) / 2
    cy = 182
    for i, (name, tier) in enumerate(ach):
        cx = start + i * sp
        col = ACCENTS[i % 4]
        R1, R2 = 56, 45
        def hexpts(r):
            return " ".join(f"{n(math.cos(math.radians(-90 + k * 60)) * r)},{n(math.sin(math.radians(-90 + k * 60)) * r)}"
                            for k in range(6))
        gid = c.uid("hg")
        c.defs.append(f'<linearGradient id="{gid}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{col}"/>'
                      f'<stop offset="1" stop-color="{mix(col, "#000000", .45)}"/></linearGradient>')
        chip = ""
        if tier:
            chip = (f'<rect x="20" y="28" width="34" height="22" rx="11" fill="{BUTTER}" stroke="{BG}" stroke-width="3"/>'
                    + c.t(37, 43.5, tier, "FM", 12, INK, anchor="middle"))
        badge = (f'<polygon points="{hexpts(R1)}" fill="url(#{gid})"/>'
                 f'<polygon points="{hexpts(R2)}" fill="#15171A" stroke="{col}" stroke-opacity=".45"/>'
                 f'<polygon points="{hexpts(R2 - 6)}" fill="none" stroke="#24272C"/>'
                 f'{glyph(name, col)}')
        lines = c.wrap(name, "B5", 14.5, sp - 14, max_lines=2)
        label = "".join(c.t(cx, cy + 86 + j * 19, l, "B5", 14.5, TEXT, anchor="middle") for j, l in enumerate(lines))
        c.add(f'<g transform="translate({n(cx)} {cy})"><g class="spin-in" style="animation-delay:{n(.15 + i * .14)}s">'
              f'<g class="flip" style="animation-delay:{n(3 + i * 1.3)}s">{badge}</g>{chip}</g></g>', label)
    c.anim(".spin-in{animation:spinin 1s cubic-bezier(.2,.9,.3,1.2) both}"
           "@keyframes spinin{from{opacity:0;transform:rotate(-200deg) scale(.2)}}"
           ".flip{animation:flip 11s ease-in-out infinite}"
           "@keyframes flip{0%,86%{transform:scaleX(1)}91%{transform:scaleX(.03)}96%,100%{transform:scaleX(1)}}")
    return c


# ============================================================================
# (10) Competitive programming: LeetCode
# ============================================================================

def card_leetcode():
    lc = ME["leetcode"]
    c = Card("10-leetcode", 1280, 300, "Competitive programming: LeetCode")
    header(c, "Competitive Programming", f"leetcode.com/u/{lc['username']}")
    x, y, w, h = 40, 98, 1200, 170
    c.defs.append(f'<clipPath id="lcc"><rect x="{x}" y="{y}" width="{w}" height="{h}" rx="18"/></clipPath>'
                  '<linearGradient id="lcs" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#FFF" stop-opacity="0"/>'
                  '<stop offset=".5" stop-color="#FFF" stop-opacity=".45"/><stop offset="1" stop-color="#FFF" stop-opacity="0"/></linearGradient>'
                  f'<linearGradient id="lcbar" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="{INK}" stop-opacity="0"/>'
                  f'<stop offset=".5" stop-color="{INK}" stop-opacity=".75"/><stop offset="1" stop-color="{INK}" stop-opacity="0"/></linearGradient>')
    inner = [f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="18" fill="{TANG}"/>',
             f'<g opacity=".1" transform="rotate(-12 1090 {y + 90})">{c.use_logo("leetcode", 1090, y + 90, 230, INK)}</g>',
             f'<circle cx="{x + 56}" cy="{y + 52}" r="26" fill="{INK}"/>',
             c.use_logo("leetcode", x + 56, y + 52, 28, TANG),
             c.t(x + 98, y + 50, "LeetCode", "B8", 34, INK),
             c.t(x + 98, y + 76, f"@{lc['username']}", "FM", 15, INK, opacity=.72)]
    if lc.get("solved"):
        inner.append(c.t(x + w - 36, y + 56, f"{lc['solved']} solved", "B8", 34, INK, anchor="end"))
        bits = [(k.title(), lc.get(k)) for k in ("easy", "medium", "hard") if lc.get(k) is not None]
        if bits:
            inner.append(c.t(x + w - 36, y + 80, "  ·  ".join(f"{a} {b}" for a, b in bits), "FM", 13, INK,
                             anchor="end", opacity=.72))
        inner.append(f'<rect x="{x + 32}" y="{y + 112}" width="{w - 64}" height="10" rx="5" fill="{INK}" opacity=".14"/>'
                     f'<rect class="grow" x="{x + 32}" y="{y + 112}" width="{w - 64}" height="10" rx="5" fill="{INK}" opacity=".8"/>')
        cap = "Solving a little every day."
    else:
        inner.append(c.t(x + w - 36, y + 50, "in progress", "B8", 30, INK, anchor="end"))
        inner.append(c.t(x + w - 36, y + 76, "count goes public soon", "FM", 13, INK, anchor="end", opacity=.72))
        inner.append(f'<rect x="{x + 32}" y="{y + 112}" width="{w - 64}" height="10" rx="5" fill="{INK}" opacity=".14"/>'
                     f'<g clip-path="url(#lcc)"><rect class="indet" x="{x + 32}" y="{y + 112}" width="300" height="10" rx="5" '
                     f'fill="url(#lcbar)"/></g>')
        cap = "Solving problems daily — arrays, DP, graphs and whatever the contest throws at me."
    inner.append(c.t(x + 32, y + 148, cap, "B5", 15.5, INK, opacity=.78))
    inner.append(f'<g clip-path="url(#lcc)"><rect class="lshine" x="{x - 120}" y="{y}" width="90" height="{h}" '
                 f'fill="url(#lcs)" transform="skewX(-20)" style="opacity:0"/></g>')
    c.add(f'<g class="float">{"".join(inner)}</g>')
    c.anim(".float{animation:float 6s ease-in-out infinite}@keyframes float{0%,100%{transform:translateY(0)}50%{transform:translateY(-4px)}}"
           ".lshine{animation:lshine 7s ease-in-out infinite}"
           "@keyframes lshine{0%,55%{transform:skewX(-20deg) translateX(0);opacity:0}57%{opacity:1}"
           "80%{transform:skewX(-20deg) translateX(1500px);opacity:1}81%,100%{opacity:0}}"
           f".indet{{animation:indet 3.2s ease-in-out infinite alternate}}@keyframes indet{{from{{transform:translateX(0)}}"
           f"to{{transform:translateX({w - 64 - 300}px)}}}}"
           ".grow{transform-box:fill-box;transform-origin:0 50%;animation:grow 1.4s cubic-bezier(.2,.8,.2,1) both}"
           "@keyframes grow{from{transform:scaleX(0)}}")
    return c


# ============================================================================
# (11) Project cards (one SVG each so each can be wrapped in a link)
# ============================================================================

def card_project(k, p):
    meta = DATA["repo_meta"].get(p["repo"], {})
    desc = meta.get("desc") or p["desc"]
    lang = meta.get("lang") or p["lang"]
    stars = meta.get("stars")
    col = p["color"]
    c = Card(f"11-project-{k + 1}", 630, 230, f"Project: {p['repo']}", frame=col, border=None)
    c.defs.append('<linearGradient id="ps" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#FFF" stop-opacity="0"/>'
                  '<stop offset=".5" stop-color="#FFF" stop-opacity=".4"/><stop offset="1" stop-color="#FFF" stop-opacity="0"/></linearGradient>')
    wm = p["tech"][0]
    c.add(f'<g opacity=".08">{c.use_logo(wm, 548, 168, 170, INK)}</g>')
    # repo glyph
    c.add(f'<path d="M36 40h14a4 4 0 0 1 4 4v20H40a4 4 0 0 0-4 4z M36 40v28" fill="none" stroke="{INK}" stroke-width="2.2" '
          f'stroke-linejoin="round"/><path d="M40 64v6l3-2 3 2v-6" fill="{INK}"/>')
    ns = c.fit(p["repo"], "B7", 26, 420)
    c.add(c.t(68, 64, p["repo"], "B7", ns, INK))
    px = 68 + c.tw(p["repo"], "B7", ns) + 14
    pw = c.tw("Public", "FM", 12) + 18
    c.add(f'<rect x="{n(px)}" y="46" width="{n(pw)}" height="24" rx="12" fill="none" stroke="{INK}" stroke-opacity=".45"/>',
          c.t(px + 9, 62.5, "Public", "FM", 12, INK, opacity=.75))
    for j, line in enumerate(c.wrap(desc, "B5", 17.5, 560, max_lines=2)):
        c.add(c.t(36, 112 + j * 26, line, "B5", 17.5, INK, opacity=.86))
    # language pill + tech chips
    lw = c.tw(lang, "FM", 13) + 40
    c.add(f'<rect x="36" y="168" width="{n(lw)}" height="32" rx="16" fill="{INK}" fill-opacity=".1" stroke="{INK}" stroke-opacity=".25"/>'
          f'<circle cx="54" cy="184" r="6" fill="{INK}"/>' + c.t(68, 188.5, lang, "FM", 13, INK))
    x = 36 + lw + 12
    for slug in p["tech"]:
        c.add(f'<circle cx="{n(x + 16)}" cy="184" r="16" fill="#F7F2EA"/>',
              c.use_logo(slug, x + 16, 184, 18, on_light(brand_hex(slug))))
        x += 40
    if stars is not None:
        star = " ".join(f"{n(594 - 30 + math.cos(math.radians(-90 + k * 36)) * (8 if k % 2 == 0 else 3.4))},"
                        f"{n(184 + math.sin(math.radians(-90 + k * 36)) * (8 if k % 2 == 0 else 3.4))}" for k in range(10))
        c.add(f'<polygon points="{star}" fill="{INK}"/>', c.t(594, 189, str(stars), "FM", 14, INK, anchor="end"))
    c.add(f'<rect class="pshine" x="-140" y="0" width="90" height="230" fill="url(#ps)" transform="skewX(-20)" style="opacity:0;'
          f'animation-delay:{n(k * 1.1)}s"/>')
    c.anim(".pshine{animation:pshine 8s ease-in-out infinite}"
           "@keyframes pshine{0%,60%{transform:skewX(-20deg) translateX(0);opacity:0}62%{opacity:1}"
           "85%{transform:skewX(-20deg) translateX(900px);opacity:1}86%,100%{opacity:0}}")
    return c


# ============================================================================
# (12) Link buttons and footer
# ============================================================================

def card_button(k, label, slug):
    c = Card(f"12-link-{k + 1}-{label.lower()}", 260, 80, f"{label} link")
    lw = c.tw(label, "B7", 20)
    total = 28 + 12 + lw
    x0 = (260 - total) / 2
    col = on_dark(brand_hex(slug)) if slug not in MONOGRAMS else brand_hex(slug)
    c.defs.append(f'<linearGradient id="ul" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="{TANG}" stop-opacity="0"/>'
                  f'<stop offset=".5" stop-color="{BUTTER}"/><stop offset="1" stop-color="{TANG}" stop-opacity="0"/></linearGradient>'
                  '<filter id="gl" x="-20%" y="-300%" width="140%" height="700%"><feGaussianBlur stdDeviation="3"/></filter>')
    c.add(c.use_logo(slug, x0 + 14, 38, 26, col),
          c.t(x0 + 40, 45, label, "B7", 20, TEXT),
          f'<rect class="glow" x="40" y="62" width="180" height="4" rx="2" fill="url(#ul)" filter="url(#gl)" '
          f'style="animation-delay:{n(k * .4)}s"/>',
          f'<rect class="line" x="40" y="63" width="180" height="2" rx="1" fill="url(#ul)" style="animation-delay:{n(k * .4)}s"/>')
    c.anim(".glow{animation:glow 3s ease-in-out infinite}@keyframes glow{0%,100%{opacity:.35}50%{opacity:1}}"
           ".line{transform-box:fill-box;transform-origin:center;animation:line 3s ease-in-out infinite}"
           "@keyframes line{0%,100%{transform:scaleX(.55)}50%{transform:scaleX(1)}}")
    return c


def card_footer():
    c = Card("13-footer", 1280, 130, "Footer")
    msg = ME["footer"]
    size = 21
    W = c.tw(msg, "FM", size)
    pre = "$ "
    pw = c.tw(pre, "FM", size)
    x0 = 640 - (W + pw) / 2
    xr = x0 + pw
    T = 12.0
    steps = len(msg)
    cw = c.tw("M", "FM", size)
    c.add(f'<line x1="540" y1="38" x2="740" y2="38" stroke="{BORDER}"/>',
          c.t(x0, 82, pre, "FM", size, TANG), c.t(xr, 82, msg, "FM", size, TEXT),
          f'<g class="ft" style="transform:translateX({n(W)}px)"><rect x="{n(xr)}" y="58" width="{n(W + 40)}" height="34" fill="{BG}"/>'
          f'<rect class="blink" x="{n(xr + 1)}" y="62" width="{n(cw * .6)}" height="25" rx="2" fill="{TANG}"/></g>')
    c.anim(f".ft{{animation:ft {n(T)}s linear infinite}}"
           f"@keyframes ft{{0%,{pct(.6, T)}{{transform:translateX(0);animation-timing-function:steps({steps},end)}}"
           f"{pct(4.2, T)},{pct(9.6, T)}{{transform:translateX({n(W)}px);animation-timing-function:steps({steps},end)}}"
           f"{pct(10.8, T)},100%{{transform:translateX(0)}}}}"
           ".blink{animation:blink 1s steps(1,end) infinite}@keyframes blink{50%{opacity:0}}")
    return c


# ============================================================================
# main
# ============================================================================

def main():
    print("fonts")
    FONTS.update(load_fonts())
    print("icons")
    load_icons()
    print("data")
    DATA.update(build_data())
    src = "SAMPLE" if DATA["sample"] else "live GitHub API"
    print(f"  data source: {src}; avatar: {'sample' if DATA['avatar_sample'] else 'github'}; "
          f"achievements: {'sample' if DATA['ach_sample'] else 'github'}")
    print("cards" + (" (STATIC)" if STATIC else ""))
    OUT.mkdir(parents=True, exist_ok=True)
    for old in OUT.glob("*.svg"):
        old.unlink()
    head = card_header()
    cards = [head, card_about(head.avatar_b64), card_stack(), card_stats(), card_langs(), card_streak(),
             card_tetris(), card_activity(), card_trophies(), card_achievements(), card_leetcode()]
    cards += [card_project(k, p) for k, p in enumerate(ME["projects"])]
    cards += [card_button(k, label, slug) for k, (label, slug) in enumerate(ME["links"])]
    cards.append(card_footer())
    for c in cards:
        c.save()


if __name__ == "__main__":
    main()
