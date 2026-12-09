# ALF Funding outreach

Cold email to assisted living facility owners, run by [Sellbird](https://github.com/ethanplusai/sellbird)
on your own machine and your Claude plan. Sellbird finds facilities, finds the
owner, checks the address, writes a short personal sequence, and drafts answers
to replies. Nothing goes out until you approve it in the Outbox.

This folder adds ALF Funding on top of a pinned Sellbird release:

| | What it does |
|---|---|
| `config/sellbird.local.yaml` | Persona, product, offer and targeting for assisted living owners in Phoenix, Scottsdale, Mesa and Tucson. Business purpose investment property loans only. Footer carries the company name and NMLS, NMLS #1912347, Equal Housing Opportunity, the business purpose notice and (480) 206-9290. |
| `config/email_rules.md` | How every email is written: voice, length, and the compliance rules (no rates, no approval language, "assisted living", never "nursing home"). |
| `sellbird-alf/` | An extension: holds any email that quotes a rate, APR, percentage or dollar amount, uses approval or guarantee language, says "nursing home", names Zoom Home Lending or Adaxa, offers an owner occupied or consumer product, or gives a retired phone number. Holds every cold email until the footer has the real company name, company NMLS and street address. Teaches OpenStreetMap discovery to find assisted living facilities. Sends warm replies to Pipeline Desk. |
| `sellbird-alf/` (Grok) | With `ALF_BRAIN=grok`, Sellbird thinks through Grok Build on your SuperGrok plan instead of Claude Code. |
| `setup.sh` | Clones Sellbird at the tested commit, installs it and the extension, copies the config in. |

## Set it up

```bash
cd outreach
./setup.sh
cd sellbird && source ../.venv/bin/activate
```

Then, before the first cold email:

1. **Sending mailbox.** Use a separate domain from your main business email
   (a mailbox on alffunding.com or similar). Set `persona.email` and
   `channels.email.provider`, then run `sellbird microsoft auth` or
   `sellbird gmail auth`.
2. **Warm it up** for at least two weeks and set `channels.email.warmup.start_date`.
3. **Company details** in `compliance.postal_address`: replace `COMPANY NAME`,
   `COMPANY NMLS`, `STREET ADDRESS` and `ZIP`. Cold email is held until you do.
4. **Booking link.** Paste the Microsoft Bookings URL into
   `product.offer.booking_url` and switch `booking_method` to `calendar_link`.
5. **Address checker.** Add a Reoon or ZeroBounce key to `sellbird/.env`.
   Without one, found addresses stay guesses and are never sent.
6. **Pipeline Desk.** Put the same `PIPELINE_WEB_TOKEN` the alffunding.com
   Worker uses into `sellbird/.env`.

Edit settings in `config/`, not in the checkout, then run `./setup.sh --config-only`.
Don't run `sellbird train`: it rewrites `sellbird.local.yaml` from scratch.

## Run it

```bash
sellbird discover --estimate   # the 16 searches, free on OpenStreetMap
sellbird discover
sellbird dashboard             # approve drafts in Outbound
sellbird run                   # the loop: write, send approved mail, read replies
sellbird alf-pipeline --dry-run  # who would go to Pipeline Desk right now
```

## Night shift

Sellbird does its thinking from 8pm to 7am Phoenix time: finding facilities,
writing drafts and answering replies, while you aren't using your plan. Approve
drafts in the morning. During the day it only reads replies and sends approved
cold email inside each recipient's 9:00 to 4:30 window. Approved answers to
replies wait for the evening, so answer a hot lead yourself. It may use up to
80% of the plan's limits (`usage.max_daily_claude_percent`), and overnight use
still counts toward the plan's weekly limit. Change the hours under
`usage.quiet_hours`.

## Thinking with Grok instead of Claude

Sellbird thinks through Claude Code by default. The extension can switch it to
xAI's Grok Build on a SuperGrok or X Premium+ plan, without changing Sellbird:

```bash
curl -fsSL https://x.ai/cli/install.sh | bash   # install Grok Build
grok login                                       # sign in with the subscription
sellbird alf-grok --test                         # checks flags, login, and one tiny call
```

Then set `ALF_BRAIN=grok` in `sellbird/.env` and restart `sellbird run`.
`ALF_BRAIN=claude` switches back.

- **No API bill.** Sellbird hides `XAI_API_KEY` and `GROK_CODE_XAI_API_KEY` from
  Grok so every call runs on the subscription login. `ALF_GROK_USE_API_KEY=1`
  would allow per-call billing; leave it unset.
- **No tools.** Each call runs in an empty temporary folder with every Grok
  tool denied (shell, files, web, subagents, MCP), one turn, and no memory. A
  reply from a run that used more than one turn is thrown away. Sellbird refuses
  to call a `grok` whose `--help` lacks those flags.
- **Limits.** Grok has no usage meter Sellbird can read, so it stops at
  `ALF_GROK_MAX_CALLS` calls a day (300) and pauses an hour when Grok reports a
  usage limit. On X Subscription plans the weekly pool is shared with the Grok
  apps and Grok Bot, so Sellbird's nights come out of the same pool.
- **Grok models only.** Only Grok models draw from the plan's pool; other
  models bill prepaid credit, so Sellbird refuses a non Grok `ALF_GROK_MODEL`.
  Keep Auto Top-up off in your xAI billing settings.
- **Untested against the real CLI.** The adapter follows Grok Build's
  documented headless flags and passed its tests against a stand-in. Run
  `sellbird alf-grok --test` after every Grok update before you rely on it.

## Where the facilities come from

OpenStreetMap is free but thin for small residential care homes. Better sources:

- **The state license list.** ADHS publishes Arizona's licensed assisted
  living homes and centers (AZ Care Check), with licensee names. It usually
  has no email addresses, so add emails first, then load the rows that have one
  with `sellbird import facilities.csv` (columns: email, name, title, company,
  phone). Imported people wait for a campaign; nobody is emailed on import.
- **DataForSEO** (Google Maps listings, about $0.37 per 1,000):
  `sellbird discover --provider dataforseo`. Every paid search shows its cost first.

## Warm leads into Pipeline Desk

When the reply handler marks someone interested, they accept the review, or a
meeting is booked, the extension sends them to Pipeline Desk's
`/api/ingest/web`, the same door the alffunding.com form uses: source
`smartr8.com`, program Non-QM, purpose Cash-out refi, amount TBD, owned by
Myke. It sends name, email, phone, city, state, the facility name and why
they're warm, never the email thread. Each person goes once; a failed send
retries next cycle.

## Rules worth knowing

- **Approval stays on.** `require_approval: true` means every email waits for
  you. Turn on autopilot only after you're confident in the templates.
- **CAN-SPAM.** Every cold email carries the postal address and an opt out
  line, and Sellbird honors opt outs at once.
- **Licensing.** In Arizona, "commercial property" means anything that isn't a
  one to four unit home. Most residential care homes are one to four unit
  homes, so brokering them takes a mortgage broker license, even for business
  purpose loans. Make sure the company holds the right Arizona license and
  that your NMLS record shows it as your sponsor before the first email.
- **"ALF Funding" is a trade name.** List it on the company's NMLS record as a
  trade name so advertising under it matches the license.
- **Business purpose only.** Every loan is for investment property held for
  business. The email rules and the send rule keep owner occupied and consumer
  offers out of the copy, and a borrower who lives in the home is told it isn't
  a fit.
- **License.** Sellbird is AGPL-3.0 and so is `sellbird-alf`. Running it for
  ALF Funding is fine. Offering it to other people as a hosted service would
  mean publishing your changes.
