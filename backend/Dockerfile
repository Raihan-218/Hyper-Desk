FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 MODEL_CACHE_DIR=/models
WORKDIR /code
RUN useradd --create-home appuser && install -d -o appuser /models

# Installed before the code is copied, so editing code doesn't reinstall everything.
COPY requirements.txt requirements-dev.txt ./
RUN pip install --no-cache-dir -r requirements-dev.txt

USER appuser
# The embedding model goes into the image, so the app never downloads anything when it runs.
# Keep the name the same as MODEL in app/retrieval/embedding.py.
RUN python -c "from fastembed import TextEmbedding; TextEmbedding('BAAI/bge-small-en-v1.5', cache_dir='/models')"
ENV HF_HUB_OFFLINE=1

COPY . .

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
