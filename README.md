# TestPilot AI — Phase 1 starter
Windows PowerShell (Python 3.11+):

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m playwright install chromium
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```
Open http://127.0.0.1:8000. Use only websites you are authorized to test.

Implemented: single-page navigation, three viewports, screenshots, counts of links/buttons/forms, HTTP error observations, JS exceptions, broken image and horizontal overflow heuristics, JSON export. No AI model, automated clicks, crawl or link destination validation yet. GET/HEAD only; even GET may have side effects on poorly designed sites. Public URLs only; DNS checking is not a complete SSRF defense (DNS rebinding possible). Local single-user development only; do not expose this server publicly. Before production, add network isolation, egress controls, limits, authentication, and job queue. No live browser test was performed in the creation environment.
