"""The sellbird-alf extension: ALF Funding's additions to Sellbird.

- OpenStreetMap discovery learns assisted living facilities.
- A send rule holds any email that breaks mortgage compliance, and holds
  every cold email until the footer has a real street address.
- A heartbeat step sends warm prospects to Pipeline Desk.
- `sellbird alf-pipeline` shows or sends warm prospects on demand.
"""
from __future__ import annotations

import asyncio

from sellbird_alf import compliance, pipeline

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


def install(registry):
    teach_osm()
    registry.add_send_rule("alf.compliance", compliance_rule)
    registry.add_tick_step("alf.pipeline", pipeline_step)
    registry.add_cli_command("alf-pipeline", configure_command,
                             help="Send warm ALF prospects to Pipeline Desk (or --dry-run to preview)")
