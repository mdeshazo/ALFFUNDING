"""Send warm ALF Funding prospects to Pipeline Desk.

A prospect is warm once the reply handler marks them interested or accepting
the offer, or once a meeting is booked (or they move further along by hand).
Each one goes to Pipeline Desk's POST /api/ingest/web exactly like a lead from
the alffunding.com form: same token, same source, same program. Pipeline Desk
is idempotent on (source, ext_id), so a resend never makes a duplicate loan.

What it sends: name, email, phone, city, state, the facility name and why the
lead is warm. Never the email thread itself.
"""
from __future__ import annotations

import logging
import os
import re
from datetime import datetime, timezone

logger = logging.getLogger("sellbird_alf.pipeline")

PIPELINE_URL = "https://pipeline.smartr8.com"
# Pipeline Desk only accepts sources it knows; alffunding.com leads already use this one.
SOURCE = "smartr8.com"
EXT_PREFIX = "sellbird-alf-"
WARM_STATUSES = ("interested", "accepted_offer", "meeting")
WARM_STAGES = ("meeting_booked", "proposal", "won")
PER_RUN = 10
TIMEOUT_SECONDS = 10.0

US_STATES = set(
    "AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH "
    "NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY".split()
)
STATE_NAMES = {"arizona": "AZ", "nevada": "NV", "new mexico": "NM", "utah": "UT", "california": "CA",
               "texas": "TX", "colorado": "CO"}

TABLE = """
CREATE TABLE IF NOT EXISTS alf_pipeline_forwards (
    prospect_id TEXT PRIMARY KEY,
    ext_id TEXT NOT NULL,
    result TEXT NOT NULL,
    forwarded_at TEXT NOT NULL
)
"""

WARM_SQL = f"""
SELECT p.id, p.first_name, p.last_name, p.email, p.phone, p.title, p.status, p.stage,
       COALESCE(NULLIF(p.company, ''), c.name, '') AS company,
       COALESCE(c.location, '') AS location,
       COALESCE(c.phone, '') AS company_phone
FROM prospects p
LEFT JOIN companies c ON c.id = p.company_id
LEFT JOIN alf_pipeline_forwards f ON f.prospect_id = p.id
WHERE f.prospect_id IS NULL
  AND COALESCE(p.email, '') != ''
  AND (p.status IN ({",".join("?" * len(WARM_STATUSES))})
       OR p.stage IN ({",".join("?" * len(WARM_STAGES))}))
  AND COALESCE(p.stage, '') != 'lost'
ORDER BY p.updated_at
LIMIT ?
"""


def split_location(location: str) -> tuple[str | None, str | None]:
    """("Mesa", "AZ") from "Mesa, AZ" or "Mesa, Arizona"; None where unknown."""
    parts = [p.strip() for p in str(location or "").split(",") if p.strip()]
    state = None
    if parts:
        last = parts[-1]
        token = last.split()[0].upper() if last.split() else ""
        if token in US_STATES:
            state = token
        elif last.lower() in STATE_NAMES:
            state = STATE_NAMES[last.lower()]
        if state:
            parts = parts[:-1]
    city = re.sub(r"[^A-Za-z .'\-]", " ", parts[-1]).strip() if parts else ""
    city = re.sub(r"\s+", " ", city)[:60]
    return (city or None), state


def build_lead(row: dict, now: datetime | None = None) -> dict:
    """The Pipeline Desk web lead for one warm prospect row."""
    name = " ".join(x for x in (row.get("first_name"), row.get("last_name")) if x).strip()
    company = (row.get("company") or "").strip()
    city, state = split_location(row.get("location") or "")
    why = {
        "interested": "said they're interested",
        "accepted_offer": "accepted the review offer",
        "meeting": "booked a meeting",
    }.get(row.get("status") or "", "")
    if not why:
        why = {"meeting_booked": "booked a meeting", "proposal": "is at proposal",
               "won": "is marked won"}.get(row.get("stage") or "", "replied")
    title = (row.get("title") or "").strip()
    summary = (
        "ALF Funding outreach (Sellbird). Assisted living facility: "
        f"{company or 'not given'}. Contact role: {title or 'not given'}. "
        f"They {why} after a cold email. Full thread is in Sellbird, Outbound."
    )
    return {
        "ext_id": (EXT_PREFIX + str(row["id"]))[:80],
        "source": SOURCE,
        "name": name or company or "ALF outreach lead",
        "phone": (row.get("phone") or row.get("company_phone") or "").strip() or None,
        "email": (row.get("email") or "").strip().lower(),
        "city": city,
        "state": state,
        "program": "Non-QM",
        "purpose": "Cash-out refi",
        "amount": 0,
        "created_at": (now or datetime.now(timezone.utc)).isoformat().replace("+00:00", "Z"),
        "summary": summary,
    }


async def warm_rows(state, limit: int = PER_RUN) -> list[dict]:
    """Warm prospects not yet sent to Pipeline Desk, oldest first."""
    import aiosqlite

    async with state._connect() as db:
        await db.execute(TABLE)
        await db.commit()
        db.row_factory = aiosqlite.Row
        async with db.execute(WARM_SQL, (*WARM_STATUSES, *WARM_STAGES, limit)) as cursor:
            return [dict(r) for r in await cursor.fetchall()]


async def mark_sent(state, prospect_id: str, ext_id: str, result: str) -> None:
    async with state._connect() as db:
        await db.execute(TABLE)
        await db.execute(
            "INSERT OR REPLACE INTO alf_pipeline_forwards (prospect_id, ext_id, result, forwarded_at) "
            "VALUES (?, ?, ?, ?)",
            (prospect_id, ext_id, result, datetime.now(timezone.utc).isoformat()),
        )
        await db.commit()


async def post_lead(client, url: str, token: str, lead: dict) -> str:
    """'added', 'updated' or 'unchanged'. Raises on anything Pipeline Desk didn't take."""
    r = await client.post(
        url.rstrip("/") + "/api/ingest/web",
        json={"leads": [lead]},
        headers={"authorization": "Bearer " + token},
        timeout=TIMEOUT_SECONDS,
    )
    try:
        data = r.json()
    except ValueError:
        data = None
    if r.status_code >= 300 or not isinstance(data, dict) or data.get("ok") is not True:
        raise RuntimeError(f"Pipeline Desk answered {r.status_code}")
    for result in ("added", "updated", "unchanged"):
        if data.get(result):
            return result
    raise RuntimeError("Pipeline Desk skipped the lead")


async def forward_warm(state, *, env: dict | None = None, client=None, dry_run: bool = False) -> list[dict]:
    """Send every warm, unsent prospect. Returns one dict per prospect tried."""
    env = os.environ if env is None else env
    token = str(env.get("PIPELINE_WEB_TOKEN", "")).strip()
    url = str(env.get("PIPELINE_URL", "") or PIPELINE_URL).strip()
    rows = await warm_rows(state)
    if not rows:
        return []
    if dry_run:
        return [{"prospect_id": r["id"], "lead": build_lead(r), "result": "dry run"} for r in rows]
    if not token:
        logger.warning("sellbird-alf: %d warm lead(s) waiting; set PIPELINE_WEB_TOKEN in .env to send them to Pipeline Desk", len(rows))
        return [{"prospect_id": r["id"], "result": "no token"} for r in rows]

    import httpx

    out = []
    own = client is None
    client = client or httpx.AsyncClient()
    try:
        for row in rows:
            lead = build_lead(row)
            try:
                result = await post_lead(client, url, token, lead)
            except Exception as e:  # one failure never blocks the rest; it retries next cycle
                logger.warning("sellbird-alf: lead not sent to Pipeline Desk (%s); will retry", e)
                out.append({"prospect_id": row["id"], "result": "failed"})
                continue
            await mark_sent(state, row["id"], lead["ext_id"], result)
            logger.info("sellbird-alf: warm lead sent to Pipeline Desk (%s)", result)
            out.append({"prospect_id": row["id"], "result": result})
    finally:
        if own:
            await client.aclose()
    return out
