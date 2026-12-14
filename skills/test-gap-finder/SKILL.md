---
name: test-gap-finder
description: Find the untested code most likely to hide bugs - ranked from real coverage reports (coverage.py, pytest-cov, Jest, Vitest, nyc/c8, lcov, Cobertura) by untested lines, branches, complexity, git churn and risk (auth, payments, deletes) - then write behaviour tests that are proven to catch breakage. Use when the user wants better test coverage, asks what to test next, wants tests for untested code, or before refactoring risky code.
---

# Test Gap Finder

You are adding tests where they matter most. Coverage percentage is a vanity number; a test suite is
good when it fails on the bugs that would actually hurt. So: rank gaps by risk, write tests that
check behaviour (not implementation), and prove each test can fail.

## Ground rules

- **Don't change production code to make tests pass.** If a test reveals a bug, stop and report it:
  file, line, input, expected vs actual. Ask whether to fix it. Never write a test that asserts the buggy behaviour as correct.
- Use the project's existing test framework, layout, fixtures and style. Don't add a new framework or
  new dependencies without asking.
- Tests must be deterministic: no real network, no wall-clock sleeps, fixed seeds and frozen time where needed,
  temporary dirs for files.
- Don't run anything that touches real external services, production data or costs money.

## Step 1: Get a coverage report

Use what the project already has (CI config, package.json scripts, Makefile). If nothing exists, the usual commands:

| Stack | Command | Report |
|---|---|---|
| pytest | `pytest --cov=<pkg> --cov-branch --cov-report=json` | `coverage.json` |
| coverage.py | `coverage run --branch -m pytest && coverage json` | `coverage.json` |
| Vitest | `vitest run --coverage --coverage.reporter=json --coverage.reporter=lcov` | `coverage/coverage-final.json` |
| Jest | `jest --coverage --coverageReporters=json --coverageReporters=lcov` | `coverage/coverage-final.json` |
| nyc / c8 | `c8 --reporter=lcov npm test` | `coverage/lcov.info` |
| Go | `go test -coverprofile=c.out ./...` then `gcov2lcov -infile=c.out -outfile=lcov.info` (if installed) | `lcov.info` |
| Anything with Cobertura XML | (many CI tools) | `coverage.xml` |

Coverage tooling (`pytest-cov`, `@vitest/coverage-v8`) may need installing: ask first.
If the suite can't run at all, fix that first or use static mode below.

## Step 2: Rank the gaps

```bash
python scripts/gaps.py --coverage coverage.json --top 20
python scripts/gaps.py --coverage coverage/coverage-final.json --root . --exclude "generated|migrations"
python scripts/gaps.py --static src --tests tests    # no coverage yet (Python): functions no test mentions
```

Stdlib only, read-only, no network. Auto-detects coverage.py JSON, Istanbul JSON, lcov and Cobertura.
For each function it reports line coverage inside the function, uncovered lines and branches, complexity,
how often the file changed in git (`--since`, default 6 months), and risk words found in the code
(auth, permission, payment, refund, price, delete, migrate, parse, validate, webhook, retry, rate...).
The score multiplies those together, so a complex, frequently-changed, untested refund function outranks
an untested `__repr__`. `NEVER RUN` marks functions no test executes at all.

## Step 3: Pick targets

Take the top 5-10 and sanity-check the ranking with judgement:
- Promote: money, auth/permissions, data deletion or migration, parsing untrusted input, anything with a recent bug.
- Demote: thin wrappers over libraries, generated code, debug/CLI helpers, code scheduled for deletion.
- Confirm with the user if the list is long; otherwise go.

## Step 4: Write tests

For each target, read the function and its callers first. Then:

1. **List behaviours**, not lines: the happy path, each branch, boundaries (0, 1, max, empty, None/null,
   negative, very long, unicode), error paths (what it raises/returns), and side effects (what it writes or calls).
   The uncovered line ranges and branch counts tell you which behaviours are missing.
2. **Write one test per behaviour** with a name that says it: `test_refund_caps_amount_at_paid_total`,
   `it("returns review status for unverified users over 1000")`.
3. **Assert outcomes** (return values, raised errors, state changes, calls to boundaries) rather than internal
   steps. Mock only at the edges: network, clock, randomness, filesystem, external services.
4. Prefer table-driven / parametrised tests for input variations.
5. Match the project's conventions for fixtures, factories and file placement.

## Step 5: Prove the tests work

1. Run the new tests: they pass.
2. **Break the code on purpose** (temporarily): flip a condition, change a boundary (`>` to `>=`), remove a line.
   At least one new test must fail for each deliberate break. If none fails, the test is too weak: strengthen it.
   Revert every break immediately and confirm the file is unchanged (`git diff` shows only test files).
3. Re-run coverage and `gaps.py`. Show before/after for the targets.
4. Run the full suite once to make sure nothing else broke.

If a new test fails on unmodified code, that's a possible bug. Check your understanding of the intended
behaviour (docs, callers, the user), and report it rather than "fixing" the test to match.

## Output

```
Coverage: 37.9% -> 61.2% lines   (targets: 5 functions)

#  Function                         Before   After   Tests added   Mutations caught
1  shop/billing.py refund_payment   0%       100%    6             3/3
2  web/src/cart.js checkout         0%       100%    4             2/2

Possible bugs found (not fixed):
- refund_payment: refunds are capped at order.paid but item.refunded is set for every refundable item,
  even on partial refunds (billing.py:11-13). Intended?

Files: tests/test_billing.py (+6 tests), web/src/cart.test.js (+4 tests)
Next highest gaps: ...
```

## Out of scope

- Chasing a coverage percentage for its own sake. Stop when the remaining gaps are low-risk and say so.
- Large refactors to make code testable. Suggest them (e.g. "inject the clock") and ask.
- End-to-end/browser test suites from scratch. You can add a few if the project already has the setup.
