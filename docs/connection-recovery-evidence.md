# Connection recovery evidence

Target paths: `oauth-bootstrap/worker.mjs`, `oauth-bootstrap/test.mjs`,
`src/geni_uploader/runners/connection_state_inspection.py`,
`.github/workflows/connection-state-inspection.yml`, and
`tests/test_connection_state_inspection.py`.

## What was demonstrated

Both primary connection modes previously redirected to an unbound `/complete`
page with identical success text. An authenticated visitor could open it without
completing a callback. That producer UX defect is reproduced by the regression
now requiring a callback-bound receipt. No loss of ready mode was reproduced:
121 bootstrap tests against the actual deployed module passed, including pending
and finalized sealed-bundle inspection with synthetic keys.

## Honest producer receipt

After GitHub accepts all three pending/access/final PUTs, the callback signs a
10-minute HttpOnly/Secure/SameSite receipt bound to the authenticated session,
consumed transaction, fixed destination and requested mode. The page labels the
historical request as upload-ready-request or storage-only-request. It says API
acknowledgement, never persistence/readback or current readiness. No credential,
owner identifier or token-derived digest is in the receipt. Failure clears old
receipt state and does not claim completion. A new start also clears it. Stale,
forged, wrong-session or missing receipts cannot produce that page.

GitHub's secret GET exposes only metadata, not the stored value:
https://docs.github.com/en/rest/actions/secrets . A producer receipt can survive a
later overwrite and remains only a historical acknowledgement. Old consumed
callback state was deleted; historical provenance cannot be recovered from
update timestamps. No bundle schema change or retrospective reconstruction.

## Separate current consumer observation

The no-input, master/project-actor/first-attempt-only manual inspection workflow
reads only the existing repository primary pair. It has no environment, source
PAT, container, Geni call, network client or write capability in its inspection
module. Checkout precedes secret injection. Its only output is a finite literal
category for pair shape, reviewed final form, known-ready/known-primary-custody/
other policy, and ready/storage/inconsistent flags. It never reports actual
unknown strings or values. It explicitly does not verify current owner or
pair-to-transaction binding. Ready-shaped output is not upload readiness.

A missing/partial/malformed pair cannot be classified ready. A later overwrite
changes the consumer's observed category but does not rewrite historical receipt
claims. The original strict owner/readiness gates and protected upload approval
are unchanged. No automatic reconnect, retry, flag editing or upload follows.
