FROM node:22-alpine AS frontend
WORKDIR /src/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    XUNBIT_CONFIG=/config/config.json \
    XUNBIT_FRONTEND_DIST=/app/frontend/dist

COPY pyproject.toml README.md ./
COPY src ./src
COPY --from=frontend /src/frontend/dist ./frontend/dist
RUN pip install --no-cache-dir .

EXPOSE 8080
VOLUME ["/config", "/data"]
CMD ["xunbit"]
