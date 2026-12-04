#!/usr/bin/env python3
"""Live reliability probe for a GitHub profile README.

Warms each target up (free tiers sleep), sends N timed requests, appends the
result to data/history.json and redraws assets/live-status.svg.
Standard library only. Redirects are NOT followed, so a 302 counts as a 302.
"""
import datetime
import json
import math
import os
import time
import urllib.error
import urllib.request
from urllib.parse import urlparse
from xml.sax.saxutils import escape

ROOT = os.environ.get("PROFILE_ROOT", os.getcwd())
CFG = os.environ.get("PROBE_CFG", os.path.join(ROOT, ".github/probe/targets.json"))
HIST = os.path.join(ROOT, "data/history.json")
OUT = os.path.join(ROOT, "assets/live-status.svg")
KEEP = 120
SLEEP = float(os.environ.get("PROBE_SLEEP", "0.25"))

BG, CARD, BORDER = "#0b0c18", "#11132a", "#312e81"
TXT, DIM, VIO, GRN, AMB, RED = "#c7d2fe", "#94a3b8", "#a78bfa", "#6ee7b7", "#fbbf24", "#f87171"
FONT = "ui-monospace,SFMono-Regular,Menlo,Consolas,'Liberation Mono',monospace"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


OPENER = urllib.request.build_opener(NoRedirect)


def hit(url, timeout=30):
    started = time.perf_counter()
    req = urllib.request.Request(url, headers={"User-Agent": "profile-readme-probe/1.0"})
    try:
        with OPENER.open(req, timeout=timeout) as resp:
            code = resp.status
            resp.read(1024)
    except urllib.error.HTTPError as err:
        code = err.code
    except Exception:
        return None, None
    return code, (time.perf_counter() - started) * 1000


def pct(sorted_vals, p):
    if not sorted_vals:
        return None
    idx = max(0, math.ceil(p / 100 * len(sorted_vals)) - 1)
    return sorted_vals[idx]


def probe(target, n):
    if "REPLACE_ME" in target["url"]:
        return None
    for _ in range(3):  # warm-up, excluded from the numbers
        code, _ms = hit(target["url"], timeout=60)
        if code is not None:
            break
        time.sleep(5)
    expect = set(target.get("expect", [200]))
    ok, lat = 0, []
    for _ in range(n):
        code, ms = hit(target["url"])
        if code in expect:
            ok += 1
            lat.append(ms)
        time.sleep(SLEEP)
    lat.sort()
    return {
        "t": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
        "ok": round(100 * ok / n, 1),
        "p50": round(pct(lat, 50)) if lat else None,
        "p95": round(pct(lat, 95)) if lat else None,
    }


def fmt_ms(v):
    if v is None:
        return "n/a"
    return f"{v / 1000:.2f} s" if v >= 1000 else f"{v} ms"


def sparkline(values, x, y, w, h):
    vals = [v for v in values if v is not None][-30:]
    if len(vals) < 2:
        return f'<text x="{x}" y="{y + h / 2}" font-size="11" fill="{DIM}">collecting history...</text>'
    lo, hi = min(vals), max(vals)
    span = (hi - lo) or 1
    pts = []
    for i, v in enumerate(vals):
        px = x + w * i / (len(vals) - 1)
        py = y + h - (v - lo) / span * h
        pts.append(f"{px:.1f},{py:.1f}")
    return (f'<polyline points="{" ".join(pts)}" fill="none" stroke="{VIO}" stroke-width="2" '
            f'stroke-linejoin="round" pathLength="1" stroke-dasharray="1" stroke-dashoffset="1">'
            f'<animate attributeName="stroke-dashoffset" values="1;0;0" keyTimes="0;0.3;1" dur="8s" repeatCount="indefinite"/></polyline>'
            f'<circle cx="{pts[-1].split(",")[0]}" cy="{pts[-1].split(",")[1]}" r="3.5" fill="{VIO}"/>')


def render(cfg, history, latest):
    rows = cfg["targets"]
    rh = 104
    H = 92 + rh * len(rows) + 40
    W = 900
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" font-family="{FONT}">',
           f'<rect x="0.5" y="0.5" width="{W - 1}" height="{H - 1}" rx="14" fill="{BG}" stroke="{BORDER}"/>',
           f'<text x="30" y="38" font-size="15" fill="{TXT}">$ probe --targets {len(rows)} --every 6h</text>',
           f'<text x="30" y="58" font-size="12" fill="{DIM}">this panel is rewritten by a GitHub Action. nobody edits these numbers by hand.</text>']
    for i, t in enumerate(rows):
        y0 = 84 + i * rh
        series = history.get(t["name"], [])
        cur = latest.get(t["name"])
        host = urlparse(t["url"]).netloc if "REPLACE_ME" not in t["url"] else "not configured yet"
        out.append(f'<rect x="20" y="{y0}" width="{W - 40}" height="{rh - 12}" rx="10" fill="{CARD}" stroke="{BORDER}"/>')
        if cur is None and not series:
            out.append(f'<circle cx="46" cy="{y0 + 30}" r="6" fill="{AMB}"/>'
                       f'<text x="62" y="{y0 + 35}" font-size="16" font-weight="700" fill="{TXT}">{escape(t["name"])}</text>'
                       f'<text x="46" y="{y0 + 66}" font-size="12" fill="{AMB}">not configured: set the url in .github/probe/targets.json</text>')
            continue
        last = cur or series[-1]
        okv, p95 = last["ok"], last["p95"]
        if okv < 90:
            status, col = "DOWN", RED
        elif p95 is not None and p95 > t.get("slow_ms", 1000):
            status, col = "SLOW", AMB
        else:
            status, col = "UP", GRN
        recent = series[-30:]
        uptime = (100 * sum(1 for r in recent if r["ok"] >= 90) / len(recent)) if recent else okv
        out.append(f'<circle cx="46" cy="{y0 + 30}" r="6" fill="{col}"><animate attributeName="opacity" values="1;0.3;1" dur="2s" repeatCount="indefinite"/></circle>'
                   f'<text x="62" y="{y0 + 35}" font-size="16" font-weight="700" fill="{TXT}">{escape(t["name"])}</text>'
                   f'<text x="46" y="{y0 + 58}" font-size="12" font-weight="700" fill="{col}">{status}</text>'
                   f'<text x="88" y="{y0 + 58}" font-size="11" fill="{DIM}">{escape(host)}</text>')
        for x, lab, val in ((330, "SUCCESS", f"{okv:g}%"), (440, "P50", fmt_ms(last["p50"])), (545, "P95", fmt_ms(p95))):
            out.append(f'<text x="{x}" y="{y0 + 30}" font-size="10" letter-spacing="2" fill="{DIM}">{lab}</text>'
                       f'<text x="{x}" y="{y0 + 54}" font-size="20" font-weight="700" fill="{TXT}">{val}</text>')
        out.append(f'<text x="330" y="{y0 + 74}" font-size="11" fill="{DIM}">uptime over last {len(recent)} runs: {uptime:.1f}%</text>')
        out.append(f'<text x="690" y="{y0 + 24}" font-size="10" letter-spacing="2" fill="{DIM}">P95 TREND</text>')
        out.append(sparkline([r["p95"] for r in series], 690, y0 + 34, 160, 34))
    fy = H - 14
    out.append(f'<text x="30" y="{fy}" font-size="11" fill="{DIM}">last run {now} | {cfg.get("requests_per_run", 20)} requests per target after warm-up | measured from a GitHub runner</text>')
    out.append("</svg>")
    return "\n".join(out) + "\n"


def main():
    cfg = json.load(open(CFG))
    n = int(os.environ.get("PROBE_N", cfg.get("requests_per_run", 20)))
    history = json.load(open(HIST)) if os.path.exists(HIST) else {}
    latest = {}
    for t in cfg["targets"]:
        res = probe(t, n)
        if res:
            latest[t["name"]] = res
            history.setdefault(t["name"], []).append(res)
            history[t["name"]] = history[t["name"]][-KEEP:]
            print(f'{t["name"]}: ok={res["ok"]}% p50={res["p50"]} p95={res["p95"]}')
        else:
            print(f'{t["name"]}: not configured, skipped')
    os.makedirs(os.path.dirname(HIST), exist_ok=True)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(history, open(HIST, "w"), indent=1)
    open(OUT, "w").write(render(cfg, history, latest))


if __name__ == "__main__":
    main()
