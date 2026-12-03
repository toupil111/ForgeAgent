FROM python:3.12-slim

WORKDIR /app
# 仅用于本地 M7.2 网络和合同验收，不包含真实 MES/ERP 连接。
COPY backend ./backend
RUN pip install --no-cache-dir -e ./backend

EXPOSE 8090
CMD ["uvicorn", "forgeagent_manufacturing_source.main:app", "--app-dir", "backend/apps/manufacturing_source", "--host", "0.0.0.0", "--port", "8090", "--no-access-log"]
