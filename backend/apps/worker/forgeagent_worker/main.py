"""后台进程：执行 Harness Agent Loop，并恢复 LangGraph 审批检查点。"""

import asyncio
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from adapters.manufacturing_http import (
    HttpEquipmentRepository,
    HttpManufacturingSourceClient,
    HttpProductionRepository,
    HttpQualityRepository,
)
from adapters.manufacturing_http.config import ManufacturingSourceSettings
from domain_services.equipment.demo_data import demo_records as equipment_demo_records
from domain_services.equipment.repository import EquipmentRepository, InMemoryEquipmentRepository
from domain_services.equipment.service import EquipmentSummaryService
from domain_services.manufacturing.access import ManufacturingDataScope, demo_manufacturing_scope
from domain_services.production.demo_data import demo_records
from domain_services.production.repository import InMemoryProductionRepository, ProductionRepository
from domain_services.quality.demo_data import demo_records as quality_demo_records
from domain_services.quality.repository import InMemoryQualityRepository, QualityRepository
from domain_services.quality.service import QualitySummaryService
from domain_services.reporting.analysis import OperationalAnalysisService
from domain_services.reporting.service import DailyReportService
from harness_core.adapters.demo import EchoTool
from harness_core.application.model_binding import ModelBinding
from harness_core.application.ports import ConversationContext, Model, Tool, ToolObservation
from harness_core.infrastructure.llm import DeepSeekResponsesModel, ModelSettings
from harness_core.infrastructure.postgres_runs import PostgresRunStore
from harness_core.infrastructure.redis_queue import RedisRunQueue
from harness_core.observability import (
    configure_json_logging,
    configure_tracing,
    get_tracer,
    link_from_traceparent,
    shutdown_tracing,
)
from harness_core.runtime.agent_loop import AgentLoop
from harness_core.runtime.context import ContextBuilder
from harness_core.tools.registry import Registry
from harness_core.workflows.approval import (
    ApprovalDecision,
    ApprovalGraphSnapshot,
    ApprovalWorkflow,
)
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from opentelemetry.context import Context
from platform_services.configuration.governance_repository import (
    PostgresGovernanceConfigStore,
)
from platform_services.configuration.repository import PostgresAgentConfigStore
from platform_services.configuration.tool_catalog import get_adapter
from platform_services.configuration.tool_repository import PostgresToolConfigStore
from platform_services.conversations.context import load_completed_turns
from platform_services.governance.langfuse_sink import LangfuseUsageSink
from platform_services.governance.repository import PostgresGovernanceStore
from platform_services.knowledge import PostgresKnowledgeStore
from platform_services.manufacturing_access.repository import PostgresManufacturingAccessStore
from pydantic import BaseModel
from redis.asyncio import Redis
from shared_kernel.config import get_settings
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from forgeagent_worker.evidence import SequentialEvidencePolicy
from forgeagent_worker.knowledge_evidence import KnowledgeEvidencePolicy
from forgeagent_worker.knowledge_tool import KnowledgeSearchTool
from forgeagent_worker.manufacturing_demo import (
    ManufacturingDailyAnalysisTool,
    ManufacturingDemoModel,
    ProductionDailyKpisTool,
)
from forgeagent_worker.manufacturing_evidence import ManufacturingEvidencePolicy
from forgeagent_worker.manufacturing_queries import parse_manufacturing_query

logger = logging.getLogger(__name__)
_LEASE_SECONDS = 30
_HEARTBEAT_SECONDS = 5
_RECOVERY_SCAN_SECONDS = 10
_CONTEXT_BUILDER = ContextBuilder()
_LANGFUSE_USAGE_SINK: LangfuseUsageSink | None = None


@dataclass
class _ConfiguredTool:
    """把已发布版本的超时固定到一次 Run，不修改共享适配器实例。"""

    wrapped: Tool
    timeout_seconds: float
    name: str = field(init=False)
    description: str = field(init=False)
    arguments_model: type[BaseModel] = field(init=False)

    def __post_init__(self) -> None:
        self.name = self.wrapped.name
        self.description = str(getattr(self.wrapped, "description", self.wrapped.name))
        self.arguments_model = self.wrapped.arguments_model

    async def execute(self, arguments: BaseModel) -> Mapping[str, object]:
        return await self.wrapped.execute(arguments)


def _builtin_tools(
    data_scope: ManufacturingDataScope | None = None,
    source_settings: ManufacturingSourceSettings | None = None,
    knowledge_store: PostgresKnowledgeStore | None = None,
    tenant_id: str | None = None,
    user_id: str | None = None,
) -> dict[str, Tool]:
    """制造服务由 Worker 装配，Harness Core 不导入业务模块。"""
    # None 只供无租户历史 Run 和直接单元测试；M5.2 后的新 Run 必须从数据库加载。
    scope = data_scope or demo_manufacturing_scope()
    production_repository: ProductionRepository
    quality_repository: QualityRepository
    equipment_repository: EquipmentRepository
    if source_settings is not None and source_settings.manufacturing_source_mode == "test_http":
        assert source_settings.manufacturing_source_base_url is not None
        assert source_settings.manufacturing_source_api_key is not None
        source_client = HttpManufacturingSourceClient(
            source_settings.manufacturing_source_base_url,
            source_settings.manufacturing_source_api_key.get_secret_value(),
            timeout_seconds=source_settings.manufacturing_source_timeout_seconds,
        )
        production_repository = HttpProductionRepository(source_client)
        quality_repository = HttpQualityRepository(source_client)
        equipment_repository = HttpEquipmentRepository(source_client)
    else:
        production_repository = InMemoryProductionRepository(demo_records(scope.tenant_id))
        quality_repository = InMemoryQualityRepository(quality_demo_records(scope.tenant_id))
        equipment_repository = InMemoryEquipmentRepository(equipment_demo_records(scope.tenant_id))
    daily_report = DailyReportService(production_repository, scope)
    quality = QualitySummaryService(quality_repository, scope)
    equipment = EquipmentSummaryService(equipment_repository, scope)
    analysis = OperationalAnalysisService(daily_report, quality, equipment)
    tools: list[Tool] = [
        EchoTool(),
        ProductionDailyKpisTool(daily_report),
        ManufacturingDailyAnalysisTool(analysis),
    ]
    if knowledge_store is not None and tenant_id is not None:
        tools.append(KnowledgeSearchTool(knowledge_store, tenant_id, user_id))
    return {tool.name: tool for tool in tools}


def _build_registry(
    tool_versions: Sequence[Mapping[str, object]] | None = None,
    data_scope: ManufacturingDataScope | None = None,
    source_settings: ManufacturingSourceSettings | None = None,
    knowledge_store: PostgresKnowledgeStore | None = None,
    tenant_id: str | None = None,
    user_id: str | None = None,
) -> Registry:
    """配置版只装载已固定的白名单版本；None 专供历史兼容。"""
    registry = Registry()
    # 保留旧测试替身的无参数函数签名；生产 Run 总是走带范围分支。
    builtin = (
        _builtin_tools()
        if data_scope is None and knowledge_store is None and tenant_id is None
        else _builtin_tools(data_scope, source_settings, knowledge_store, tenant_id, user_id)
    )
    if tool_versions is None:
        for tool in builtin.values():
            registry.register(tool)
        return registry
    for version in tool_versions:
        key = version.get("adapter_key")
        schema = version.get("arguments_schema")
        timeout = version.get("timeout_seconds")
        if not isinstance(key, str) or not isinstance(timeout, (int, float)):
            raise RuntimeError("Stored Tool version is invalid")
        adapter = get_adapter(key)
        candidate = builtin.get(key)
        if (
            adapter is None
            or candidate is None
            or schema != adapter.arguments_schema
            or candidate.arguments_model.model_json_schema() != adapter.arguments_schema
            or getattr(candidate, "description", None) != adapter.description
            or timeout < 0.1
            or timeout > adapter.max_timeout_seconds
        ):
            raise RuntimeError("Stored Tool version does not match its adapter")
        registry.register(_ConfiguredTool(candidate, float(timeout)))
    return registry


def _checkpointer_url(database_url: str) -> str:
    """SQLAlchemy 的 asyncpg URL 转为 Postgres Saver 所用的 psycopg URL。"""
    prefix = "postgresql+asyncpg://"
    if not database_url.startswith(prefix):
        raise ValueError("M3 requires a PostgreSQL asyncpg DATABASE_URL")
    return "postgresql://" + database_url[len(prefix) :]


def _needs_approval(
    observations: Sequence[ToolObservation],
    governance: Mapping[str, object] | None = None,
) -> bool:
    """Policy 合同只能保留或收紧固定审批条件，不能由 Prompt 绕过。"""
    if governance is not None:
        rules = governance.get("policy_rules")
        expected = {
            "approval_required": {
                "tool": "manufacturing_daily_analysis",
                "result_field": "found",
                "equals": True,
            },
            "decision_roles": governance.get("decision_roles"),
        }
        if rules != expected:
            raise RuntimeError("Stored Policy contract is unavailable")
    return any(
        item.name == "manufacturing_daily_analysis" and item.result.get("found") is True
        for item in observations
    )


def _build_loop(
    store: PostgresRunStore,
    model_settings: ModelSettings | None = None,
    model_binding: ModelBinding | None = None,
    system_instructions: str | None = None,
    tool_versions: Sequence[Mapping[str, object]] | None = None,
    data_scope: ManufacturingDataScope | None = None,
    source_settings: ManufacturingSourceSettings | None = None,
    knowledge_store: PostgresKnowledgeStore | None = None,
    tenant_id: str | None = None,
    usage_governor: PostgresGovernanceStore | None = None,
    user_id: str | None = None,
) -> AgentLoop:
    """按 Run 保存的身份装配模型；Worker 配置只决定可运行的外部模型。"""
    tools = _build_registry(
        tool_versions,
        data_scope,
        source_settings,
        knowledge_store,
        tenant_id,
        user_id,
    )
    binding = model_binding or ModelBinding.demo()
    settings = model_settings or ModelSettings()
    model: Model
    if binding.provider == "deepseek":
        if settings.model_provider != "deepseek" or settings.model_name != binding.name:
            raise ValueError("Worker cannot run the saved model binding")
        assert settings.deepseek_api_key is not None  # ModelSettings 已在启动时校验。
        model = DeepSeekResponsesModel(
            api_key=settings.deepseek_api_key.get_secret_value(),
            model_name=binding.name,
            tools=tools,
            timeout_seconds=settings.model_timeout_seconds,
            max_output_tokens=settings.model_max_output_tokens,
            max_input_chars=settings.model_max_input_chars,
            system_instructions=system_instructions,
            prompt_version=binding.prompt_version,
        )
    else:
        model = ManufacturingDemoModel()
    policy = (
        SequentialEvidencePolicy(ManufacturingEvidencePolicy(), KnowledgeEvidencePolicy())
        if binding.provider == "deepseek"
        else None
    )
    return AgentLoop(
        model,
        tools,
        store,
        final_answer_policy=policy,
        usage_governor=usage_governor if binding.provider == "deepseek" else None,
        model_provider=binding.provider,
        model_name=binding.name,
    )


async def _build_context(run: dict[str, object], engine: AsyncEngine) -> ConversationContext | None:
    """独立 Run 沿用单轮行为；会话 Run 只读取同会话的已完成前序轮次。"""

    session_id = run.get("session_id")
    turn_index = run.get("turn_index")
    if not isinstance(session_id, str) or not isinstance(turn_index, int):
        return None
    candidates, total = await load_completed_turns(engine, session_id, turn_index)
    return _CONTEXT_BUILDER.build(session_id, turn_index, candidates, total_completed=total)


async def _keep_lease(store: PostgresRunStore, run_id: str) -> None:
    """耗时步骤期间续租；旧 Worker 被接管后停止续租和后续写入。"""
    while True:
        await asyncio.sleep(_HEARTBEAT_SECONDS)
        if not await store.heartbeat(run_id):
            return


async def _advance_graph(
    run_id: str,
    store: PostgresRunStore,
    engine: AsyncEngine,
    workflow: ApprovalWorkflow,
    decision: ApprovalDecision | None = None,
) -> ApprovalGraphSnapshot | None:
    """同一 Run 的图调用跨 Worker 串行化，并在锁内重验当前租约。"""
    async with engine.begin() as connection:
        # Graph Saver 使用自己的数据库连接；事务级 advisory lock 串行化同一
        # thread_id 的检查点操作。异常或进程退出时 PostgreSQL 自动释放锁。
        await connection.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:run_id, 0))"),
            {"run_id": run_id},
        )
        if not await store.heartbeat(run_id):
            return None
        graph = await workflow.inspect(run_id)
        if decision is None:
            if graph.phase == "missing":
                graph = await workflow.start(run_id)
        elif graph.phase == "interrupted":
            graph = await workflow.resume(run_id, decision)
        if graph.phase == "in_progress":
            graph = await workflow.continue_run(run_id)
            if decision is not None and graph.phase == "interrupted":
                graph = await workflow.resume(run_id, decision)
        # 图执行期间可能失去租约；旧 Worker 不得提交 Run 状态。
        return graph if await store.heartbeat(run_id) else None


async def _process_claimed_run(
    run_id: str,
    run: dict[str, Any],
    store: PostgresRunStore,
    engine: AsyncEngine,
    workflow: ApprovalWorkflow,
    model_settings: ModelSettings | None = None,
    source_settings: ManufacturingSourceSettings | None = None,
) -> None:
    """在一次 Worker 尝试内推进业务状态；观测跨度不跨越人工等待。"""
    if await store.is_cancelled(run_id):
        return
    binding = ModelBinding.from_record(
        run.get("model_provider"),
        run.get("model_name"),
        run.get("prompt_version"),
        run.get("agent_version_id"),
    )
    # 发布状态仅约束新建。执行和恢复始终读取 Run 固定的不可变版本内容。
    system_instructions = await PostgresAgentConfigStore(engine).load_for_run(
        binding.agent_version_id, run.get("tenant_id"), binding
    )
    data_scope: ManufacturingDataScope | None = None
    tenant_id = run.get("tenant_id")
    created_by = run.get("created_by")
    if isinstance(tenant_id, str) and isinstance(created_by, str):
        try:
            data_scope = await PostgresManufacturingAccessStore(engine).load_scope(
                tenant_id, created_by
            )
        except (LookupError, ValueError):
            await store.finish(run_id, "failed", "Manufacturing data scope unavailable")
            return
    knowledge_store = PostgresKnowledgeStore(engine) if isinstance(tenant_id, str) else None
    try:
        # 生产 Worker 始终有 Engine；None 只保留给旧单元替身的 legacy 路径。
        governance = (
            await PostgresGovernanceConfigStore(engine).load_for_run(
                binding.agent_version_id, run.get("tenant_id")
            )
            if engine is not None
            else None
        )
        tool_versions = (
            await PostgresToolConfigStore(engine).load_for_run(
                binding.agent_version_id, run.get("tenant_id")
            )
            if binding.agent_version_id is not None
            else None
        )
        # 在已领取的 Run 上先核对适配器合同，避免配置漂移进入模型请求或无限重试。
        if tool_versions is not None:
            _build_registry(
                tool_versions,
                data_scope,
                source_settings,
                knowledge_store,
                tenant_id if isinstance(tenant_id, str) else None,
                created_by if isinstance(created_by, str) else None,
            )
    except (ValueError, RuntimeError):
        await store.finish(run_id, "failed", "Tool configuration unavailable")
        return
    external_model_name = (
        model_settings.model_name
        if model_settings is not None and model_settings.model_provider == "deepseek"
        else None
    )
    if not binding.can_run_on(external_model_name):
        raise ValueError("Worker cannot run the saved model binding")
    usage_governor = None
    if binding.provider == "deepseek":
        if model_settings is None:
            raise ValueError("External model governance is unavailable")
        usage_governor = PostgresGovernanceStore(
            engine,
            input_cost_per_million_microusd=model_settings.model_input_cost_per_million_microusd,
            output_cost_per_million_microusd=model_settings.model_output_cost_per_million_microusd,
            usage_sink=_LANGFUSE_USAGE_SINK,
        )

    def build_loop() -> AgentLoop:
        """旧无归属 Run 保持原调用签名；租户 Run 必须显式注入授权范围。"""

        if data_scope is None:
            return _build_loop(
                store,
                model_settings,
                binding,
                system_instructions,
                tool_versions,
                knowledge_store=knowledge_store,
                tenant_id=tenant_id if isinstance(tenant_id, str) else None,
                usage_governor=usage_governor,
                user_id=created_by if isinstance(created_by, str) else None,
            )
        return _build_loop(
            store,
            model_settings,
            binding,
            system_instructions,
            tool_versions,
            data_scope,
            source_settings,
            knowledge_store,
            tenant_id if isinstance(tenant_id, str) else None,
            usage_governor,
            created_by if isinstance(created_by, str) else None,
        )

    approval = run["approval"]
    if approval is not None:
        decision = approval["status"]
        if decision not in {"approved", "rejected"}:
            # waiting_approval 与 cancelled 不会被 claim；此处是防御检查。
            return
        if decision == "approved" and binding.provider == "deepseek":
            # 旧 Run 在新门槛上线前可能已进入待审批；批准时也要重放已保存 Step。
            # 此路径必须以 model Step 结尾，避免缺失答案时意外重新调用外部模型。
            steps = run["steps"]
            if (
                not isinstance(steps, list)
                or not steps
                or not isinstance(steps[-1], Mapping)
                or steps[-1].get("kind") != "model"
            ):
                await store.finish(run_id, "failed", "Stored answer is unavailable")
                return
            replayed = await build_loop().run(
                run_id,
                str(run["prompt"]),
                claimed=True,
                previous_steps=steps,
                defer_completion=lambda _: True,
                context=await _build_context(run, engine),
            )
            if replayed is None:
                return
            if replayed != run["result"]:
                await store.finish(run_id, "failed", "Approval draft does not match stored answer")
                return
        graph = await _advance_graph(run_id, store, engine, workflow, decision)
        if graph is None:
            return
        if graph.phase != "completed" or graph.decision != decision:
            # 业务决定已提交，但检查点缺失时，不能绕过图直接交付。
            await store.finish(run_id, "failed", "Approval checkpoint unavailable")
            return
        if decision == "approved":
            await store.finish(run_id, "completed", str(run["result"]))
        else:
            await store.finish_rejected(run_id)
        return

    # 从已保存 Step 还原 Agent 观察，恢复时跳过已经完成的只读 Tool。
    context = await _build_context(run, engine)
    prompt = str(run["prompt"])
    loop = build_loop()

    def defer_completion(observations: Sequence[ToolObservation]) -> bool:
        return _needs_approval(observations, governance)

    policy = loop.final_answer_policy
    manufacturing_policy = (
        next(
            (item for item in policy.policies if isinstance(item, ManufacturingEvidencePolicy)),
            None,
        )
        if isinstance(policy, SequentialEvidencePolicy)
        else policy
        if isinstance(policy, ManufacturingEvidencePolicy)
        else None
    )
    if manufacturing_policy is not None:
        if parse_manufacturing_query(prompt, context=context) is not None:

            def evidence_requires_approval(observations: Sequence[ToolObservation]) -> bool:
                return manufacturing_policy.analysis_has_data(prompt, observations, context=context)

            defer_completion = evidence_requires_approval
    answer = await loop.run(
        run_id,
        prompt,
        claimed=True,
        previous_steps=run["steps"],
        defer_completion=defer_completion,
        context=context,
    )
    if answer is None or await store.is_cancelled(run_id):
        return
    current = await store.get(run_id)
    if current is None or current["status"] != "running":
        return
    # Agent Loop 对普通请求和无数据分析已经完成。只有真正的分析草稿在此挂起。
    graph = await _advance_graph(run_id, store, engine, workflow)
    if graph is None:
        return
    if graph.phase != "interrupted":
        raise RuntimeError("Approval graph did not reach its interrupt")
    await store.request_approval(run_id, answer)


async def process_run(
    run_id: str,
    engine: AsyncEngine,
    workflow: ApprovalWorkflow,
    model_settings: ModelSettings | None = None,
    source_settings: ManufacturingSourceSettings | None = None,
) -> None:
    """每次成功领取建立独立根跨度，并用 Link 关联服务端创建的 Run。"""
    # 每个任务用独立实例持有租约令牌，不能复用 API 或其他任务的 store。
    store = PostgresRunStore(engine)
    external_model_name = (
        model_settings.model_name
        if model_settings is not None and model_settings.model_provider == "deepseek"
        else None
    )
    if model_settings is None:
        # 旧的内存替身没有能力过滤参数；真实 Worker 始终传入配置。
        claimed = await store.claim(run_id, stale_after_seconds=_LEASE_SECONDS)
    else:
        claimed = await store.claim(
            run_id,
            stale_after_seconds=_LEASE_SECONDS,
            external_model_name=external_model_name,
        )
    if not claimed:
        return
    heartbeat = asyncio.create_task(_keep_lease(store, run_id))
    try:
        run = await store.get(run_id)
        if run is None:
            return
        origin = run.get("origin_traceparent")
        link = link_from_traceparent(origin if isinstance(origin, str) else None)
        attributes: dict[str, str] = {"run.id": run_id}
        tenant_id = run.get("tenant_id")
        if isinstance(tenant_id, str):
            attributes["tenant.id"] = tenant_id
        attempt = (
            "approval_resume"
            if run["approval"] is not None
            else "step_replay"
            if run["steps"]
            else "initial"
        )
        attributes["attempt.kind"] = attempt
        with get_tracer(__name__).start_as_current_span(
            "forgeagent.worker.attempt",
            context=Context(),
            links=[link] if link is not None else (),
            attributes=attributes,
            record_exception=False,
            set_status_on_exception=False,
        ) as span:
            logger.info(
                "run_attempt_started",
                extra={"event_name": "run_attempt_started", "run_id": run_id, "attempt": attempt},
            )
            try:
                if model_settings is None and source_settings is None:
                    # 旧调用方和内存替身仍使用原五参数入口。
                    await _process_claimed_run(run_id, run, store, engine, workflow)
                elif source_settings is None:
                    await _process_claimed_run(run_id, run, store, engine, workflow, model_settings)
                else:
                    await _process_claimed_run(
                        run_id,
                        run,
                        store,
                        engine,
                        workflow,
                        model_settings,
                        source_settings,
                    )
            except Exception as exc:
                # 异常消息可能包含业务正文；这里只记录类型，让恢复扫描补投。
                span.set_attribute("error.type", type(exc).__name__)
                logger.error(
                    "run_attempt_failed",
                    extra={
                        "event_name": "run_attempt_failed",
                        "run_id": run_id,
                        "attempt": attempt,
                        "error_type": type(exc).__name__,
                    },
                )
                raise
            finally:
                try:
                    latest = await store.get(run_id)
                    status = str(latest["status"]) if latest is not None else "missing"
                except Exception:
                    status = "unavailable"
                span.set_attribute("run.status", status)
                logger.info(
                    "run_attempt_finished",
                    extra={
                        "event_name": "run_attempt_finished",
                        "run_id": run_id,
                        "attempt": attempt,
                        "status": status,
                    },
                )
    finally:
        heartbeat.cancel()
        await asyncio.gather(heartbeat, return_exceptions=True)


async def serve() -> None:
    """消费队列，并定期补投遗漏的消息与过期的 Worker 租约。"""
    global _LANGFUSE_USAGE_SINK
    settings = get_settings()
    # 外部模型配置和密钥只由 Worker 读取；非法配置在开始消费 Run 前失败。
    model_settings = ModelSettings()
    if model_settings.model_provider == "deepseek":
        # 缺少 Langfuse 凭据时 SDK v3 为 no-op；本地 PostgreSQL 记账不受影响。
        _LANGFUSE_USAGE_SINK = LangfuseUsageSink()
    source_settings = ManufacturingSourceSettings()
    external_model_name = (
        model_settings.model_name if model_settings.model_provider == "deepseek" else None
    )
    configure_json_logging("forgeagent-worker")
    try:
        configure_tracing(
            "forgeagent-worker",
            endpoint=settings.otel_exporter_otlp_traces_endpoint,
            sample_ratio=settings.otel_trace_sample_ratio,
        )
    except Exception as exc:
        # 观测配置不能阻断业务处理；仅记录类型，避免泄露端点和凭据。
        logger.error(
            "tracing_setup_failed",
            extra={"event_name": "tracing_setup_failed", "error_type": type(exc).__name__},
        )
    engine = create_async_engine(settings.database_url)
    redis = Redis.from_url(settings.redis_url)
    queue = RedisRunQueue(redis)
    scan_store = PostgresRunStore(engine)
    last_scan = 0.0
    try:
        async with AsyncPostgresSaver.from_conn_string(
            _checkpointer_url(settings.database_url)
        ) as checkpointer:
            await checkpointer.setup()
            workflow = ApprovalWorkflow(checkpointer)
            logger.info("worker_ready", extra={"event_name": "worker_ready"})
            while True:
                run_id: str | None = None
                try:
                    now = asyncio.get_running_loop().time()
                    if now - last_scan >= _RECOVERY_SCAN_SECONDS:
                        for missed_run_id in await scan_store.scan_recoverable(
                            _LEASE_SECONDS, external_model_name=external_model_name
                        ):
                            await queue.enqueue(missed_run_id)
                            logger.info(
                                "run_requeued_by_scan",
                                extra={
                                    "event_name": "run_requeued_by_scan",
                                    "run_id": missed_run_id,
                                },
                            )
                        last_scan = now
                    run_id = await queue.next_run()
                    if run_id is None:
                        continue
                    await process_run(run_id, engine, workflow, model_settings, source_settings)
                except Exception as exc:
                    # 依赖暂时断开时继续运行主循环；已取走的 Run 由扫描补投。
                    logger.error(
                        "worker_loop_failed",
                        extra={
                            "event_name": "worker_loop_failed",
                            "run_id": run_id,
                            "error_type": type(exc).__name__,
                        },
                    )
                    await asyncio.sleep(2)
    finally:
        await redis.aclose()
        await engine.dispose()
        if _LANGFUSE_USAGE_SINK is not None:
            _LANGFUSE_USAGE_SINK.shutdown()
            _LANGFUSE_USAGE_SINK = None
        shutdown_tracing()


def main() -> None:
    try:
        asyncio.run(serve())
    except KeyboardInterrupt:
        logger.info("worker_stopped", extra={"event_name": "worker_stopped"})


if __name__ == "__main__":
    main()
