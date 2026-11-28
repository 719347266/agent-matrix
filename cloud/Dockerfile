FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.lock.txt ./
RUN pip install --no-cache-dir -r requirements.lock.txt
COPY pyproject.toml README.md alembic.ini ./
COPY superlist_cloud ./superlist_cloud
COPY migrations ./migrations
RUN pip install --no-cache-dir --no-deps . && useradd --uid 10001 --create-home cloud && mkdir -p /app/data && chown cloud:cloud /app/data
USER cloud
EXPOSE 8000
CMD ["uvicorn", "superlist_cloud.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-proxy-headers", "--no-access-log", "--ws-max-size", "90000", "--ws-max-queue", "4", "--log-level", "warning"]
