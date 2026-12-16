"""A one-page HTML dashboard over the CRM (bonus): pipeline counts, lead table, human queue, errors."""
from __future__ import annotations

import html

from .crm.store import Repository
from .guardrails import mask_email, mask_phone

CSS = """
body{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;margin:24px;color:#1f2328;background:#fafafa}
h1{font-size:20px;margin:0 0 16px} h2{font-size:15px;margin:28px 0 8px}
.kpis{display:flex;gap:12px;flex-wrap:wrap}.kpi{background:#fff;border:1px solid #e5e7eb;border-radius:8px;padding:10px 14px;min-width:110px}
.kpi b{display:block;font-size:22px}.kpi span{font-size:12px;color:#57606a}
table{border-collapse:collapse;width:100%;background:#fff;font-size:13px}th,td{border-bottom:1px solid #eee;padding:6px 8px;text-align:left;vertical-align:top}
th{background:#f3f4f6;font-weight:600}.Hot{color:#b42318;font-weight:600}.Warm{color:#b54708;font-weight:600}.Cold{color:#475467}
.small{color:#57606a;font-size:12px}
"""


def _e(value) -> str:
    return html.escape("" if value is None else str(value))


def render_dashboard(repo: Repository) -> str:
    stats = repo.stats()
    leads = repo.list_leads()
    kpis = [
        ("Leads", stats["leads"]),
        ("Hot", stats["by_score"].get("Hot", 0)),
        ("Warm", stats["by_score"].get("Warm", 0)),
        ("Cold", stats["by_score"].get("Cold", 0)),
        ("Meetings booked", stats["by_status"].get("meeting_booked", 0)),
        ("With a human", stats["by_status"].get("handed_over", 0)),
        ("Messages sent", stats["messages_sent"]),
        ("Open errors", stats["errors_open"]),
    ]
    rows = []
    for l in leads:
        contact = " / ".join(x for x in [mask_email(l["email"]), mask_phone(l["phone"]), l["instagram_handle"]] if x)
        rows.append(
            f"<tr><td>{_e(l['id'])}<div class='small'>{_e(', '.join(l['channels']))}</div></td>"
            f"<td>{_e(contact)}<div class='small'>{_e(l['company'])}</div></td>"
            f"<td class='{_e(l['score'])}'>{_e(l['score'])}<div class='small'>{_e(l['score_points'])}/100 · conf {_e(l['confidence'])}</div></td>"
            f"<td>{_e(l['status'])}<div class='small'>{_e(l['last_route'])}</div></td>"
            f"<td>{_e(l['owner'])}</td><td class='small'>{_e(l['reason'])}</td></tr>"
        )
    handovers = "".join(
        f"<tr><td>{_e(h['lead_id'])}</td><td>{_e(h['priority'])}</td><td>{_e(h['owner'])}</td><td class='small'>{_e(h['summary'])}</td></tr>"
        for h in repo.handovers()
    )
    errors = "".join(
        f"<tr><td>{_e(e['at'])}</td><td>{_e(e['kind'])}</td><td>{_e(e['lead_id'] or e['event_key'])}</td><td class='small'>{_e(e['error'])}</td></tr>"
        for e in repo.errors()
    )
    kpi_html = "".join(f"<div class='kpi'><b>{v}</b><span>{_e(k)}</span></div>" for k, v in kpis)
    return f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>Lead pipeline</title><style>{CSS}</style></head>
<body><h1>Lead pipeline</h1><div class="kpis">{kpi_html}</div>
<h2>Leads</h2><table><tr><th>Lead</th><th>Contact (masked)</th><th>Score</th><th>Status / route</th><th>Owner</th><th>Reason</th></tr>{''.join(rows)}</table>
<h2>Human queue</h2><table><tr><th>Lead</th><th>Priority</th><th>Owner</th><th>Summary</th></tr>{handovers or '<tr><td colspan=4>Empty</td></tr>'}</table>
<h2>Error queue</h2><table><tr><th>At</th><th>Kind</th><th>Lead / event</th><th>Error</th></tr>{errors or '<tr><td colspan=4>Empty</td></tr>'}</table>
</body></html>"""
