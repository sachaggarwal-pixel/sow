# SOW Generator image. Built and pushed to Amazon ECR by .github/workflows/ci.yml.
#
# Default: the web API on port 8000 (needs SOW_WEB_USERNAME and SOW_WEB_PASSWORD_HASH):
#   docker run --rm -p 8000:8000 -v sow-data:/data -e SOW_WEB_USERNAME -e SOW_WEB_PASSWORD_HASH sow-generator
# CLI:
#   docker run --rm -v sow-data:/data -e ANTHROPIC_API_KEY sow-generator kb status
#
# Secrets are never baked in: pass them at run time.

FROM python:3.13-slim AS build
WORKDIR /src
COPY pyproject.toml ./
COPY src ./src
# Build wheels for the app and all its dependencies, so the runtime stage needs no build tools.
RUN pip wheel --no-cache-dir --wheel-dir /wheels .

FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    SOW_DATA_DIR=/data
RUN useradd --create-home --uid 10001 sow \
    && mkdir /data && chown sow:sow /data
COPY --from=build /wheels /wheels
RUN pip install --no-cache-dir --no-index /wheels/*.whl && rm -rf /wheels
USER sow
WORKDIR /home/sow
# Bake the local embedding model (~80 MB) into the image so the server needs no download at start.
RUN python -c "from sow_generator.knowledge.embeddings import LocalOnnxEmbeddings; LocalOnnxEmbeddings().embed_query('warm up')"
VOLUME ["/data"]
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)"
ENTRYPOINT ["sow"]
CMD ["web", "serve", "--host", "0.0.0.0", "--port", "8000"]
