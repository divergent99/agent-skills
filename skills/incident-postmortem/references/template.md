# Postmortem: <short title, e.g. "Chat API 502s after v2.3.1 deploy">

| | |
|---|---|
| Date | 2026-11-20 |
| Severity | SEV-2 |
| Status | Draft / In review / Final |
| Duration of impact | 08:58 to 09:15 UTC (17m) |
| Authors | <names or team> |
| Services affected | <service / feature> |

**Severity guide** (use your own if you have one):
SEV-1 full outage or data loss/exposure for many users · SEV-2 major feature down or badly degraded ·
SEV-3 partial degradation, workaround exists · SEV-4 minor, little or no user impact / near miss.

## Summary

3-5 sentences: what happened, who was affected and how much, how it was fixed, and the main
thing that will change. Plain language.

## Impact

- Users affected: <number or %, or `unknown` + how we'll find out>
- What they experienced: <errors, slowness, wrong data>
- Duration: <start to mitigate>
- Business impact: <failed payments, SLA breach, support tickets> (only if evidenced)
- Data: <any loss, corruption or exposure? if none, say "none found">

## Key moments and metrics (UTC)

| Moment | Time | Evidence |
|---|---|---|
| Start | 08:58:01 | app.log: deploy v2.3.1 started |
| Detect | 09:04:30 | alerts.csv: High 5xx rate |
| Mitigate | 09:15:00 | slack: rollback to v2.3.0 |
| Resolve | 09:30:00 | slack: error rate normal |

- Time to detect: 6m 28s
- Time to mitigate: 16m 58s
- Time to resolve: 31m 58s
- Detect to mitigate: 10m 30s

## Timeline (UTC)

| Time | Event | Source |
|---|---|---|
| 08:58:01 | v2.3.1 deploy starts via CI | app.log |
| 09:00:14 | DB connection pool exhausted errors begin (repeated ~40x over 2 min) | app.log |
| ... | ... | ... |

## Root cause and contributing factors

**Trigger:** <the change/event>

| # | Factor | Status | Evidence / how to confirm |
|---|---|---|---|
| 1 | <why it caused impact> | Confirmed | <source> |
| 2 | <why it wasn't caught before prod> | Confirmed | <source> |
| 3 | <why detection or mitigation was slow> | Hypothesis | <what would confirm> |

## What went well

- <e.g. rollback took under 2 minutes once decided>

## What went poorly

- <e.g. first alert fired 6 minutes after impact began>

## Where we got lucky

- <e.g. incident happened outside peak hours>

## Action items

| # | Action | Addresses | Owner | Priority | Due | Done when |
|---|---|---|---|---|---|---|
| 1 | | Factor 1 | | P1 | | |
| 2 | | Factor 2 | | P2 | | |

## Open questions

- <unknowns still being investigated, with owner>

## Appendix

- Evidence files used: <list>
- Timezone notes: <which sources had no zone and what was assumed>
