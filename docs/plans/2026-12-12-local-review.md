# Local intake and review improvements

This work targets the persistent application on `master`. The default branch
`main` has a separate offline platform and QA program. Neither branch needs a
merge or a change to the default branch for this work.

## Plan

1. Check imports before saving. Reuse validation for the CLI, browser preview,
   and run creation. Identify bad rows, distinguish malformed values from
   evidence that requires review, and keep money exact.
2. Make the review queue easier to work through. Combine filters, navigate to
   pending cases, and keep unsaved notes recoverable after a stale revision.
3. Preserve the server's evidence JSON during download. Verify a handoff
   independently of the workspace using the same record checks as export.
4. Exercise the local app with synthetic inputs, run the release checks, and
   record the results here before pushing.

## Boundaries

Keep existing databases, review history, policy decisions, and the direct API's
failed-run audit trail. No provider integration, financial action, deployment,
or real data is part of this change.

## Verified checkpoint

The implementation and local verification are complete. The
[workspace guide](../local_system.md) covers the preview and review flow.
The [operations guide](../local_release_operations.md) covers offline checks
and recovery.

| Check | Result |
| --- | --- |
| `python3.11 scripts/verify_release.py` and `python3.14 scripts/verify_release.py` | Each passed 379 Python tests, 11 accounting controls, JavaScript syntax and 5 queue tests |
| Installed package | All 67 application files matched the checkout. A clean install outside the source tree reopened the workspace |
| Browser intake | An invalid file produced row guidance without a saved run. An identical file offered the existing run or a separate run |
| Browser review | Combined filters isolated the partial payment. Two tabs exercised a stale revision, retained the note and saved a second assessment. The sidebar, totals and audit agreed after recovery |
| Evidence handoff | The downloaded 35-case JSON with two reviews and four audit events passed the installed offline verifier |
| Backup and restore | Two runs, 70 cases, four reviews and eight audit events survived restoration with identical exports |
| Browser layout | In-app browser checks at 320, 390, 1366 and 1440 pixels showed no horizontal page overflow or console errors |

These are synthetic checks. The sample has 14 cases awaiting review and 21
local drafts. The whole-bundle match does not cover partially overlapping runs.
A useful next test is to automate the two-tab conflict and download checks
across browser engines. Hosted check results belong to the pushed revision in
GitHub Actions. No deployment is part of this checkpoint.
