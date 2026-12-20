FROM node:20-slim AS frontend
WORKDIR /fe
COPY frontend/package.json frontend/vite.config.js ./
COPY frontend/src ./src
COPY frontend/index.html ./
RUN npm install && npm run build

FROM python:3.10-slim
RUN apt-get update && apt-get install -y --no-install-recommends \
      ffmpeg libgl1 libglib2.0-0 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements/ requirements/
RUN pip install --no-cache-dir torch==2.3.1 torchvision==0.18.1 \
      --index-url https://download.pytorch.org/whl/cpu \
 && pip install --no-cache-dir -r requirements/base.txt \
      -r requirements/inference.txt -r requirements/development.txt
COPY backend/ backend/
COPY configs/ configs/
COPY scripts/ scripts/
COPY --from=frontend /fe/dist/ frontend/dist/
ENV PYTHONUNBUFFERED=1
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
