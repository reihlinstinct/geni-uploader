# Fixed family focuses for GET-only preparation

Schema 2 may include a non-empty `family_profiles` list. Every entry must be a unique member of `profiles`. Omitting it preserves the existing route sequence exactly. Schema 1 refuses the field.

This only selects which fixed immediate-family routes are included. Both owner identity reads, every pinned profile read, every direct union read, exact route ordering, 50-request ceiling, expiry, encrypted evidence, unknown-field handling, stop/no-retry behavior and 15-second spacing are unchanged. No POST, create model, receipt marker or deployment gate changes.

A preparation tool must select every family focus required by its proof contract. This field does not prove the proposed selection is sufficient. For a later child package, preserve anchor and requested reciprocal parent/child reads. Do not omit a focus just because a previous package had that graph. Current user edits still need fresh profile reads. Do not claim fewer reads protect against hidden duplicates or unknown merge state.

Synthetic tests cover legacy-identical defaults, full explicit-list identity, all pinned profile and union reads retained, subset output, malformed/out-of-scope/duplicate/empty lists refused before transport, schema-1 refusal, fixed pacing/order/budget and no replay/mutation. No live deployment or traffic change is authorized by these tests.
