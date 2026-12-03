FROM python:3.12-slim

WORKDIR /app
COPY backend ./backend
RUN pip install --no-cache-dir -e ./backend

CMD ["python", "-m", "forgeagent_knowledge_worker.main"]
