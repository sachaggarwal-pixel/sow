# SOW Generator CLI image. Built and pushed to Amazon ECR by .github/workflows/ci.yml.
#
#   docker run --rm -v sow-data:/data -e ANTHROPIC_API_KEY sow-generator kb status
#
# Secrets are never baked in: pass ANTHROPIC_API_KEY at run time.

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
VOLUME ["/data"]
ENTRYPOINT ["sow"]
CMD ["--help"]
