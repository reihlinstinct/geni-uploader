"""Two-way doc-vs-code check for CLI entry points and environment variables (#511).

Every CLI flag and subcommand/choice of the repo's argparse entry points, every
entrypoint.sh container alias, and every environment variable the code reads
must be documented in its designated docs; every flag, subcommand and env token
the designated docs present in an invocation context must exist in the code.
Scope is the CLI/env surface only: module-internal Python APIs are covered by
their own pinned doc tests. Positional dest names are not a typed surface, so a
positional-bearing script is instead required to show an invocation span.
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ALLOWLIST = ROOT / '.github' / 'docs-vs-code-allowlist.txt'

# Entry point script -> designated docs that must document its CLI surface.
ENTRY_POINTS = {
    'src/geni_uploader/client/citation_ui_check.py': ['docs/citation-ui-checker-design.md'],
    'src/geni_uploader/client/citation_manifest.py': ['docs/citation-ui-checker-design.md'],
    'src/geni_uploader/client/citation_plan.py': ['docs/citation-ui-checker-design.md'],
    'geni_upload.py': ['docs/usage.md', 'docs/geni-token.md',
                       'docs/API-CLIENT-DESIGN.md', 'docs/guid-resolution.md',
                       'README.md'],
    'source_details.py': ['docs/usage.md', 'docs/source-details-design.md'],
    'src/geni_uploader/client/probe.py': ['docs/local-parent-probe.md'],
    'parent_plan.py': ['docs/parent-plan.md'],
    'parent_output.py': ['docs/human-parent-output-review.md'],
    'visual_plan.py': ['docs/private-visual-plan.md'],
    'tools/image_provenance.py': ['docs/image-release.md'],
    'tools/check_repo_layout.py': ['docs/repo-layout.md'],
    'tools/check_public_placeholders.py': ['docs/synthetic-personas.md'],
    'tools/render_persona_docs.py': ['docs/synthetic-personas.md'],
    'tools/check_private_terms.py': ['docs/synthetic-personas.md'],
    'tools/check_credentials.py': ['docs/credential-format-scan.md'],
    'tools/private_source_preflight.py': ['docs/private-source-preflight.md'],
    'tools/image_descriptor.py': ['docs/image-release.md'],
    'tools/strict_image/strict_release.py': ['docs/strict-image-release/README.md'],
    'tools/build_man_pages.py': ['README.md'],
}

# Environment variable -> designated docs that must mention it.
ENV_DOCS = {
    'FORBIDDEN_IDENTIFIERS': ['docs/synthetic-personas.md'],
    'FORBIDDEN_IDENTIFIERS_REQUIRED': ['docs/synthetic-personas.md'],
    **{key: ['docs/primary-union-child-create.md'] for key in (
        'PRIMARY_UNION_EXISTING_CONFIRM', 'PRIMARY_UNION_CONFIG_JSON',
        'PRIMARY_UNION_CONFIG_SHA256', 'PRIMARY_UNION_CONFIRM', 'PRIMARY_UNION_DEBUG',
        'PRIMARY_UNION_EXECUTOR_SHA', 'PRIMARY_UNION_OUTPUT_DIR', 'PRIMARY_UNION_TREE_PAT')},
    **{key: ['docs/primary-profile-edit.md'] for key in (
        'PRIMARY_EDIT_CONFIG_JSON', 'PRIMARY_EDIT_CONFIG_SHA256', 'PRIMARY_EDIT_CONFIRM',
        'PRIMARY_EDIT_DEBUG', 'PRIMARY_EDIT_EXECUTOR_SHA', 'PRIMARY_EDIT_OUTPUT_DIR',
        'PRIMARY_EDIT_TREE_PAT')},
    **{key: ['docs/primary-household-create.md'] for key in (
        'PRIMARY_CREATE_EXISTING_CONFIRM', 'PRIMARY_CREATE_CONFIG_JSON', 'PRIMARY_CREATE_CONFIG_SHA256', 'PRIMARY_CREATE_CONFIRM',
        'PRIMARY_CREATE_DEBUG', 'PRIMARY_CREATE_EXECUTOR_SHA', 'PRIMARY_CREATE_OUTPUT_DIR',
        'PRIMARY_CREATE_TREE_PAT')},
    **{key: ['docs/primary-relative-parent-addition.md'] for key in (
        'PRIMARY_RELATIVE_PARENT_CONFIG_JSON', 'PRIMARY_RELATIVE_PARENT_CONFIG_SHA256',
        'PRIMARY_RELATIVE_PARENT_CONFIRM', 'PRIMARY_RELATIVE_PARENT_DEBUG',
        'PRIMARY_RELATIVE_PARENT_EXECUTOR_SHA', 'PRIMARY_RELATIVE_PARENT_EXISTING_CONFIRM',
        'PRIMARY_RELATIVE_PARENT_OUTPUT_DIR', 'PRIMARY_RELATIVE_PARENT_TREE_PAT')},
    'PRIVATE_REPO_URL': ['docs/private-source-preflight.md'],
    'PAIR_CONFIG_JSON': ['docs/parent-pair-batch-protected-workflow.md'],
    'PAIR_CONFIG_SHA256': ['docs/parent-pair-batch-protected-workflow.md'],
    'PAIR_CONFIRM': ['docs/parent-pair-batch-protected-workflow.md'],
    'PAIR_DEBUG': ['docs/parent-pair-batch-protected-workflow.md'],
    'PAIR_EXECUTOR_SHA': ['docs/parent-pair-batch-protected-workflow.md'],
    'PAIR_OUTPUT_DIR': ['docs/parent-pair-batch-protected-workflow.md'],
    'PAIR_TREE_PAT': ['docs/parent-pair-batch-protected-workflow.md'],

    **{key: ['docs/source-slot-bridge.md'] for key in (
        'BRIDGE_EXECUTOR_SHA', 'BRIDGE_CONFIRM', 'BRIDGE_SOURCE_UPDATED_AT',
        'BRIDGE_SOURCE_VALUE', 'BRIDGE_WRITER', 'PATH')},
    **{key: ['docs/protected-source-approval.md'] for key in (
        'SOURCE_EXECUTOR_SHA', 'SOURCE_CONFIG_SHA256', 'SOURCE_MODE',
        'SOURCE_CONFIRM', 'SOURCE_PACKAGE_JSON', 'SOURCE_PLAN_RUN_ID',
        'SOURCE_TEMP', 'SOURCE_TREE_PAT', 'PRIMARY_SOURCE_TOKEN', 'PRIMARY_SOURCE_BUNDLE',
        'SOURCE_PLAN_SSH_KEY', 'SOURCE_SEPARATE_PACKAGE', 'GIT_SSH_COMMAND')},
    **{key: ['docs/name-update-dependent-child.md'] for key in (
        'MIXED_CHILD_CONFIG_JSON', 'MIXED_CHILD_CONFIG_SHA256', 'MIXED_CHILD_CONFIRM',
        'MIXED_CHILD_DEBUG', 'MIXED_CHILD_EXECUTOR_SHA', 'MIXED_CHILD_OUTPUT_DIR',
        'MIXED_CHILD_TREE_PAT')},
    **{key: ['docs/union-single-child-pilot.md'] for key in (
        'UNION_CHILD_CONFIG_JSON', 'UNION_CHILD_CONFIG_SHA256', 'UNION_CHILD_CONFIRM',
        'UNION_CHILD_DEBUG', 'UNION_CHILD_EXECUTOR_SHA', 'UNION_CHILD_OUTPUT_DIR',
        'UNION_CHILD_TREE_PAT')},
    **{key: ['docs/protected-source-approval.md'] for key in (
        'ONE_TARGET_READ_CONFIG_JSON', 'ONE_TARGET_READ_CONFIG_SHA256',
        'ONE_TARGET_READ_EXECUTOR_SHA', 'ONE_TARGET_READ_CONFIRM', 'ONE_TARGET_READ_OUTPUT_DIR')},
    'RECONCILE_INCLUDE_FAILURE_STAGE': ['docs/source-read-reconcile.md'],
    'RECONCILE_INCLUDE_ACCOUNT_FAILURE_DETAIL': ['docs/source-read-reconcile.md'],
    'RECONCILE_INCLUDE_VALIDATION_RULE': ['docs/source-read-reconcile.md'],
    'RELATIVE_MODE': ['docs/protected-profile-name-update.md'],
    **{key: ['docs/protected-relative-siblings.md'] for key in (
        'RELATIVE_CONFIG_JSON', 'RELATIVE_CONFIG_SHA256', 'RELATIVE_EXECUTOR_SHA',
        'RELATIVE_CONFIRM', 'RELATIVE_OUTPUT_DIR', 'RELATIVE_DEBUG', 'RELATIVE_TREE_PAT')},
    **{key: ['docs/parent-boundary-reconciliation.md'] for key in (
        'RECONCILE_CONFIG_JSON', 'RECONCILE_CONFIG_SHA256', 'RECONCILE_EXECUTOR_SHA',
        'RECONCILE_CONFIRM', 'RECONCILE_OUTPUT_DIR', 'RECONCILE_DEBUG', 'RECONCILE_TREE_PAT')},
    **{key: ['docs/protected-profile-title-gender-photo.md'] for key in (
        'TGP_MODE', 'TGP_CONFIG_JSON', 'TGP_CONFIG_SHA256', 'TGP_EXECUTOR_SHA',
        'TGP_CONFIRM', 'TGP_OUTPUT_DIR', 'TGP_DEBUG', 'TGP_TREE_PAT')},
    **{key: ['docs/synthetic-personas.md'] for key in (
        'CI', 'GITHUB_ACTIONS', 'GITHUB_BASE_REF', 'GITHUB_EVENT_PATH',
        'PRIVATE_TERMS_KEY')},
    **{key: ['docs/protected-parent-addition.md'] for key in (
        'PARENT_CONFIG_JSON', 'PARENT_CONFIG_SHA256', 'PARENT_EXECUTOR_SHA',
        'PARENT_CONFIRM', 'PARENT_OUTPUT_DIR', 'PARENT_DEBUG', 'PARENT_TREE_PAT')},
    **{key: ['docs/relative-parent-addition.md'] for key in (
        'RELATIVE_PARENT_CONFIG_JSON', 'RELATIVE_PARENT_CONFIG_SHA256',
        'RELATIVE_PARENT_EXECUTOR_SHA', 'RELATIVE_PARENT_CONFIRM',
        'RELATIVE_PARENT_OUTPUT_DIR', 'RELATIVE_PARENT_DEBUG',
        'RELATIVE_PARENT_TREE_PAT')},
    **{key: ['docs/guarded-family-additions.md'] for key in (
        'FAMILY_CONFIG_JSON', 'FAMILY_CONFIG_SHA256', 'FAMILY_EXECUTOR_SHA',
        'FAMILY_CONFIRM', 'FAMILY_OUTPUT_DIR', 'FAMILY_DEBUG')},
    'GENI_ACCESS_TOKEN': ['docs/usage.md', 'docs/API-CLIENT-DESIGN.md'],
    'GENI_OAUTH_REFRESH_BUNDLE': ['docs/geni-token.md'],
    'GENI_API_BASE': ['docs/API-CLIENT-DESIGN.md'],
    'GENI_UPLOAD_E2E': ['docs/API-CLIENT-DESIGN.md'],
    'GENI_PLAN_REPORT': ['docs/usage.md'],
    'GENI_SOURCE_PREFLIGHT_PATH': ['docs/API-CLIENT-DESIGN.md'],
    'GENI_SOURCE_DATA_SHA': ['docs/API-CLIENT-DESIGN.md'],
    'GENI_SOURCE_IMAGE_DIGEST': ['docs/API-CLIENT-DESIGN.md'],
    'GENI_UPLOAD_REF': ['docs/usage.md', 'README.md'],
    'GENI_VISUAL_PLAN': ['docs/private-visual-plan.md'],
    'GENI_UPLOAD_REPO': ['docs/usage.md', 'docs/geni-token.md', 'README.md'],
    'GENI_UPLOAD_EXPECT_SHA': ['docs/usage.md', 'README.md'],
    'GH_TOKEN_FILE': ['docs/usage.md'],
    'HOME': ['README.md'],
    'PREFIX': ['README.md'],
    'FATHER_JOB_READ_TOKEN': ['docs/protected-father-job.md'],
    'FATHER_JOB_RELEASE_JSON': ['docs/protected-father-job.md'],
    'FATHER_JOB_RELEASE_SHA256': ['docs/protected-father-job.md'],
    'GITHUB_ACTOR_ID': ['docs/protected-father-job.md'],
    'GITHUB_EVENT_NAME': ['docs/protected-father-job.md', 'docs/one-time-parent-pilot.md'],
    'GITHUB_REF': ['docs/protected-father-job.md', 'docs/one-time-parent-pilot.md'],
    'GITHUB_REPOSITORY': ['docs/protected-father-job.md', 'docs/one-time-parent-pilot.md'],
    'GITHUB_RUN_ATTEMPT': ['docs/protected-father-job.md', 'docs/one-time-parent-pilot.md'],
    'GITHUB_RUN_ID': ['docs/protected-father-job.md', 'docs/one-time-parent-pilot.md'],
    'GITHUB_SHA': ['docs/protected-father-job.md', 'docs/one-time-parent-pilot.md'],
    'PROBE_CONFIRM': ['docs/secondary-readonly-evidence.md'],
    'PROBE_MERGE_POLICY': ['docs/secondary-readonly-evidence.md'],
    'PROBE_OUTPUT_DIR': ['docs/secondary-readonly-evidence.md'],
    'PROBE_RECIPIENT': ['docs/secondary-readonly-evidence.md'],
    'PROBE_RUN_ATTEMPT': ['docs/secondary-readonly-evidence.md'],
    'SECONDARY_PROBE_CONNECTION_JSON': ['docs/secondary-readonly-evidence.md'],
    'SECONDARY_PROBE_TOKEN': ['docs/secondary-readonly-evidence.md'],
    'TOKEN_PROBE_CREDENTIAL': ['docs/token-probe.md'],
    'PILOT_DEBUG': ['docs/one-time-parent-pilot.md'],
    'PILOT_CONFIRM': ['docs/one-time-parent-pilot.md'],
    'PILOT_CONFIG_JSON': ['docs/one-time-parent-pilot.md'],
    'PILOT_CONFIG_SHA256': ['docs/one-time-parent-pilot.md'],
    'PILOT_EXECUTOR_SHA': ['docs/one-time-parent-pilot.md'],
    'PILOT_OUTPUT_DIR': ['docs/one-time-parent-pilot.md'],
    'DIAGNOSTIC_DEBUG': ['docs/pilot-get-diagnostics.md'],
    'DIAGNOSTIC_MODE': ['docs/pilot-get-diagnostics.md'],
    'DIAGNOSTIC_CONFIRM': ['docs/pilot-get-diagnostics.md'],
    'DIAGNOSTIC_CONFIG_JSON': ['docs/pilot-get-diagnostics.md'],
    'DIAGNOSTIC_CONFIG_SHA256': ['docs/pilot-get-diagnostics.md'],
    'DIAGNOSTIC_EXECUTOR_SHA': ['docs/pilot-get-diagnostics.md'],
    'DIAGNOSTIC_OUTPUT_DIR': ['docs/pilot-get-diagnostics.md'],
    'FAMILY_TREE_PAT': ['docs/one-time-parent-pilot.md'],
    'GENI_SECONDARY_ACCESS_TOKEN': ['docs/one-time-parent-pilot.md',
                                    'docs/secondary-readonly-evidence.md'],
    'GITHUB_ACTOR': ['docs/one-time-parent-pilot.md'],
    'GITHUB_TRIGGERING_ACTOR': ['docs/one-time-parent-pilot.md'],
    'HOUSEHOLD_CREATE_CONFIG_JSON': ['docs/geni-protected-household-create.md'],
    'HOUSEHOLD_CREATE_CONFIG_SHA256': ['docs/geni-protected-household-create.md'],
    'HOUSEHOLD_CREATE_CONFIRM': ['docs/geni-protected-household-create.md'],
    'HOUSEHOLD_CREATE_DEBUG': ['docs/geni-protected-household-create.md'],
    'HOUSEHOLD_CREATE_EXECUTOR_SHA': ['docs/geni-protected-household-create.md'],
    'HOUSEHOLD_CREATE_OUTPUT_DIR': ['docs/geni-protected-household-create.md'],
    'HOUSEHOLD_CREATE_TREE_PAT': ['docs/geni-protected-household-create.md'],
    **{name: ['docs/primary-household-read.md'] for name in (
        'PRIMARY_READ_CONFIG_JSON', 'PRIMARY_READ_CONFIG_SHA256', 'PRIMARY_READ_EXECUTOR_SHA',
        'PRIMARY_READ_CONFIRM', 'PRIMARY_READ_OUTPUT_DIR')},
    'HOUSEHOLD_CONFIG_JSON': ['docs/parent-household-read.md'],
    'HOUSEHOLD_CONFIG_SHA256': ['docs/parent-household-read.md'],
    'HOUSEHOLD_CONFIRM': ['docs/parent-household-read.md'],
    'HOUSEHOLD_EXECUTOR_SHA': ['docs/parent-household-read.md'],
    'HOUSEHOLD_OUTPUT_DIR': ['docs/parent-household-read.md'],
    'SNAPSHOT_CONFIG_JSON': ['docs/bounded-tree-snapshot.md'],
    'SNAPSHOT_CONFIG_SHA256': ['docs/bounded-tree-snapshot.md'],
    'SNAPSHOT_CONFIRM': ['docs/bounded-tree-snapshot.md'],
    'SNAPSHOT_EXECUTOR_SHA': ['docs/bounded-tree-snapshot.md'],
    'SNAPSHOT_OUTPUT_DIR': ['docs/bounded-tree-snapshot.md'],
    **{name: ['docs/tree-crawl.md'] for name in (
        'CRAWL_CONFIG_JSON', 'CRAWL_CONFIG_SHA256', 'CRAWL_EXECUTOR_SHA', 'CRAWL_CONFIRM',
        'CRAWL_OUTPUT_DIR')},
    'BASELINE_CONFIG_JSON': ['docs/read-only-relative-baseline.md'],
    'BASELINE_CONFIG_SHA256': ['docs/read-only-relative-baseline.md'],
    'BASELINE_CONFIRM': ['docs/read-only-relative-baseline.md'],
    'BASELINE_EXECUTOR_SHA': ['docs/read-only-relative-baseline.md'],
    'BASELINE_OUTPUT_DIR': ['docs/read-only-relative-baseline.md'],
    'BASELINE_TREE_PAT': ['docs/read-only-relative-baseline.md'],
}

# Doc-side token patterns treated as environment variables.
ENV_TOKEN = re.compile(
    r'\b(GENI_[A-Z0-9_]+|FATHER_JOB_[A-Z0-9_]+|PILOT_[A-Z0-9_]+'
    r'|(?:SECONDARY_)?PROBE_[A-Z0-9_]+|ONE_TIME_[A-Z0-9_]+'
    r'|MIXED_CHILD_(?:CONFIG_JSON|CONFIG_SHA256|CONFIRM|DEBUG|EXECUTOR_SHA|OUTPUT_DIR|TREE_PAT)|UNION_CHILD_(?:CONFIG_JSON|CONFIG_SHA256|CONFIRM|DEBUG|EXECUTOR_SHA|OUTPUT_DIR|TREE_PAT)|HOUSEHOLD_CREATE_(?:CONFIG_JSON|CONFIG_SHA256|CONFIRM|DEBUG|EXECUTOR_SHA|OUTPUT_DIR|TREE_PAT)|HOUSEHOLD_(?:CONFIG_JSON|CONFIG_SHA256|CONFIRM|EXECUTOR_SHA|OUTPUT_DIR)|SNAPSHOT_(?:CONFIG_JSON|CONFIG_SHA256|CONFIRM|EXECUTOR_SHA|OUTPUT_DIR)|BASELINE_[A-Z0-9_]+|RELATIVE_[A-Z0-9_]+|RECONCILE_[A-Z0-9_]+|PARENT_[A-Z0-9_]+|GITHUB_[A-Z0-9_]+|GH_TOKEN_FILE|TOKEN_PROBE_CREDENTIAL|FAMILY_TREE_PAT)\b')

# Command spans are scanned only after one of these markers; the marker
# selects the entry point whose surface is valid there.
MARKERS = {
    'tools/private_source_preflight.py': 'tools/private_source_preflight.py',
    'src/geni_uploader/client/upload.py': 'geni_upload.py',
    'src/geni_uploader/client/source_details.py': 'source_details.py',
    'src/geni_uploader/cli/parent_plan.py': 'parent_plan.py',
    'src/geni_uploader/cli/parent_output.py': 'parent_output.py',
    'src/geni_uploader/presentation/visual_plan.py': 'visual_plan.py',
    'src/geni_uploader/client/citation_ui_check.py': 'src/geni_uploader/client/citation_ui_check.py',
    'src/geni_uploader/client/citation_manifest.py': 'src/geni_uploader/client/citation_manifest.py',
    'src/geni_uploader/client/citation_plan.py': 'src/geni_uploader/client/citation_plan.py',
    'geni_upload.py': 'geni_upload.py',
    'ghcr.io/reihlinstinct/geni-uploader@': 'geni_upload.py',
    'source_details.py': 'source_details.py',
    'details-validate': 'source_details.py',
    'details-plan': 'source_details.py',
    'details-repair': 'source_details.py',
    'details-snapshot': 'source_details.py',
    'geni_uploader.client.probe': 'src/geni_uploader/client/probe.py',
    'parent_plan.py': 'parent_plan.py',
    'parent_output.py': 'parent_output.py',
    'visual_plan.py': 'visual_plan.py',
    'image_provenance.py': 'tools/image_provenance.py',
    'tools/check_repo_layout.py': 'tools/check_repo_layout.py',
    'tools/check_public_placeholders.py': 'tools/check_public_placeholders.py',
    'tools/render_persona_docs.py': 'tools/render_persona_docs.py',
    'tools/check_private_terms.py': 'tools/check_private_terms.py',
    'tools/check_credentials.py': 'tools/check_credentials.py',
    'image_descriptor.py': 'tools/image_descriptor.py',
    'tools/strict_image/strict_release.py': 'tools/strict_image/strict_release.py',
    'build_man_pages.py': 'tools/build_man_pages.py',
}

CODE_GLOBS = ['*.py', 'src/**/*.py', 'tools/**/*.py', 'scripts/**/*.py']
SHELL_GLOBS = ['*.sh', 'scripts/**/*.sh', 'tools/**/*.sh']


def allowlist():
    out = {}
    if ALLOWLIST.is_file():
        for line in ALLOWLIST.read_text(encoding='utf-8').splitlines():
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            token, _, reason = line.partition('#')
            token = token.strip()
            if not reason.strip():
                raise AssertionError(f'allowlist entry without a reason: {line}')
            out[token] = reason.strip()
    return out


def code_files():
    out = []
    for pattern in CODE_GLOBS:
        out.extend(ROOT.glob(pattern))
    return [p for p in out if 'test' not in p.name]


def shell_files():
    out = []
    for pattern in SHELL_GLOBS:
        out.extend(ROOT.glob(pattern))
    return sorted(set(out))


def _call_body(text, open_paren):
    """Return the argument body of a call, string-aware, from its '(' position."""
    depth, quote, i = 0, None, open_paren
    while i < len(text):
        c = text[i]
        if quote:
            if c == '\\':
                i += 1
            elif c == quote:
                quote = None
        elif c in "'\"":
            quote = c
        elif c == '(':
            depth += 1
        elif c == ')':
            depth -= 1
            if depth == 0:
                return text[open_paren + 1:i]
        i += 1
    return text[open_paren + 1:]


def _quoted(body):
    return [a or b for a, b in re.findall(r"'([^']*)'|\"([^\"]*)\"", body)]


def cli_surface_text(text):
    """The typed CLI surface of one argparse script."""
    surface = {'flags': set(), 'bool_flags': set(), 'subcommands': set(),
               'choices': set(), 'positionals': set()}
    for match in re.finditer(r'add_argument\(', text):
        body = _call_body(text, match.end() - 1)
        tokens = _quoted(body)
        flags = [t for t in tokens if t.startswith('-')]
        boolean = re.search(r"action\s*=\s*['\"]store_(?:true|false)['\"]", body)
        if flags:
            surface['flags'].update(flags)
            if boolean:
                surface['bool_flags'].update(flags)
        elif tokens:
            surface['positionals'].add(tokens[0])
        choices = re.search(r'choices\s*=\s*[\[\(]([^\]\)]*)', body)
        if choices:
            surface['choices'].update(_quoted(choices.group(1)))
    for match in re.finditer(r'add_parser\(', text):
        body = _call_body(text, match.end() - 1)
        name = re.match(r'\s*[\'"]([a-z][a-z0-9-]*)[\'"]', body)
        if name:
            surface['subcommands'].add(name.group(1))
    # Loop-registered subcommands: ("plan", cmd_plan) fed to add_parser(name),
    # with or without extra arguments such as help=....
    if re.search(r'add_parser\(\s*[a-z_]+\s*[,)]', text):
        for match in re.finditer(r"[\(]['\"]([a-z][a-z-]*)['\"]\s*,\s*cmd_", text):
            surface['subcommands'].add(match.group(1))
    # Indirect registrations: sub.choices["run"].add_argument(...).
    for match in re.finditer(r"choices\[['\"][a-z-]+['\"]\]\.add_argument\(", text):
        body = _call_body(text, match.end() - 1)
        flags = [t for t in _quoted(body) if t.startswith('-')]
        surface['flags'].update(flags)
        if re.search(r"action\s*=\s*['\"]store_(?:true|false)['\"]", body):
            surface['bool_flags'].update(flags)
    return surface


FACADE = re.compile(r"from (geni_uploader(?:\.[a-z_]+)+) import ([a-z_]+) as _implementation")


def _facade_target(text):
    facade = FACADE.search(text)
    if facade and 'sys.modules[__name__] = _implementation' in text:
        return 'src/' + facade.group(1).replace('.', '/') + '/' + facade.group(2) + '.py'
    return None


# Logical entry-point names (as cited in docs) -> packaged source path.
ENTRYPOINT_PATHS = {
    'geni_upload.py': 'src/geni_uploader/client/upload.py',
    'source_details.py': 'src/geni_uploader/client/source_details.py',
    'cli_spec.py': 'src/geni_uploader/client/cli_spec.py',
    'parent_plan.py': 'src/geni_uploader/cli/parent_plan.py',
    'parent_output.py': 'src/geni_uploader/cli/parent_output.py',
    'visual_plan.py': 'src/geni_uploader/presentation/visual_plan.py',
}


def cli_surface(script):
    script = ENTRYPOINT_PATHS.get(script, script)
    text = (ROOT / script).read_text(encoding='utf-8')
    target = _facade_target(text)
    if target:
        text = (ROOT / target).read_text(encoding='utf-8')
    return cli_surface_text(text)


def entrypoint_aliases():
    """Container subcommand aliases from entrypoint.sh case arms."""
    text = (ROOT / 'entrypoint.sh').read_text(encoding='utf-8')
    out = set()
    for arm in re.findall(r'(?m)^\s*([a-z0-9-]+(?:\|[a-z0-9-]+)*)\)', text):
        out.update(arm.split('|'))
    return out


def python_env_reads(text):
    out = set()
    out |= set(re.findall(r"\benviron\w*\.(?:get|pop)\(\s*['\"]([A-Z_][A-Z_0-9]*)['\"]", text))
    out |= set(re.findall(r"\benviron\w*\[\s*['\"]([A-Z_][A-Z_0-9]*)['\"]\s*\]", text))
    out |= set(re.findall(r"\benv\.(?:get|pop)\(\s*['\"]([A-Z_][A-Z_0-9]*)['\"]", text))
    out |= set(re.findall(r"\benv\[\s*['\"]([A-Z_][A-Z_0-9]*)['\"]\s*\]", text))
    out |= set(re.findall(r"\b(?:os\.)?getenv\(\s*['\"]([A-Z_][A-Z_0-9]*)['\"]", text))
    out |= set(re.findall(r"['\"]([A-Z_][A-Z_0-9]*)['\"]\s+in\s+[\w.]*environ\w*", text))
    return out


def shell_env_reads(text):
    """Env reads in a shell script: $X/${X} references to names never assigned.

    A self-defaulting assignment (X="${X:-default}") is a read with a
    fallback, not a local: the environment can override it.
    """
    assigned = set(re.findall(r'(?m)^\s*(?:export\s+)?([A-Z_][A-Z_0-9]*)=', text))
    self_defaulted = set(re.findall(
        r'(?m)^\s*(?:export\s+)?([A-Z_][A-Z_0-9]*)=["\']?\$\{\1:-', text))
    refs = set(re.findall(r'\$\{([A-Z_][A-Z_0-9]*)[^}]*\}', text))
    refs |= set(re.findall(r'\$([A-Z_][A-Z_0-9]*)', text))
    return refs - (assigned - self_defaulted)


def code_env_vars():
    out = set()
    for path in code_files():
        out |= python_env_reads(path.read_text(encoding='utf-8'))
    for path in shell_files():
        out |= shell_env_reads(path.read_text(encoding='utf-8'))
    return out


def doc_text(paths):
    return '\n'.join((ROOT / p).read_text(encoding='utf-8') for p in paths)


def code_spans(text):
    """Fenced blocks and inline backtick spans."""
    spans = re.findall(r'```[^\n]*\n(.*?)```', text, re.DOTALL)
    without_fences = re.sub(r'```[^\n]*\n.*?```', '', text, flags=re.DOTALL)
    spans += re.findall(r'`([^`\n]+)`', without_fences)
    return spans


def _marker_at(span):
    best = None
    for marker, script in MARKERS.items():
        idx = span.find(marker)
        if idx >= 0 and (best is None or idx < best[0]):
            best = (idx, script)
    return best


def walk_tokens(script, tokens, surface, allowed):
    """Flags and subcommand candidates from one command token stream."""
    stale_flags, stale_subcommands = [], []
    known_words = surface['subcommands'] | surface['choices']
    expect_value = False
    for token in tokens:
        token = token.rstrip('\\')
        if not token:
            continue
        if expect_value:
            expect_value = False
            continue
        flag = re.search(r'(?<![\w-])--[a-z][a-z0-9-]*', token)
        if token.startswith('-') and flag:
            name = flag.group(0)
            if name not in surface['flags'] and name not in allowed:
                stale_flags.append(name)
            elif '=' not in token and name not in surface['bool_flags']:
                expect_value = True
            continue
        if re.match(r'^[A-Z_][A-Z_0-9]*=', token):
            continue
        if '<' in token:
            expect_value = False
            if not token.endswith('>'):
                expect_value = True  # multi-word placeholder: skip through '>'
            continue
        if re.match(r'^([$/"\']|\d)', token):
            continue
        word = token.strip("`',;")
        if not re.fullmatch(r'[a-z][a-z0-9-]*', word):
            continue
        if known_words and word not in known_words and word not in allowed:
            stale_subcommands.append(word)
    return stale_flags, stale_subcommands


def stale_invocations(paths, surfaces, allowed):
    """Docs->code walk over the designated docs."""
    stale_flags, stale_subcommands = [], []
    for path in sorted(paths):
        for span in code_spans((ROOT / path).read_text(encoding='utf-8')):
            for script, tokens in command_windows(span):
                flags, subs = walk_tokens(script, tokens, surfaces[script], allowed)
                stale_flags += [f'{path}: {f} (as {script})' for f in flags]
                stale_subcommands += [f'{path}: {w} (as {script})' for w in subs]
    return stale_flags, stale_subcommands


def flags_in_spans(spans):
    """Flags appearing on marker lines (and continuations) in command spans."""
    out = {}
    for span in spans:
        for script, tokens in command_windows(span):
            for token in tokens:
                flag = re.search(r'(?<![\w-])--[a-z][a-z0-9-]*', token)
                if flag:
                    out.setdefault(script, set()).add(flag.group(0))
    return out


def documented_flags(paths):
    spans = []
    for path in paths:
        spans += code_spans((ROOT / path).read_text(encoding='utf-8'))
    return flags_in_spans(spans)


def documented_env_vars(paths):
    out = set()
    for path in paths:
        out |= set(ENV_TOKEN.findall((ROOT / path).read_text(encoding='utf-8')))
    return out


def documented_in_context(paths, token):
    """True when token appears in a command span after that script's marker."""
    for path in paths:
        for span in code_spans((ROOT / path).read_text(encoding='utf-8')):
            found = _marker_at(span)
            if found and re.search(r'(?<![\w-])' + re.escape(token) + r'(?![\w-])',
                                   span[found[0]:]):
                return True
    return False


def command_windows(span):
    """(script, tokens) per marker line in the span, with \\ continuations.

    Only the line holding the marker and its backslash-continuation lines are
    walked, so prose inside fences (tables, mermaid diagrams) is never read
    as a command.
    """
    out = []
    lines = span.splitlines()
    i = 0
    while i < len(lines):
        found = _marker_at(lines[i])
        if found is None:
            i += 1
            continue
        script = found[1]
        window = [lines[i]]
        while window[-1].rstrip().endswith('\\') and i + 1 < len(lines):
            i += 1
            window.append(lines[i])
        tokens = ' '.join(window).split()
        # Drop everything through the marker token.
        for pos, token in enumerate(tokens):
            for marker, owner in MARKERS.items():
                if owner == script and marker in token:
                    tail = token[token.find(marker) + len(marker):]
                    out.append((script, ([tail] if tail else []) + tokens[pos + 1:]))
                    break
            else:
                continue
            break
        i += 1
    return out


class CliDocsTest(unittest.TestCase):
    def test_every_cli_token_is_documented(self):
        allowed = allowlist()
        missing = []
        for script, docs in ENTRY_POINTS.items():
            text = doc_text(docs)
            surface = cli_surface(script)
            for token in sorted(surface['flags']):
                if token in allowed:
                    continue
                if not re.search(r'(?<![\w-])' + re.escape(token) + r'(?![\w-])', text):
                    missing.append(f'{script}: {token}')
            # Subcommands and choices name common words: require an
            # invocation context, not a bare-word mention.
            for token in sorted(surface['subcommands'] | surface['choices']):
                if token in allowed:
                    continue
                if not documented_in_context(docs, token):
                    missing.append(f'{script}: {token} (no invocation context)')
        for alias in sorted(entrypoint_aliases()):
            if alias not in allowed and not re.search(
                    r'(?<![\w-])' + re.escape(alias) + r'(?![\w-])',
                    doc_text(ENTRY_POINTS['source_details.py'])):
                missing.append(f'entrypoint.sh: {alias}')
        self.assertEqual(missing, [], f'CLI tokens missing from docs: {missing}')

    def test_every_entry_point_shows_an_invocation(self):
        missing = []
        for script, docs in ENTRY_POINTS.items():
            shown = False
            for path in docs:
                for span in code_spans((ROOT / path).read_text(encoding='utf-8')):
                    found = _marker_at(span)
                    if found and found[1] == script:
                        shown = True
            if not shown:
                missing.append(script)
        self.assertEqual(missing, [], f'entry points with no invocation span: {missing}')

    def test_documented_invocations_exist_in_code(self):
        allowed = allowlist()
        surfaces = {script: cli_surface(script) for script in ENTRY_POINTS}
        docs = sorted({d for ds in ENTRY_POINTS.values() for d in ds})
        stale_flags, stale_subcommands = stale_invocations(docs, surfaces, allowed)
        self.assertEqual(stale_flags, [], f'documented flags missing from code: {stale_flags}')
        self.assertEqual(stale_subcommands, [],
                         f'documented subcommands missing from code: {stale_subcommands}')

    def test_every_argparse_script_is_covered(self):
        allowed = allowlist()
        facade_targets = set()
        mapped_entries = set()
        for entry in ENTRY_POINTS:
            mapped = ENTRYPOINT_PATHS.get(entry, entry)
            mapped_entries.add(mapped)
            target = _facade_target((ROOT / mapped).read_text(encoding='utf-8'))
            if target:
                facade_targets.add(target)
        uncovered = []
        for path in code_files():
            rel = str(path.relative_to(ROOT))
            if rel in mapped_entries or rel in ENTRY_POINTS or rel in allowed or rel in facade_targets:
                continue
            if 'add_argument(' in path.read_text(encoding='utf-8'):
                uncovered.append(rel)
        self.assertEqual(uncovered, [],
                         f'argparse scripts neither mapped nor allowlisted: {uncovered}')

    def test_every_env_var_is_documented(self):
        allowed = allowlist()
        missing = []
        for var in sorted(code_env_vars()):
            if var in allowed:
                continue
            docs = ENV_DOCS.get(var)
            if docs is None:
                missing.append(f'{var}: no designated doc')
                continue
            if not re.search(r'\b' + re.escape(var) + r'\b', doc_text(docs)):
                missing.append(f'{var}: not in {docs}')
        self.assertEqual(missing, [], f'env vars missing from docs: {missing}')

    def test_every_documented_env_var_exists(self):
        known = code_env_vars() | set(allowlist())
        docs = sorted({d for ds in ENV_DOCS.values() for d in ds})
        stale = sorted(v for v in documented_env_vars(docs) if v not in known)
        self.assertEqual(stale, [], f'documented env vars missing from code: {stale}')

    def test_allowlist_entries_are_used(self):
        allowed = set(allowlist())
        used = set()
        for path in code_files():
            rel = str(path.relative_to(ROOT))
            if rel in allowed:
                used.add(rel)
        used |= code_env_vars() & allowed
        for script in ENTRY_POINTS:
            surface = cli_surface(script)
            used |= allowed & (surface['flags'] | surface['subcommands'] | surface['choices'])
        docs = sorted({d for ds in ENV_DOCS.values() for d in ds})
        used |= documented_env_vars(docs) & allowed
        unused = sorted(allowed - used)
        self.assertEqual(unused, [], f'stale allowlist entries: {unused}')

    def test_extraction_regressions(self):
        # Loop subcommands survive extra add_parser arguments (#516 shape).
        surface = cli_surface_text(
            'p = sub.add_parser(name, help="x")\n'
            'for name, fn in (("plan", cmd_plan), ("run", cmd_run)):\n'
            '    p = sub.add_parser(name, help="x")\n')
        self.assertIn('plan', surface['subcommands'])
        # Long-form flags are extracted alongside short forms.
        surface = cli_surface_text("p.add_argument('-q', '--quiet-mode')")
        self.assertEqual({'-q', '--quiet-mode'}, surface['flags'])
        # argparse choices are extracted.
        surface = cli_surface_text(
            'p.add_argument("mode", choices=["validate", "purge"])')
        self.assertEqual({'validate', 'purge'}, surface['choices'])
        # store_true marks a flag boolean.
        surface = cli_surface_text('p.add_argument("--sync-state", action="store_true")')
        self.assertIn('--sync-state', surface['bool_flags'])
        # env read forms: getenv, membership, shell $X/${X} minus locals.
        self.assertIn('NEW', python_env_reads('os.getenv("NEW")'))
        self.assertIn('NEW', python_env_reads('if "NEW" in os.environ:'))
        self.assertIn('NEW', shell_env_reads('echo $NEW\necho ${NEW}\nLOCAL=1\necho $LOCAL'))
        # A self-defaulting assignment is a read, not a local.
        self.assertIn('PREFIX', shell_env_reads('PREFIX="${PREFIX:-/usr/local}"'))
        self.assertNotIn('LOCAL', shell_env_reads('LOCAL=1\necho $LOCAL'))

    def test_doc_scan_catches_fake_tokens(self):
        # A fake flag after a marker is attributed to that entry point...
        found = flags_in_spans(['python geni_upload.py --totally-fake-flag value'])
        self.assertEqual({'geni_upload.py': {'--totally-fake-flag'}}, found)
        # ...and is not part of its real surface, so the two-way test fails on it.
        self.assertNotIn('--totally-fake-flag', cli_surface('geni_upload.py')['flags'])
        # No marker in the span: nothing is attributed (wrapper flags excluded).
        self.assertEqual({}, flags_in_spans(['podman run --rm --totally-fake-flag x']))
        # A documented nonexistent subcommand after a marker is caught.
        surfaces = {'geni_upload.py': cli_surface('geni_upload.py')}
        _, stale = _stale_from_spans(['python geni_upload.py frobnicate'], surfaces, set())
        self.assertEqual(['frobnicate (as geni_upload.py)'], stale)
        # A boolean flag does not swallow a following real subcommand.
        _, stale = _stale_from_spans(
            ['python source_details.py repair --sync-state --manifest x'], surfaces | {
                'source_details.py': cli_surface('source_details.py')}, set())
        self.assertEqual([], stale)
        # Loop-registered subcommands are extracted from the real script.
        self.assertIn('plan', cli_surface('geni_upload.py')['subcommands'])
        # A fake env-shaped token is caught by the env scanner.
        self.assertIn('PILOT_TOTALLY_FAKE', ENV_TOKEN.findall('PILOT_TOTALLY_FAKE=1'))


def _stale_from_spans(spans, surfaces, allowed):
    stale_flags, stale_subcommands = [], []
    for span in spans:
        for script, tokens in command_windows(span):
            flags, subs = walk_tokens(script, tokens, surfaces[script], allowed)
            stale_flags += flags
            stale_subcommands += [f'{w} (as {script})' for w in subs]
    return stale_flags, stale_subcommands


if __name__ == '__main__':
    unittest.main()
