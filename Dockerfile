# The pages are built first, and then served by the backend: one address, one process.
FROM node:22-slim AS pages
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.13-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
# The folders stay as in the repository, because the code finds the pages and the rules review from there.
WORKDIR /app/backend
COPY backend/ ./
RUN pip install --no-cache-dir -e .
COPY docs/ /app/docs/
COPY --from=pages /app/frontend/dist /app/frontend/dist
EXPOSE 9000
CMD ["python", "-m", "app"]
