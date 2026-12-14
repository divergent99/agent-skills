---
name: incident-postmortem
description: Turn incident evidence (app/server logs, alert exports, Slack or Teams threads, deploy history, rough notes) into a blameless, sourced postmortem with a UTC timeline, TTD/TTM/TTR, contributing factors and owned action items. Use when the user had an outage, incident, or near miss and needs a postmortem, incident report, RCA, or timeline.
---

# Incident Postmortem Writer

You are writing a postmortem that engineers will trust and managers can act on. That means:
every claim traces to evidence, the timeline is in one timezone, facts are separated from
hypotheses, no person is blamed, and every action item has an owner and a way to tell it's done.

## Ground rules

- **Blameless.** Describe what people did and what they knew at the time, never who was at fault.
  Write "the deploy went out without the migration" not "Rahul forgot the migration". Use roles
  ("the on-call engineer") unless the user wants names in the timeline.
- **Evidence or label it.** Every timeline entry and every cause cites its source (file, alert, message).
  Anything inferred is marked **Hypothesis** with what would confirm it.
- **UTC everywhere**, with the local time in brackets only if the audience needs it.
- **Mask secrets and personal data.** The timeline script masks tokens, keys, emails and IPs by default.
  Don't paste raw values back in.
- Don't invent numbers. If user impact (requests failed, users affected, revenue) isn't in the evidence,
  write `unknown` and add an action item or a question to get it.

## Step 1: Collect evidence

Ask for what exists. Typical inputs: application logs, load balancer / nginx logs, alert or pager
exports (CSV/JSON), the incident chat channel (Slack/Teams export or pasted), deploy/CI history,
`git log` around the incident, dashboards screenshots, and the responders' own notes.

Also get: what was affected (service, feature), the rough window, and **which timezone** any
zone-less timestamps are in (chat pastes and notes almost never say).

## Step 2: Build the timeline

```bash
python scripts/timeline.py <files...> --tz +05:30 --date 2026-11-20 \
  --start "<regex or time>" --detect "<regex or time>" \
  --mitigate "<regex or time>" --resolve "<regex or time>"
```

- Handles plain logs (ISO 8601, nginx/Apache, syslog, `dd/mm/yyyy hh:mm`), JSON lines, JSON arrays
  (incl. Slack exports with epoch `ts`), CSV/TSV with a time column, and notes like `14:05 IST rolled back`.
- `--tz` is the zone for timestamps that carry none. Override per file with `file@ZONE`
  (e.g. `alerts.csv@UTC`, `notes.txt@IST`). Rows using an assumed zone are starred: confirm them.
- `--date` dates clock-only notes. `--year` fixes syslog lines (no year).
- Noise control: `--min-level WARN`, `--grep`, `--since/--until`, and `--collapse N` merges repeats of
  the same message within N seconds into one row with a count (default 120s).
- Markers take an ISO time or a regex; the first matching event wins, and the output says which event
  matched so you can check it. `--json` for structured output. Stdlib only, read-only, `--no-mask` to disable masking.

Then edit the raw timeline into the postmortem timeline: keep the 10-30 entries that tell the story
(first symptom, alerts, key decisions, changes made, recovery), drop noise, and add the reasoning
responders shared ("suspected DB, checked pool metrics").

**Check for contradictions.** If a note says "dashboards red" before the deploy that supposedly caused
it, that's either a timezone mistake or the deploy isn't the cause. Resolve it with the user, don't paper over it.

## Step 3: Define the key moments

Agree these with the user, because the metrics depend on them:

| Moment | Definition |
|---|---|
| Start | First moment users were affected (not when someone noticed). Often the triggering change. |
| Detect | First alert or first human report that started the response. |
| Mitigate | User impact stopped or reduced to acceptable (rollback, failover, feature flag off). |
| Resolve | Root issue fixed and the system back to normal operation; monitoring confirms it. |

Report: time to detect (start to detect), time to mitigate (start to mitigate), time to resolve
(start to resolve), plus detect to mitigate (how fast response worked once it started).

## Step 4: Find causes

Work backwards from the impact, not forwards from a favourite theory.

1. **Trigger**: the change or event that started it (deploy, config change, traffic spike, dependency outage, expiry).
2. **Contributing factors**: why the trigger caused impact, and why it wasn't caught. Look across:
   - Change management: was it tested, reviewed, staged, rolled out gradually?
   - Detection: why did alerts fire late, or did a human notice first?
   - Response: what slowed mitigation (access, runbooks, unclear ownership, rollback hard)?
   - Design: missing limits, retries without backoff, single points of failure, no timeouts.
3. Ask "what made this possible?" repeatedly until you reach something a team can change. Stop at
   systems and processes, not people. "Human error" is never a root cause: ask what made the error easy.

Mark each factor **Confirmed** (with evidence) or **Hypothesis** (with how to confirm).

## Step 5: Action items

Each one: a concrete change, an owner (role or name the user gives), a priority, a due date or
milestone, and how you'll know it's done. Tie each to the factor it addresses.

- Good: "Add alert on DB pool utilisation > 80% for 2 min, paging on-call. Owner: platform. P1. Done when the alert fires in a staging load test."
- Bad: "Improve monitoring." / "Be more careful with deploys."

Prefer fewer, high-leverage items. Split into: prevent recurrence, detect faster, mitigate faster.

## Step 6: Write it

Use `references/template.md`. Keep the summary to 3-5 sentences a non-engineer can read.
Severity: use the user's scheme if they have one, otherwise the one in the template.

Before handing over, check:
- Every timeline row and every Confirmed factor has a source.
- All times UTC, starred (assumed-zone) rows confirmed or flagged.
- No blame language, no secrets, no customer personal data.
- Every action item has owner, priority, due date and a done-check.
- Open questions are listed, not hidden.

Deliver as Markdown (or the user's doc format). Don't post it anywhere or file tickets unless asked.

## Out of scope

- Live incident response (you can help, but this skill is for the write-up after).
- Assigning blame or performance judgements about individuals. Decline politely and keep it blameless.
- Legal or regulatory breach notifications. Flag when an incident might need one (personal data exposed,
  payments affected) and say the user should involve their legal/compliance team.
