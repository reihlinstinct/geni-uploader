# Explicit primary-ready entry

Issue #884. A new receipt and independent consumer both reported custody/storage.
This does not establish which control was selected or reproduce a mode-loss bug.
The generic landing presents separate adjacent storage and ready forms, so the
specific correction removes that choice from a dedicated entry.

GET /primary-ready offers only the fixed /login-primary-ready identity form.
That same-origin POST puts only a fixed /primary-ready return path into the
existing consumed GitHub login state. The authenticated callback returns to the
explicit confirmation, never starts Geni authorization automatically. The page
has one form, POST /start-ready, with destination PRIMARY and requested mode
PRIMARY UPLOAD-READY stated before the button. Storage/secondary options are not
present. There is no query-selected mode, arbitrary redirect, new session bypass,
state/bundle schema expansion, new credential, policy mutation or gate change.
The existing /start-ready server opt-in and owner checks remain authoritative.

Chrome loopback tests use synthetic identity cookies and intercept the outbound
Geni navigation without contacting Geni. They verify the actual form action,
submitted path and ready mode retained in consumed-server-state preparation.
Unit tests verify fixed login return, no implicit Geni start, configuration
failure, cross-origin/query rejection and arbitrary/mixed return-path rejection.
The existing callback tests decrypt both synthetic pending and final writes and
verify ready/custody policies independently. Receipt remains historical API
acknowledgement, current consumer observation and live owner checks stay separate.

Before another user connection: independent review, exact-head checks, normal
integration, deployed-byte replay, and pixel inspection of the explicit mode
screen. No claim that earlier user selection was wrong, no blind reconnect,
no migration of current custody credentials and no profile changes.

A third real Chrome test starts with no identity cookie, submits the dedicated
login form, intercepts only the GitHub outbound redirect on loopback, executes
the real callback handler with controlled synthetic GitHub responses, and
follows its signed-cookie redirect back to /primary-ready. It then submits the
actual ready confirmation and verifies destination/mode in issued state. No real
GitHub or Geni request is made. This proves the fresh local browser roundtrip,
not the real user session or earlier failure cause.
