import asyncio
import json
from types import SimpleNamespace

import pytest

from sellbird_alf import compliance, pipeline, plugin


# ── compliance ──

CLEAN = ("quick question about your home",
         "Hi Dana, saw Desert Rose just added two beds in Mesa. We finance assisted living homes "
         "around how they actually run, subject to underwriting and appraisal. Would a quick look "
         "at your current loan be useful?\n\nMyke")


def test_clean_email_passes():
    assert compliance.problems(*CLEAN) == []


@pytest.mark.parametrize("text, expect", [
    ("Rates start at 6.25% right now", "rate"),
    ("The APR on these is solid", "rate"),
    ("We can do up to $1.2M", "dollar"),
    ("You're pre-approved for a review", "approval"),
    ("Approval is guaranteed", "approval"),
    ("you'll qualify easily", "approval"),
    ("we have the lowest rates in Arizona", "approval"),
    ("we help nursing home owners", "nursing home"),
    ("Call me at (480) 389-3038", "389-3038"),
    ("text 623.401.3643", "401-3643"),
    ("We're with Zoom Home Lending", "former employer"),
    ("Great for first time buyers", "consumer"),
    ("Refinance your primary residence", "consumer"),
])
def test_problems_flagged(text, expect):
    found = compliance.problems("subject", text)
    assert found and expect in " ".join(found)


def test_office_number_is_fine():
    assert compliance.problems("s", "Call the office at (480) 206-9290") == []


def _config(address):
    return SimpleNamespace(compliance=SimpleNamespace(postal_address=address))


def test_footer_placeholder():
    assert compliance.footer_placeholder(_config("STREET ADDRESS, Scottsdale, AZ ZIP")) == "STREET ADDRESS"
    assert compliance.footer_placeholder(_config("COMPANY NAME, NMLS #COMPANY NMLS")) == "COMPANY NAME, COMPANY NMLS"
    assert compliance.footer_placeholder(_config("Example Capital LLC, NMLS #123\n7000 E Example Rd, Scottsdale, AZ 85251")) == ""


def _check(body, cold=True, address="7000 E Example Rd"):
    kind = "sequence" if cold else "reply"
    return SimpleNamespace(cold=cold, config=_config(address),
                           item={"subject": "hello", "body": body, "kind": kind})


def test_send_rule_holds_and_passes():
    from sellbird.send_hooks import Hold

    assert asyncio.run(plugin.compliance_rule(_check(CLEAN[1]))) is None
    held = asyncio.run(plugin.compliance_rule(_check("Rates are 6% today")))
    assert isinstance(held, Hold) and "rate" in held.reason
    placeholder = asyncio.run(plugin.compliance_rule(_check(CLEAN[1], address="STREET ADDRESS")))
    assert isinstance(placeholder, Hold) and "STREET ADDRESS" in placeholder.reason
    # Replies carry no footer, so the placeholder doesn't hold them.
    assert asyncio.run(plugin.compliance_rule(_check(CLEAN[1], cold=False, address="STREET ADDRESS"))) is None


# ── discovery ──

def test_osm_learns_assisted_living():
    from sellbird.collectors.discover import OpenStreetMap

    plugin.teach_osm()
    osm = OpenStreetMap()
    for term in ("assisted living facility", "assisted living home", "residential care home", "memory care home"):
        assert osm._tags(term) == ["social_facility=assisted_living"]
    assert osm._tags("roofer") == ["craft=roofer", "shop=roofing"]


def test_install_registers_everything():
    from sellbird.extensions import Registry

    reg = Registry()
    plugin.install(reg)
    assert "alf.compliance" in reg.send_rules
    assert "alf.pipeline" in reg.tick_steps
    assert "alf-pipeline" in reg.cli_commands


# ── pipeline ──

@pytest.mark.parametrize("location, expect", [
    ("Mesa, AZ", ("Mesa", "AZ")),
    ("Tucson, Arizona", ("Tucson", "AZ")),
    ("Phoenix", ("Phoenix", None)),
    ("", (None, None)),
])
def test_split_location(location, expect):
    assert pipeline.split_location(location) == expect


def test_build_lead_matches_pipeline_desk():
    row = {"id": "p1", "first_name": "Dana", "last_name": "Ruiz", "email": "Dana@DesertRose.example",
           "phone": "", "company_phone": "+1 480 555 0100", "title": "Owner", "status": "interested",
           "stage": "talking", "company": "Desert Rose Assisted Living", "location": "Mesa, AZ"}
    lead = pipeline.build_lead(row)
    assert lead["ext_id"] == "sellbird-alf-p1"
    assert lead["source"] == "smartr8.com"
    assert lead["program"] == "Non-QM" and lead["purpose"] == "Cash-out refi"
    assert lead["email"] == "dana@desertrose.example"
    assert lead["phone"] == "+1 480 555 0100"
    assert (lead["city"], lead["state"]) == ("Mesa", "AZ")
    assert "Desert Rose" in lead["summary"] and "interested" in lead["summary"]


class FakeResponse:
    def __init__(self, status, body):
        self.status_code = status
        self._body = body

    def json(self):
        return self._body


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    async def post(self, url, json=None, headers=None, timeout=None):
        self.calls.append({"url": url, "json": json, "headers": headers})
        return self.responses.pop(0)


def _seed(db_path):
    from sellbird.state import StateManager

    async def go():
        state = StateManager(db_path)
        await state.init_db()
        async with state._connect() as db:
            await db.execute("INSERT INTO companies (id, name, location, phone) VALUES "
                             "('c1', 'Desert Rose', 'Mesa, AZ', '+14805550100')")
            rows = [
                ("p1", "Dana", "Ruiz", "dana@rose.example", "interested", "talking"),
                ("p2", "Lee", "Park", "lee@rose.example", "replied", "talking"),       # not warm
                ("p3", "Ana", "Cole", "ana@rose.example", "meeting", "meeting_booked"),
                ("p4", "Bo", "Gray", "bo@rose.example", "opted_out", "lost"),          # never
            ]
            for pid, first, last, email, status, stage in rows:
                await db.execute(
                    "INSERT INTO prospects (id, company_id, first_name, last_name, email, title, status, stage) "
                    "VALUES (?, 'c1', ?, ?, ?, 'Owner', ?, ?)", (pid, first, last, email, status, stage))
            await db.commit()
        return state

    return asyncio.run(go())


def test_forward_warm_sends_once(tmp_path):
    state = _seed(str(tmp_path / "sellbird.db"))
    ok = FakeResponse(200, {"ok": True, "added": 1, "updated": 0, "unchanged": 0, "skipped": 0})
    client = FakeClient([ok, ok])
    env = {"PIPELINE_WEB_TOKEN": "t0ken", "PIPELINE_URL": "https://pipe.example"}

    first = asyncio.run(pipeline.forward_warm(state, env=env, client=client))
    assert sorted(r["prospect_id"] for r in first) == ["p1", "p3"]
    assert all(r["result"] == "added" for r in first)
    assert client.calls[0]["url"] == "https://pipe.example/api/ingest/web"
    assert client.calls[0]["headers"]["authorization"] == "Bearer t0ken"
    sent = client.calls[0]["json"]["leads"][0]
    assert sent["source"] == "smartr8.com" and sent["phone"] == "+14805550100"

    again = asyncio.run(pipeline.forward_warm(state, env=env, client=FakeClient([])))
    assert again == []


def test_forward_warm_retries_after_failure(tmp_path):
    state = _seed(str(tmp_path / "sellbird.db"))
    env = {"PIPELINE_WEB_TOKEN": "t0ken"}
    bad = FakeResponse(502, {"ok": False})
    first = asyncio.run(pipeline.forward_warm(state, env=env, client=FakeClient([bad, bad])))
    assert [r["result"] for r in first] == ["failed", "failed"]
    ok = FakeResponse(200, {"ok": True, "unchanged": 1})
    second = asyncio.run(pipeline.forward_warm(state, env=env, client=FakeClient([ok, ok])))
    assert [r["result"] for r in second] == ["unchanged", "unchanged"]


def test_forward_warm_without_token_sends_nothing(tmp_path):
    state = _seed(str(tmp_path / "sellbird.db"))
    client = FakeClient([])
    out = asyncio.run(pipeline.forward_warm(state, env={}, client=client))
    assert [r["result"] for r in out] == ["no token", "no token"]
    assert client.calls == []


def test_dry_run_sends_nothing(tmp_path):
    state = _seed(str(tmp_path / "sellbird.db"))
    out = asyncio.run(pipeline.forward_warm(state, env={"PIPELINE_WEB_TOKEN": "x"}, dry_run=True))
    assert len(out) == 2 and all(r["result"] == "dry run" for r in out)
    # Nothing was marked sent.
    assert len(asyncio.run(pipeline.warm_rows(state))) == 2
