# Release Assistant PoC — one image, all three entry points.
#   docker run --env-file .env release-assistant demo
#   docker run --env-file .env release-assistant analyze owner/repo 42
#   docker run --env-file .env -p 8000:8000 release-assistant serve
FROM python:3.12-slim

WORKDIR /app

COPY pyproject.toml README.md ./
COPY release_assistant ./release_assistant
RUN pip install --no-cache-dir ".[server]"

COPY config.yaml ./
COPY demo ./demo
COPY evals ./evals

# Never run the agent as root.
RUN useradd --create-home --uid 10001 agent && chown -R agent:agent /app
USER agent

# serve mode additionally requires GITHUB_WEBHOOK_SECRET (fails closed without it).
EXPOSE 8000
ENTRYPOINT ["release-assistant"]
CMD ["--help"]
