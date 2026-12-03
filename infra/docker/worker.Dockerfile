FROM python:3.12-slim

WORKDIR /app
# Worker 装入同一套 Harness Core，但作为独立进程消费 Redis 队列。
COPY backend ./backend
RUN pip install --no-cache-dir -e ./backend

CMD ["python", "-m", "forgeagent_worker.main"]
