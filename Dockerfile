# One image for both services (agent and web). R84, R125, ADR 0008.
# No build backend: the package is never installed; src/ is the one import root (PYTHONPATH).
# The first image build is a day step (network). compose runs this image as `agent` and as `web`.
FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7

# uv pinned to the version that wrote uv.lock (uv docs: copy the binary from a pinned uv image).
COPY --from=ghcr.io/astral-sh/uv:0.12.16@sha256:adc68cd785ca65ea25c0611043b0a00b4ea3a22e1b54102fc084406d888082ee /uv /bin/uv

ENV UV_PYTHON_DOWNLOADS=0 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/app/.venv

WORKDIR /app

# Dependencies only, exactly as uv.lock pins them (hashes checked); no dev group, no project install.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY src ./src
# Both Policy files baked in, root-owned and read-only (R3, R110): POLICY_PATH picks one.
COPY policy ./policy
RUN chmod 0555 /app/policy && chmod 0444 /app/policy/*.toml \
    && useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin mercatrix \
    && mkdir -p /data && chown 10001:10001 /data

# The ./kit wrapper on PATH, root-owned and read-only (R125): `kit init` runs as the README writes it.
COPY kit /usr/local/bin/kit
RUN chmod 0555 /usr/local/bin/kit

ENV PATH=/app/.venv/bin:$PATH
ENV PYTHONPATH=/app/src
ENV PYTHONUNBUFFERED=1

# Store, lock file and PAPER JSONL log live on a volume mounted at /data.
USER 10001
EXPOSE 8000
CMD ["python", "-m", "mercatrix.agent"]
