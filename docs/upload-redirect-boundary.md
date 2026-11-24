# Authenticated upload transport redirects (#865)

The shared uploader transport now installs an explicit redirect handler that
refuses every redirect, including same-origin redirects. It never resends bearer
authentication or replays a POST at a redirected endpoint. Redirect responses
become terminal API errors; existing GET transient retry limits and immediate
429 abort behavior remain unchanged. Synthetic handler tests cover GET/POST,
301/302/303/307/308 and same-origin/cross-origin destinations without a socket
or real credential. They assert only the first endpoint receives a request.

No actual credential exposure is established. Default urllib redirect handling
was a potential bearer-forwarding path, including read-only PLAN. Source merge
alone is not deployed runtime protection: build and inspect a new immutable
image through the existing reviewed publish workflow, verify all baked files
and release descriptor, then separately review the exact image digest/pins.
No new live-token PLAN or RUN may use the older affected image. Response body
size limits are separate availability hardening, not claimed by this fix.
