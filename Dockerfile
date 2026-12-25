# Generic pullable runtime image for the user-run Geni uploader (issue #49).
# Carries the REVIEWED uploader script pinned in the image; the runtime repo
# is DATA only - no family material, no repository name, no credentials are
# baked in. Safe to publish to a public registry; audit with
# `podman history` before pushing.
# Build context: the repository root (publish-image.yml builds with `docker build .`):
#   docker build -t geni-uploader .
# Base pinned by multi-arch index digest (resolved 2026-10-25).
FROM python:3.12-slim@sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
ENV PYTHONPATH=/opt/pkg
RUN apt-get update \
 && apt-get install -y --no-install-recommends git ca-certificates \
 && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir "PyYAML==6.0.3"
COPY src/geni_uploader/client/upload.py /opt/geni_upload.py
COPY src/geni_uploader/client/cli_spec.py /opt/cli_spec.py
COPY src/geni_uploader/client/source_details.py /opt/source_details.py
COPY src/geni_uploader/presentation/plan_report.py /opt/plan_report.py
COPY src/geni_uploader/presentation/visual_plan.py /opt/visual_plan.py
COPY src/geni_uploader/__init__.py /opt/pkg/geni_uploader/__init__.py
COPY src/geni_uploader/presentation/__init__.py /opt/pkg/geni_uploader/presentation/__init__.py
COPY src/geni_uploader/presentation/plan_report.py /opt/pkg/geni_uploader/presentation/plan_report.py
COPY src/geni_uploader/presentation/visual_plan.py /opt/pkg/geni_uploader/presentation/visual_plan.py
COPY src/geni_uploader/client/__init__.py /opt/pkg/geni_uploader/client/__init__.py
COPY src/geni_uploader/client/cli_spec.py /opt/pkg/geni_uploader/client/cli_spec.py
COPY src/geni_uploader/client/upload.py /opt/pkg/geni_uploader/client/upload.py
COPY src/geni_uploader/client/source_details.py /opt/pkg/geni_uploader/client/source_details.py
COPY src/geni_uploader/client/source_admission.py /opt/pkg/geni_uploader/client/source_admission.py
COPY src/geni_uploader/core/__init__.py /opt/pkg/geni_uploader/core/__init__.py
COPY src/geni_uploader/core/source_preflight.py /opt/pkg/geni_uploader/core/source_preflight.py
COPY entrypoint.sh /usr/local/bin/geni-uploader-entrypoint
RUN chmod 755 /usr/local/bin/geni-uploader-entrypoint
ENTRYPOINT ["/usr/local/bin/geni-uploader-entrypoint"]
CMD []

