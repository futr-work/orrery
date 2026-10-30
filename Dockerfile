FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY *.py ./
COPY public ./public
COPY docs/research/backlinko/principles.jsonl ./docs/research/backlinko/principles.jsonl
COPY docs/research/directory-discovery ./docs/research/directory-discovery
RUN mkdir -p /data && chown -R 65532:65532 /app /data
USER 65532:65532
EXPOSE 8787
ENTRYPOINT ["python", "cloudflare_server.py", "--port", "8787", "--data-dir", "/data"]
