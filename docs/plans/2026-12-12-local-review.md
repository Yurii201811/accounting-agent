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
