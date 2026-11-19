FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY *.py ./
COPY scripts/governor_measurements.py scripts/run_question_benchmark.py ./scripts/
COPY docs/inputs/callfinix-buyer-questions-v1.json ./docs/inputs/
COPY public ./public
COPY docs/research/backlinko/principles.jsonl ./docs/research/backlinko/principles.jsonl
COPY docs/research/directory-discovery ./docs/research/directory-discovery
RUN mkdir -p /data && chown -R 65532:65532 /app /data
USER 65532:65532
EXPOSE 8787
ENTRYPOINT ["python", "cloudflare_server.py", "--port", "8787", "--data-dir", "/data"]
