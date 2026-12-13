# Bandwise

## Run locally

The website backend runs on Django/ASGI. Python 3.11 or newer and PostgreSQL are recommended.

1. Install the Python dependencies with `python -m pip install -r requirements.txt`.
2. Copy `.env.example` to `.env` and set a unique `DJANGO_SECRET_KEY`, `GEMINI_API_KEY`, PostgreSQL `DATABASE_URL`, and your email provider's SMTP settings.
3. Optionally add Stripe test-mode credentials and price IDs. Without `STRIPE_SECRET_KEY`, checkout stays in sandbox mode.
4. Run `python manage.py migrate`, then `python manage.py runserver`.
5. Open `http://localhost:8000`.

The Gemini key and Stripe secret are read only by Django. The browser streams audio to the same-origin Django WebSocket; Django forwards it to Gemini Live. Use HTTPS/WSS in production. Configure `GEMINI_LIVE_MODEL` and `GEMINI_EVALUATION_MODEL` to models enabled for your Gemini API project.

The project can use SQLite for local checks when `DATABASE_URL` is unset; PostgreSQL is used when a PostgreSQL URL is configured. Completed Speaking mock reports and transcripts are persisted. Raw audio is held in server memory only for the assessment request and is discarded afterward.

For production, set `DJANGO_DEBUG=false`, use a long random secret, set `DJANGO_ALLOWED_HOSTS` to the site hostnames, configure TLS and a production ASGI server, and configure Stripe webhooks before using successful payments to grant account access.

## Accounts and access

Students can register with an email address and password. New accounts remain inactive until the emailed six-digit verification code is entered. Sign-in uses Django's server-side session and CSRF protections. Recovery codes expire after ten minutes, are stored as password hashes, are limited to five guesses, and can only be used once. Configure a real SMTP provider in `.env`; in local debug mode, Django's console email backend prints verification and recovery messages to the runserver terminal unless `EMAIL_BACKEND` is set.

Browsing and ordinary practice remain public. Starting a live speaking exam requires a signed-in account; each saved transcript and report is associated with its owner and is only returned to that account. Existing unowned reports are retained in the database but are not exposed through the report API. Use a shared cache backend and shared channel layer for multi-worker production deployments so rate limits and WebSocket behavior are consistent across workers.

## Speaking practice

The Speaking room provides Guided Practice and a real-time Mock Exam. Guided Practice retains browser transcription and local transcript-based coaching. Mock Exam uses Gemini Live audio for two-way examiner conversation, follows Parts 1–3, provides the one-minute Part 2 preparation period and caps the long turn at two minutes. Its final report gives an unofficial estimate and detailed feedback for Fluency & Coherence, Lexical Resource, Grammatical Range & Accuracy, and Pronunciation. Scoring is a practice aid, not an official IELTS result.

Mock Exam requires microphone permission and a configured Gemini API key/model. Audio is streamed through the Django backend, temporarily held in memory for the audio-based assessment, and not saved as a recording. The transcript and report are saved to PostgreSQL. Guided Practice remains transcript-based, so it does not assess pronunciation.

Practice prompts and sample answers are original IELTS-format material, not official test content. Writing feedback and the guided-practice heuristics are local practice estimates; Reading and Listening explanations come from the answer key.
"# ielts.prep" 
