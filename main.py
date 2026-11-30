#!/usr/bin/env python3
"""Daily NSE 52-week High/Low content generator.

Fetches NSE data -> builds email text/HTML + 2 WhatsApp images + caption -> saves them
in the repo (latest/ and images/) -> pings YOU on Telegram / email to review.
It never sends anything to clients; your team does that from WebEngage.

Usage:  python main.py [--demo] [--force]
"""
import argparse, datetime as dt, logging, os, smtplib, ssl, sys, time, traceback
from email.message import EmailMessage
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from jinja2 import Environment, FileSystemLoader
from PIL import Image, ImageDraw, ImageFont

BASE = Path(__file__).parent
LATEST, IMAGES = BASE / "latest", BASE / "images"
ASSETS = BASE / "assets"
IST = ZoneInfo("Asia/Kolkata")
BRAND_DEFAULT = "SMC Global Securities Ltd"
CARD_DISCLAIMER = ("SMC Global Securities Ltd | CIN: L74899DL1994PLC063609 | SEBI Reg. No. INZ000199438 | "
    "Member: NSE (07714), BSE (470), MSEI (1002), MCX (8200) & NCDEX (00021) | SMC Research Analyst Registration - INH100001849. "
    "Source: NSE India. For information only; not investment advice. Please consult your advisor before investing. Disclaimer: Investment in securities market are subject to market risks. "
    "Read all the related documents carefully before investing. www.smctradeonline.com/disclaimer")
TOP_N = 10
KEEP_DAYS = 45
log = logging.getLogger("w52")

# ------------------------------------------------------------- trading day
def is_trading_day(d: dt.date) -> bool:
    if d.weekday() >= 5:
        return False
    f = BASE / "holidays.txt"
    if f.exists():
        hol = {l.split("#")[0].strip() for l in f.read_text().splitlines()}
        if d.isoformat() in hol:
            return False
    return True

# -------------------------------------------------------------------- data
NSE_HOME = "https://www.nseindia.com"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": NSE_HOME + "/market-data/52-week-high-equity-market",
}
ENDPOINTS = {
    "high": NSE_HOME + "/api/live-analysis-data-52weekhighstock",
    "low": NSE_HOME + "/api/live-analysis-data-52weeklowstock",
}

def _norm(r: dict) -> dict:
    g = lambda *k: next((r[x] for x in k if r.get(x) not in (None, "")), None)
    f = lambda v: float(str(v).replace(",", "")) if v is not None else None
    return {
        "symbol": g("symbol"), "name": g("companyName", "comapnyName", "symbol"),
        "ltp": f(g("ltp", "lastPrice")), "pchg": f(g("pChange", "perChange")),
        "level": f(g("new52WHL")), "prev_level": f(g("prev52WHL")),
        "series": g("series") or "EQ",
    }

def fetch_nse_direct():
    s = requests.Session(); s.headers.update(HEADERS)
    s.get(NSE_HOME, timeout=25)                       # warm-up to receive cookies
    out = {}
    for k, url in ENDPOINTS.items():
        for attempt in range(4):
            resp = s.get(url, timeout=25)
            if resp.ok:
                j = resp.json()
                out[k] = j.get("data", j) if isinstance(j, dict) else j
                break
            time.sleep(3 * (attempt + 1))
        else:
            raise RuntimeError(f"NSE {k} endpoint failed: HTTP {resp.status_code}")
    return out["high"], out["low"]

def fetch_nsetools():
    from nsetools import Nse
    n = Nse()
    return n.get_52_week_high(), n.get_52_week_low()

def demo_data():
    import random; random.seed(7)
    names = ["Reliance Industries","HDFC Bank","Infosys","Tata Motors","Bharti Airtel","ITC","L&T",
             "Sun Pharma","Titan Company","Bajaj Finance","Axis Bank","Maruti Suzuki"]
    def mk(n, up):
        p = random.uniform(300, 4000); c = random.uniform(.4, 6.5) * (1 if up else -1)
        return {"symbol": n.split()[0].upper(), "companyName": n, "ltp": round(p, 2), "pChange": round(c, 2),
                "new52WHL": round(p * (1.01 if up else .99), 2), "prev52WHL": round(p * (.97 if up else 1.03), 2),
                "series": "EQ"}
    return [mk(n, True) for n in names], [mk(n, False) for n in names[::-1]]

def get_lists(demo=False):
    if demo:
        hi, lo = demo_data()
    else:
        try:
            hi, lo = fetch_nse_direct()
        except Exception as e:
            log.warning("direct NSE fetch failed (%s); trying nsetools", e)
            hi, lo = fetch_nsetools()
    ok = lambda x: x["symbol"] and x["series"] == "EQ" and x["pchg"] is not None
    hi = [x for x in map(_norm, hi) if ok(x)]
    lo = [x for x in map(_norm, lo) if ok(x)]
    hi.sort(key=lambda x: x["pchg"], reverse=True)    # strongest movers among new highs
    lo.sort(key=lambda x: x["pchg"])                  # weakest movers among new lows
    return hi[:TOP_N], lo[:TOP_N], len(hi), len(lo)

# --------------------------------------------------------------- rendering
def render_texts(ctx):
    env = Environment(loader=FileSystemLoader(BASE / "templates"), autoescape=False)
    env.filters["inr"] = lambda v: f"{v:,.2f}"
    env.filters["pct"] = lambda v: f"{v:+.2f}%"
    txt = env.get_template("email.txt.j2").render(**ctx)
    wa = env.get_template("whatsapp_caption.txt.j2").render(**ctx)
    env.autoescape = True
    html = env.get_template("email.html.j2").render(**ctx)
    return txt, html, wa

def _font(size, bold=False):
    for p in ("/usr/share/fonts/truetype/dejavu/DejaVuSans%s.ttf" % ("-Bold" if bold else ""),
              "/Library/Fonts/Arial%s.ttf" % (" Bold" if bold else ""),
              "C:/Windows/Fonts/%s.ttf" % ("arialbd" if bold else "arial")):
        if os.path.exists(p):
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()

def _wrap(d, text, font, width):
    lines, cur = [], ""
    for w in text.split():
        t = (cur + " " + w).strip()
        if d.textlength(t, font=font) <= width: cur = t
        else: lines.append(cur); cur = w
    return lines + [cur]

def render_card(kind, rows, total, date_str, path):
    """1080x1350 PNG (4:5), dark theme -> white SMC logo, disclaimer footer."""
    W, H = 1080, 1350
    up = kind == "high"
    accent = (22, 163, 74) if up else (220, 38, 38)
    bg, panel, ink, mute = (11, 18, 32), (20, 30, 50), (240, 244, 250), (140, 155, 180)
    im = Image.new("RGB", (W, H), bg); d = ImageDraw.Draw(im)
    d.rectangle([0, 0, W, 14], fill=accent)
    logo = Image.open(ASSETS / "smc-logo-white.png").convert("RGBA")
    lw = 300; logo = logo.resize((lw, round(logo.height * lw / logo.width)), Image.LANCZOS)
    im.paste(logo, (W - 60 - lw, 52), logo)
    d.text((60, 60), "52-WEEK " + ("HIGH" if up else "LOW"), font=_font(58, True), fill=accent)
    d.text((60, 140), f"Top {len(rows)} NSE stocks  |  {date_str}", font=_font(32), fill=ink)
    d.text((60, 190), f"{total} stocks hit a fresh 52-week {'high' if up else 'low'}", font=_font(26), fill=mute)
    y = 250
    for x, t in ((60, "#  STOCK"), (640, "LTP (Rs)"), (780, "CHG %"), (910, "52W LVL")):
        d.text((x, y), t, font=_font(22, True), fill=mute)
    y += 40; rh = 88
    for i, r in enumerate(rows, 1):
        d.rounded_rectangle([40, y, W - 40, y + rh - 10], 14, fill=panel)
        d.text((62, y + 22), f"{i:02d}", font=_font(26, True), fill=mute)
        d.text((120, y + 10), r["symbol"][:14], font=_font(29, True), fill=ink)
        d.text((120, y + 46), (r["name"] or "")[:28], font=_font(18), fill=mute)
        d.text((640, y + 24), f"{r['ltp']:,.2f}" if r["ltp"] else "-", font=_font(26), fill=ink)
        c = (22, 163, 74) if r["pchg"] >= 0 else (239, 68, 68)
        d.text((780, y + 24), f"{r['pchg']:+.2f}%", font=_font(26, True), fill=c)
        d.text((910, y + 24), f"{r['level']:,.0f}" if r["level"] else "-", font=_font(24), fill=ink)
        y += rh
    # footer: divider + disclaimer
    fy = 1186
    d.line([60, fy, W - 60, fy], fill=(40, 55, 85), width=2)
    f = _font(17); ty = fy + 16
    for ln in _wrap(d, CARD_DISCLAIMER, f, W - 120):
        d.text((60, ty), ln, font=f, fill=mute); ty += 24
    im.save(path, "PNG", optimize=True)

# ----------------------------------------------------------- notifications
def telegram(text, images=()):
    tok, chat = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if not (tok and chat):
        return
    api = f"https://api.telegram.org/bot{tok}"
    if not images:
        requests.post(f"{api}/sendMessage", data={"chat_id": chat, "text": text[:4000]}, timeout=30)
        return
    for p in images:
        with Path(p).open("rb") as fh:
            requests.post(f"{api}/sendPhoto", data={"chat_id": chat, "caption": text[:1000]},
                          files={"photo": fh}, timeout=30).raise_for_status()
        text = ""

def review_email(subject, txt, html, images):
    to = os.getenv("REVIEW_EMAIL")
    if not (to and os.getenv("SMTP_HOST")):
        return
    user, pwd = os.environ["SMTP_USER"], os.environ["SMTP_PASS"]
    m = EmailMessage()
    m["Subject"], m["From"], m["To"] = subject, os.getenv("MAIL_FROM", user), to
    m.set_content(txt); m.add_alternative(html, subtype="html")
    for p in images:
        m.add_attachment(Path(p).read_bytes(), maintype="image", subtype="png", filename=Path(p).name)
    with smtplib.SMTP(os.environ["SMTP_HOST"], int(os.getenv("SMTP_PORT", 587))) as s:
        s.starttls(context=ssl.create_default_context()); s.login(user, pwd); s.send_message(m)

def prune_old_images():
    cutoff = time.time() - KEEP_DAYS * 86400
    for p in IMAGES.glob("*.png"):
        if p.stat().st_mtime < cutoff:
            p.unlink()

# -------------------------------------------------------------------- main
def run(a):
    now = dt.datetime.now(IST)
    if not (a.force or a.demo) and not is_trading_day(now.date()):
        log.info("Not a trading day (%s). Nothing to do.", now.date()); return
    hi, lo, n_hi, n_lo = get_lists(a.demo)
    if not hi and not lo:
        raise RuntimeError("NSE returned no 52-week data")

    day, date_str = now.strftime("%Y-%m-%d"), now.strftime("%d %b %Y")
    repo, branch = os.getenv("GITHUB_REPOSITORY"), os.getenv("GITHUB_REF_NAME", "main")
    raw = f"https://raw.githubusercontent.com/{repo}/{branch}" if repo else "(push to GitHub to get public URLs)"
    if os.getenv("LOGO_URL"): logo_url = os.getenv("LOGO_URL")
    elif repo: logo_url = f"{raw}/assets/smc-logo-white.png"
    else:  # local preview only: embed so the HTML shows the logo offline
        import base64; logo_url = "data:image/png;base64," + base64.b64encode((ASSETS / "smc-logo-white.png").read_bytes()).decode()
    ctx = dict(date=date_str, asof=now.strftime("%d %b %Y, %I:%M %p IST"), highs=hi, lows=lo,
               n_high=n_hi, n_low=n_lo, top_n=TOP_N, brand=os.getenv("BRAND_NAME") or BRAND_DEFAULT,
               name_token=os.getenv("NAME_TOKEN") or "${firstName}", logo_url=logo_url)
    txt, html, wa = render_texts(ctx)

    LATEST.mkdir(exist_ok=True); IMAGES.mkdir(exist_ok=True)
    f_hi, f_lo = IMAGES / f"{day}_52w_high.png", IMAGES / f"{day}_52w_low.png"
    render_card("high", hi, n_hi, date_str, f_hi); render_card("low", lo, n_lo, date_str, f_lo)
    for src, name in ((f_hi, "52w_high.png"), (f_lo, "52w_low.png")):
        (LATEST / name).write_bytes(src.read_bytes())
    (LATEST / "email.txt").write_text(txt); (LATEST / "email.html").write_text(html)
    (LATEST / "whatsapp_caption.txt").write_text(wa)

    links = (f"Email subject:\n52-Week High/Low: Top {TOP_N} NSE Stocks | {date_str}\n\n"
             f"WhatsApp image URLs (paste into WebEngage):\n"
             f"HIGH: {raw}/images/{day}_52w_high.png\nLOW : {raw}/images/{day}_52w_low.png\n\n"
             f"Generated: {ctx['asof']}\nFiles: latest/email.html, latest/email.txt, latest/whatsapp_caption.txt\n")
    (LATEST / "README_today.txt").write_text(links)
    prune_old_images()
    log.info("Generated content for %s", date_str)

    if not a.demo:
        msg = f"52W High/Low content for {date_str} is ready for review.\n\n{links}"
        try:
            telegram(msg, [f_hi, f_lo])
            review_email(f"[REVIEW] 52W High/Low {date_str}", txt, html, [f_hi, f_lo])
        except Exception as e:
            log.warning("notification failed: %s", e)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--demo", action="store_true", help="use sample data (no NSE call, no notifications)")
    ap.add_argument("--force", action="store_true", help="run even on weekend/holiday")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    try:
        from dotenv import load_dotenv; load_dotenv(BASE / ".env")
    except ImportError:
        pass
    try:
        run(a)
    except Exception as e:
        traceback.print_exc()
        try: telegram(f"52W High/Low job FAILED: {e}")
        except Exception: pass
        sys.exit(1)

if __name__ == "__main__":
    main()
