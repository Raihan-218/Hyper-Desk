FROM python:3.13-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 MODEL_CACHE_DIR=/models
WORKDIR /code
RUN useradd --create-home appuser && install -d -o appuser /models

# Installed before the code is copied, so editing code doesn't reinstall everything.
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

USER appuser
# The embedding model goes into the image, so the app never downloads anything when it runs.
# Keep the name the same as MODEL in app/retrieval/embedding.py.
RUN python -c "from fastembed import TextEmbedding; TextEmbedding('BAAI/bge-small-en-v1.5', cache_dir='/models')"
ENV HF_HUB_OFFLINE=1


# For development and tests. Docker Compose uses this stage and puts your code on top of it.
FROM base AS dev
USER root
COPY requirements-dev.txt ./
RUN pip install --no-cache-dir -r requirements-dev.txt
USER appuser
COPY . .


# For a server: only what the app needs to run. This stage is the last one, so it is the default.
FROM base AS server
COPY migrations ./migrations
COPY app ./app
# Compiled once here instead of at every start.
USER root
RUN python -m compileall -q app migrations
USER appuser
EXPOSE 8000
CMD ["python", "-m", "app.server"]
