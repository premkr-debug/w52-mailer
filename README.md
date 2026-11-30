# Daily NSE 52-Week High/Low content generator

Every NSE trading day at 9:30 AM IST, GitHub runs `main.py`, which:
1. fetches NSE's 52-week high and low stocks,
2. builds email text + HTML, two WhatsApp images (high, low) and a WhatsApp caption,
3. saves them in `latest/` (and dated images in `images/`),
4. pings you on Telegram (and/or email) to review.
Your team then copies the content into WebEngage. Nothing is sent to clients automatically.

See the step-by-step guide shared in chat. Quick local test:  pip install -r requirements.txt && python main.py --demo
Edit look & wording: templates/*.j2 (email, caption) and render_card() in main.py (image).
