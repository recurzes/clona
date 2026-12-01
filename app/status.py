"""GET /status: the one human-facing page. Server-rendered, so no API key ever reaches the browser."""

from datetime import timezone
from html import escape

from fastapi import APIRouter, Depends
from fastapi.responses import HTMLResponse

from app.auth import require_status_password
from app.db import connect
from app.runs import list_runs

router = APIRouter(dependencies=[Depends(require_status_password)])

RECENT = 50
COLORS = {"succeeded": "#1a7f37", "failed": "#cf222e", "running": "#0969da", "pending": "#6e7781", "rolled_back": "#8250df"}

PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="refresh" content="30">
<title>clona status</title>
<style>
  body {{ font: 14px/1.4 system-ui, sans-serif; margin: 2rem; color: #1f2328; }}
  table {{ border-collapse: collapse; width: 100%; }}
  th, td {{ text-align: left; padding: .5rem .75rem; border-bottom: 1px solid #d0d7de; vertical-align: top; }}
  tr.failed {{ background: #ffebe9; }}
  .badge {{ color: #fff; border-radius: 1rem; padding: .1rem .6rem; font-weight: 600; white-space: nowrap; }}
  .muted {{ color: #6e7781; }}
  code {{ font-size: 12px; }}
</style>
</head>
<body>
<h1>clona: recent onboarding runs</h1>
<p class="muted">{summary} · newest {limit} · refreshes every 30 s · times in UTC</p>
<table>
<thead><tr><th>Started</th><th>Client</th><th>Status</th><th>Finished</th><th>Error</th><th>Run ID</th></tr></thead>
<tbody>
{rows}
</tbody>
</table>
</body>
</html>"""


def _time(t) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S") if t else ""


def _row(run: dict) -> str:
    status = run["status"]
    return (
        f'<tr class="{escape(status)}">'
        f"<td>{_time(run['started_at'])}</td>"
        f"<td>{escape(run['client_name'])}<br><span class=\"muted\">{escape(run['client_email'])}</span></td>"
        f'<td><span class="badge" style="background:{COLORS.get(status, "#6e7781")}">{escape(status)}</span></td>'
        f"<td>{_time(run['finished_at'])}</td>"
        f"<td>{escape(run['error'] or '')}</td>"
        f"<td><code>{escape(str(run['id']))}</code></td>"
        "</tr>"
    )


@router.get("/status", response_class=HTMLResponse)
def status_page() -> HTMLResponse:
    with connect() as conn:
        runs = list_runs(conn, RECENT)
    failed = sum(r["status"] == "failed" for r in runs)
    summary = f"{len(runs)} runs, {failed} failed" if runs else "No runs yet"
    rows = "\n".join(map(_row, runs)) or '<tr><td colspan="6" class="muted">No runs yet</td></tr>'
    html = PAGE.format(summary=summary, limit=RECENT, rows=rows)
    return HTMLResponse(html, headers={"Cache-Control": "no-store"})  # client data: don't keep it in browser caches
