## One-click upload workflows (user-only)

For an already approved package, two fixed-input workflows run the protected
upload without any dispatch fields: "Geni upload - PLAN, approved package
(one click)" (mode plan, no writes) and "Geni upload - RUN, approved package
(one click = approval)" (mode run, uploads). They take no inputs, call
`geni-upload.yml` with fixed values, and keep its gate: a workflow_dispatch
event with actor and triggering actor `reihl`. Agents never dispatch them.
The custody preflight still refuses a custody-only or mismatched credential.

Protected log names include the global run id
(`upload-log-run<N>-id<RUN_ID>-attempt<A>.age`). A called workflow reports the
caller's run number, which is counted per workflow, so the plan wrapper, the
run wrapper and the original workflow could otherwise write the same file name
on the shared private branch. The run id is unique across all of them.

Controls (enforced in both wrappers and again in the called workflow): repository
`reihlinstinct/geni-uploader`, event `workflow_dispatch`, actor and triggering
actor `reihl`, ref `refs/heads/master`, `run_attempt == 1` (a re-run of a
finished run is refused). The called workflow validates `mode` against an
allowlist and `confirm` against empty or `YES` before anything else runs, so an
arbitrary string cannot pass through any entry route. Secrets are passed
explicitly, the seven the upload uses, never `secrets: inherit`.
tests/test_one_click_wrappers.py checks these semantically and with negative
mutations.

The compact explicit secret declarations retain the existing synthetic sentinel line mapping. Gate tests require the entire expression, reject added OR clauses, and execute the first-step shell allowlist against supported and invalid input values. These local tests do not prove GitHub runtime context inheritance.
