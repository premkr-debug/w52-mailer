# Daily NSE 52-Week High/Low content generator

Every NSE trading day at 9:30 AM IST, GitHub runs `main.py`, which:
1. fetches NSE's 52-week high and low stocks,
2. builds email text + HTML, two WhatsApp images (high, low) and a WhatsApp caption,
3. saves them in `latest/` (and dated images in `images/`),
4. pings you on Telegram (and/or email) to review.
Your team then copies the content into WebEngage. Nothing is sent to clients automatically.

See the step-by-step guide shared in chat. Quick local test:  pip install -r requirements.txt && python main.py --demo
Edit look & wording: templates/*.j2 (email, caption) and render_card() in main.py (image).

## Branding
- Logos live in `assets/` (white logo is used on the dark header/images; colour logo is spare).
- Email header logo is loaded from `https://raw.githubusercontent.com/<you>/<repo>/main/assets/smc-logo-white.png`
  so the repo must be Public and `assets/` uploaded. Override with a `LOGO_URL` secret (e.g. WebEngage-hosted image).
- Footer disclaimer text: `templates/_disclaimer.html.j2` and `_disclaimer.txt.j2` (edit there). Image footer: `CARD_DISCLAIMER` in main.py.
