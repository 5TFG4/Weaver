FROM python:3.13-slim-bookworm
WORKDIR /app

# Reuse the same dependency files as backend — zero sync cost
COPY docker/backend/requirements.txt docker/backend/requirements.dev.txt /tmp/deps/
RUN pip install --no-cache-dir -r /tmp/deps/requirements.dev.txt \
    && rm -rf /tmp/deps

# The node binary Playwright bundles needs libatomic.so.1 since Playwright 1.65, and the
# failure is not test-time: `playwright install` runs node during the build, so without
# this library the image build itself dies before any test exists (F-28). Hence: apt first.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libatomic1 \
    && rm -rf /var/lib/apt/lists/*

# Install Playwright + Chromium browser binary
# F-29: the version specs must be quoted.  Unquoted, the shell reads ``>=1.40.0`` as a
# redirect — pip received only ``playwright`` and ``pytest-playwright``, and the build
# silently created files named ``=1.40.0`` and ``=0.5.0`` in /app.  So the image had no
# version floor at all while looking pinned, and left junk behind as proof.
RUN pip install --no-cache-dir "playwright>=1.40.0" "pytest-playwright>=0.5.0" \
    && playwright install chromium --with-deps

# Copy project source (tests + src needed for imports)
COPY . /app

# Default: run all E2E tests
CMD ["pytest", "tests/e2e/", "-v", "--timeout=120", "-o", "addopts="]
