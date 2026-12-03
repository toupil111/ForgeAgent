FROM python:3.12-slim

WORKDIR /app
# API 与 Worker 使用同一个后端包，运行入口由 CMD 决定。
COPY backend ./backend
RUN pip install --no-cache-dir -e ./backend

EXPOSE 8000
CMD ["uvicorn", "forgeagent_api.main:app", "--app-dir", "backend/apps/api", "--host", "0.0.0.0", "--port", "8000"]
