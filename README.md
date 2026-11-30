# [Punch Resume Builder](https://punch-resume-builder.onrender.com)

**Live app: [punch-resume-builder.onrender.com](https://punch-resume-builder.onrender.com)** (PIN-protected)

A job-search web app for tailoring a resume to every role, scoring fit, scanning company job boards and tracking applications. It runs on your laptop or on Render's free tier, and works with free AI models (Groq, Cerebras) or paid ones (Claude, OpenAI).

## Features

| Area | What it does |
|---|---|
| **Web app** (`web_app.py`) | Flask interface with Dashboard, Resume, Tracker, CV editor, Reports, Pipeline, Scanner and AI Settings tabs. Live progress over server-sent events. Runs locally with one double-click (`START RESUME BUILDER.bat`) or on Render (`render.yaml`, gunicorn). PIN-protected; refuses to start without a PIN when hosted. |
| **Multi-provider AI** (`ai_client.py`) | One streaming interface over Groq and Cerebras (free tiers), Anthropic, OpenAI and local Ollama. Keys come from environment variables or the Settings tab and are never committed. |
| **Job scanner** (`py_scanner.py`) | Reads the public Greenhouse, Ashby and Lever job APIs directly (no browser, no proxies), filters by title keywords and posting age, and streams results into the pipeline. |
| **Fit scoring and tailoring** (`tailor.py`, `pipeline.py`) | Detects the role archetype, extracts job-description keywords, scores keyword coverage 0-100 against your CV, and picks the best bullets from your bullet pool. The pipeline keeps an Excel tracker with fit score, status and apply-by date. |
| **CV parser and resume builder** (`cv_parser.py`, `resume_builder.py`) | Parses `cv.md` into structured sections and writes a one-page ATS-friendly .docx (optional PDF). |

## Run it

```bash
pip install -r requirements.txt
cp config/personal.example.yml config/personal.yml   # contact line, work-authorization line
cp templates/portals.example.yml portals.yml         # companies and title filters to scan
# put your CV in cv.md (see examples/cv-example.md)
python web_app.py                                     # opens http://localhost:5050
```

On Windows you can double-click `START RESUME BUILDER.bat` instead.

## Deploy on Render

1. New Web Service from this repo; Render reads `render.yaml`.
2. Set `APP_PIN` and at least one AI key (`GROQ_API_KEY` is free) under **Environment**.
3. Add `cv.md`, `portals.yml`, `_profile.md` and `personal.yml` under **Environment > Secret Files**. The app reads them from `/etc/secrets/`, so your personal files never live in the repository.

Render's free disk is wiped on every deploy, so trackers and reports written on the hosted app do not persist. Keep the long-lived tracker on your own machine.

## Privacy

Your CV, profile, contact details, portals, tracker, reports and generated resumes are all gitignored (see `.gitignore` and `personal.py`). Nothing personal is needed in the repository for the app to run.

## Claude Code workflow

The `/career-ops` command, `modes/`, `batch/` and the Go dashboard work from Claude Code in this folder. See [CLAUDE.md](CLAUDE.md).

## Licence

MIT. The Claude Code modes, scripts and dashboard come from [Career-Ops](https://github.com/career-ops-hq/career-ops) (copyright (c) 2026 Santiago Fernández de Valderrama, MIT); the web app, AI client, scanner, tailoring and resume builder are copyright (c) 2026 Prapanch Kokkalemada. See [LICENSE](LICENSE) and [LEGAL_DISCLAIMER.md](LEGAL_DISCLAIMER.md).

[Portfolio](https://punch-k.github.io/Portfolio/) · [LinkedIn](https://www.linkedin.com/in/prapanchkokkalemada/)
