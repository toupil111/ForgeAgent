.PHONY: help install dev api worker web lint typecheck test test-integration eval eval-model migrate compose-up compose-app compose-down deployment-check tls-smoke backup recovery-drill capacity-baseline release-gate

help:
	@echo "Targets: install dev api worker web lint typecheck test test-integration eval eval-model migrate compose-up compose-app compose-down deployment-check tls-smoke backup recovery-drill capacity-baseline release-gate"

install:
	python3 -m venv .venv
	.venv/bin/python -m pip install -e "./backend[dev]"
	cd frontend && npm ci

dev:
	@echo "Start infrastructure with 'make compose-up', then run 'make api' and 'make web' in separate terminals."

api:
	.venv/bin/uvicorn forgeagent_api.main:app --reload --host 127.0.0.1 --port 8000

worker:
	.venv/bin/python -m forgeagent_worker.main

web:
	cd frontend && npm run dev

lint:
	.venv/bin/ruff check backend/apps backend/packages backend/tests backend/migrations evals
	.venv/bin/ruff format --check backend/apps backend/packages backend/tests backend/migrations evals
	cd frontend && npm run lint

typecheck:
	.venv/bin/mypy backend/apps backend/packages evals
	cd frontend && npm run type-check

test:
	cd backend && ../.venv/bin/pytest
	cd frontend && npm run test

# 集成测试需要已启动的 PostgreSQL 和最新 Alembic 迁移。
test-integration:
	cd backend && FORGEAGENT_INTEGRATION=1 ../.venv/bin/pytest tests/integration

# 固定样本检查路由、审批、上下文、知识引用和设备教程安全契约；真实 LLM 评估待接入。
eval:
	.venv/bin/python evals/run_m3.py
	.venv/bin/python evals/run_m4_context.py
	.venv/bin/python evals/run_m7_knowledge.py
	.venv/bin/python evals/run_m10_tutorial.py

# 显式在线评估真实模型；结果仅写入本地忽略目录，需人工复核。
eval-model:
	.venv/bin/python evals/run_m5_model.py --online

migrate:
	cd backend && ../.venv/bin/alembic upgrade head

compose-up:
	docker compose up -d postgres redis

compose-app:
	docker compose --profile app up -d --build

compose-down:
	docker compose down

deployment-check:
	.venv/bin/python infra/scripts/check_deployment.py

tls-smoke:
	./infra/scripts/tls_smoke.sh

backup:
	./infra/scripts/backup.sh

recovery-drill:
	./infra/scripts/recovery_drill.sh

capacity-baseline:
	.venv/bin/python infra/scripts/capacity_baseline.py

release-gate:
	./infra/scripts/release_gate.sh
