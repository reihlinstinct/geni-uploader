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
