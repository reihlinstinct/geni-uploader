# Private source preparation preflight

Issue #859 adds a maintainer-only manual diagnostic with no inputs and no Geni
credential. It uses FAMILY_TREE_PAT, PRIVATE_REPO_URL, PRIVATE_REF,
PRIVATE_EXPECT_SHA and MANIFEST_PATH, but prints only six fixed booleans.
The repository URL must be a strict HTTPS github.com repository URL;
no alternate host, credentials in URLs, redirects or traversal are accepted.
Requests are GET only. It checks credential acceptance, private repository access,
branch resolution, exact expected SHA and manifest existence. False stops the
chain; no response bodies, exceptions, identifiers or configured values are logged.
It neither clones nor writes any repository or calls Geni. A pass is diagnosis,
not upload approval or proof of git transport permissions.

Invocation: `python3 tools/private_source_preflight.py`.
