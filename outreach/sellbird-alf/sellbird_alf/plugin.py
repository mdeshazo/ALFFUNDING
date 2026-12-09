"""The sellbird-alf extension: ALF Funding's additions to Sellbird.

- OpenStreetMap discovery learns assisted living facilities.
- A send rule holds any email that breaks mortgage compliance, and holds
  every cold email until the footer has a real street address.
- A heartbeat step sends warm prospects to Pipeline Desk.
- `sellbird alf-pipeline` shows or sends warm prospects on demand.
- With ALF_BRAIN=grok in .env, Sellbird thinks through Grok Build instead of
  Claude Code (sellbird_alf.grok); `sellbird alf-grok` checks it.
"""
from __future__ import annotations

import asyncio
import os

from sellbird_alf import compliance, grok, pipeline

# OpenStreetMap tags assisted living facilities as amenity=social_facility with
# social_facility=assisted_living. Coverage of small residential homes is thin;
# the state license list (see outreach/README.md) is the better source.
OSM_TAGS = {
    "assisted": ["social_facility=assisted_living"],
    "care home": ["social_facility=assisted_living"],
    "memory care": ["social_facility=assisted_living"],
}


def teach_osm() -> None:
    from sellbird.collectors.discover import OpenStreetMap

    for needle, tags in OSM_TAGS.items():
        OpenStreetMap.TAG_MAP.setdefault(needle, tags)


async def compliance_rule(check):
    from sellbird.send_hooks import Hold

    if check.cold:
        marker = compliance.footer_placeholder(check.config)
        if marker:
            return Hold(f"the compliance footer still says {marker}; fill it in under compliance.postal_address in sellbird.local.yaml")
    found = compliance.problems(check.item.get("subject", ""), check.item.get("body", ""))
    if found:
        return Hold("edit before sending: " + "; ".join(found))
    return None


async def pipeline_step(ctx):
    await pipeline.forward_warm(ctx.state)


def configure_command(parser):
    parser.add_argument("--dry-run", action="store_true",
                        help="Show what would go to Pipeline Desk without sending anything")

    def run(args):
        from sellbird.state import StateManager

        async def go():
            state = StateManager()
            await state.init_db()
            return await pipeline.forward_warm(state, dry_run=args.dry_run)

        results = asyncio.run(go())
        if not results:
            print("No warm prospects waiting for Pipeline Desk.")
            return
        for item in results:
            lead = item.get("lead")
            label = f"{lead['name']} ({lead['email']})" if lead else item["prospect_id"]
            print(f"{item['result']:>10}  {label}")

    return run


def configure_grok_command(parser):
    parser.add_argument("--test", action="store_true",
                        help="Also send one tiny prompt to confirm login, plan billing and no tool use")

    def run(args):
        grok._load_env_file()
        print(f"ALF_BRAIN is {'grok' if grok.grok_selected() else 'not grok (Sellbird uses Claude)'}.")
        try:
            exe, optional = grok.check_cli()
        except grok.GrokRuntimeError as e:
            print(f"Not ready: {e}")
            raise SystemExit(1)
        print(f"Grok Build found at {exe}, with every flag Sellbird needs to run it without tools.")
        if os.environ.get("ALF_GROK_USE_API_KEY", "").strip() != "1" and any(
                os.environ.get(k) for k in grok.API_KEY_VARS):
            print("An xAI API key is set; Sellbird hides it from Grok so calls use your subscription login.")
        if not args.test:
            return
        transport = grok.GrokTransport(model=os.environ.get("ALF_GROK_MODEL", "").strip())
        result = asyncio.run(transport.run("Reply with the single word OK and nothing else.", timeout=120))
        if not result.get("ok"):
            print(f"Test call failed: {result.get('error')}")
            raise SystemExit(1)
        print(f"Test call answered: {result['text'][:60]!r} in {result.get('num_turns') or 1} turn(s).")
        cost = result.get("cost")
        if isinstance(cost, (int, float)) and cost > 0:
            print(f"Grok reported a cost of ${cost:.6f} for that call. If your xAI console shows API "
                  "charges, stop and check how Grok is signed in.")

    return run


def install(registry):
    teach_osm()
    grok.use_grok_for_brain()
    registry.add_send_rule("alf.compliance", compliance_rule)
    registry.add_tick_step("alf.pipeline", pipeline_step)
    registry.add_cli_command("alf-pipeline", configure_command,
                             help="Send warm ALF prospects to Pipeline Desk (or --dry-run to preview)")
    registry.add_cli_command("alf-grok", configure_grok_command,
                             help="Check Grok Build as Sellbird's engine (--test sends one tiny prompt)")
