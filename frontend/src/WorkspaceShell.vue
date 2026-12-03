<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import type { AuthPrincipal } from "./api/auth";
import { downloadRunReport, RunApiError, type RunAuditEvent, type RunModelBinding } from "./api/runs";
import type { SessionRunSummary } from "./api/sessions";
import { useRunAudit } from "./composables/useRunAudit";
import { useSessionWorkspace } from "./composables/useSessionWorkspace";
import OperationsView from "./views/OperationsView.vue";
import AdminConfigurationView from "./views/AdminConfigurationView.vue";
import KnowledgeView from "./views/KnowledgeView.vue";
import IdentityAdminView from "./views/IdentityAdminView.vue";
import GovernanceView from "./views/GovernanceView.vue";

const props = defineProps<{ principal: AuthPrincipal; signingOut: boolean; authError: string }>();
const emit = defineEmits<{ logout: [] }>();
const canOperate = computed(() => props.principal.role === "operator" || props.principal.role === "admin");
const canApprove = computed(() => props.principal.role === "approver" || props.principal.role === "admin");
const canManageKnowledge = computed(() => props.principal.role !== "viewer");
const canAdminKnowledge = computed(() => props.principal.role === "admin");
const roleLabel = computed(() => ({
  viewer: "只读", operator: "操作员", approver: "审批人", admin: "管理员",
})[props.principal.role]);

type View = "workspace" | "approvals" | "reports" | "knowledge" | "catalog" | "identity" | "governance";
function viewFromHash(): View {
  const value = window.location.hash.replace(/^#\/?/, "");
  return value === "approvals" || value === "reports" || value === "knowledge" || value === "catalog" || value === "identity" || value === "governance" ? value : "workspace";
}
const activeView = ref<View>(viewFromHash());
function syncView(): void { activeView.value = viewFromHash(); }

// 会话、轮次、执行状态均以服务端记录为准；浏览器只保存当前选择。
const {
  runWorkspace, sessions, selectedSessionId, selectedSession, turns,
  nextSessionCursor, nextBeforeTurn, loadingSessions, loadingTurns,
  creatingSession, sessionError, activeTurn, canSend,
  initialize, loadMoreSessions, loadOlderTurns, selectSession, selectTurn,
  startSession, send, dispose,
} = useSessionWorkspace();
const {
  prompt, modelChoice, modelOptions, modelOptionsLoading, modelOptionsError, selectedModelOption,
  apiStatus, activeRunId, run, status, events, error,
  streamStatus, opening, submitting, cancelling, decidingApproval,
  canCancel, canDecideApproval, reportUrl, reportHasNoData,
  cancel, decideApproval, refreshRun, loadModelOptions,
} = runWorkspace;
const {
  items: auditItems, nextBeforeId: nextAuditBeforeId,
  loading: loadingAudit, loadingMore: loadingMoreAudit, error: auditError,
  selectRun: selectAuditRun, refresh: refreshAudit, loadMore: loadMoreAudit, clear: clearAudit,
} = useRunAudit();

const downloadingReport = ref(false);
const downloadError = ref("");
watch(activeRunId, (runId) => {
  downloadError.value = "";
  void selectAuditRun(runId);
}, { immediate: true });

async function downloadReport(): Promise<void> {
  const runId = activeRunId.value;
  if (!runId || !reportUrl.value || downloadingReport.value) return;
  downloadingReport.value = true;
  downloadError.value = "";
  try {
    await downloadRunReport(runId);
    if (activeRunId.value === runId) await refreshAudit();
  } catch (cause) {
    if (activeRunId.value === runId && !(cause instanceof RunApiError && cause.status === 401)) {
      downloadError.value = cause instanceof RunApiError
        ? `报告下载失败（HTTP ${cause.status}），请刷新本轮后重试。`
        : "报告下载失败，请检查连接后重试。";
    }
  } finally {
    downloadingReport.value = false;
  }
}

const promptLength = computed(() => Array.from(prompt.value.trim()).length);
const statusLabels: Record<string, string> = {
  queued: "等待执行", running: "正在执行", completed: "已完成",
  waiting_approval: "等待审批", rejected: "审批已拒绝",
  failed: "执行失败", cancelled: "已取消",
};
const eventLabels: Record<string, string> = {
  run_queued: "任务已进入队列", run_started: "Agent 开始执行",
  tool_started: "正在调用工具", step_recorded: "执行步骤已记录",
  approval_requested: "分析已提交审批", approval_decided: "审批决定已记录",
  run_completed: "回答已生成", run_failed: "执行已失败",
  run_rejected: "审批已拒绝", run_cancelled: "任务已取消",
};
const draftAnswer = computed(() => {
  const step = run.value?.steps.find((item) => item.kind === "model" && item.status === "completed");
  return typeof step?.payload.answer === "string" ? step.payload.answer : null;
});
const selectedBoundModel = computed<RunModelBinding | null>(() =>
  (run.value?.id === activeRunId.value ? run.value : null) ??
  turns.value.find((item) => item.id === activeRunId.value) ?? null,
);

function modelLabel(binding: RunModelBinding): string {
  if (binding.model_provider === "deepseek") return binding.model_name ?? "DeepSeek";
  if (binding.model_provider === "demo") return "规则演示";
  if (binding.model_provider === null || binding.model_provider === undefined) return "规则演示 · 旧记录";
  return binding.model_name ?? binding.model_provider;
}

function displayStatus(turn: SessionRunSummary): string {
  return turn.id === activeRunId.value ? status.value ?? turn.status : turn.status;
}
function displayResult(turn: SessionRunSummary): string | null {
  return turn.id === activeRunId.value ? run.value?.result ?? turn.result : turn.result;
}
function eventTime(timestamp: string): string {
  const date = new Date(timestamp);
  return Number.isNaN(date.getTime())
    ? "--:--:--"
    : date.toLocaleTimeString("zh-CN", { hour12: false });
}
function auditTime(timestamp: string): string {
  const date = new Date(timestamp);
  return Number.isNaN(date.getTime())
    ? timestamp
    : date.toLocaleString("zh-CN", { hour12: false });
}
function approvalDecision(event: RunAuditEvent): string {
  if (event.details.decision === "approved") return "批准交付";
  if (event.details.decision === "rejected") return "拒绝交付";
  return "决定已记录";
}
function reportSize(event: RunAuditEvent): string {
  const size = event.details.size_bytes;
  return typeof size === "number" && Number.isSafeInteger(size) && size > 0
    ? `${size.toLocaleString("zh-CN")} 字节`
    : "大小未记录";
}
function reportDigest(event: RunAuditEvent): string | null {
  return typeof event.details.sha256 === "string" ? event.details.sha256 : null;
}
function onComposerKeydown(event: KeyboardEvent): void {
  // 输入法选词时不提交；Shift + Enter 保留换行能力。
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    if (canSend.value) void send();
  }
}

onMounted(() => { window.addEventListener("hashchange", syncView); void initialize(); });
onUnmounted(() => { window.removeEventListener("hashchange", syncView); clearAudit(); dispose(); });
</script>

<template>
  <div class="app-shell">
    <header class="topbar">
      <div class="brand" aria-label="ForgeAgent">
        <span class="brand-mark" aria-hidden="true">F</span>
        <div class="brand-copy"><strong>ForgeAgent</strong><span>PRODUCTION INTELLIGENCE</span></div>
      </div>
      <nav class="primary-nav" aria-label="主导航">
        <a href="#/workspace" :aria-current="activeView === 'workspace' ? 'page' : undefined">工作台</a>
        <a href="#/approvals" :aria-current="activeView === 'approvals' ? 'page' : undefined">审批</a>
        <a href="#/reports" :aria-current="activeView === 'reports' ? 'page' : undefined">报告</a>
        <a href="#/knowledge" :aria-current="activeView === 'knowledge' ? 'page' : undefined">知识</a>
        <a href="#/catalog" :aria-current="activeView === 'catalog' ? 'page' : undefined">配置</a>
        <a v-if="principal.role === 'admin'" href="#/identity" :aria-current="activeView === 'identity' ? 'page' : undefined">账号</a>
        <a v-if="principal.role === 'admin'" href="#/governance" :aria-current="activeView === 'governance' ? 'page' : undefined">治理</a>
      </nav>
      <div class="topbar-right">
        <span class="phase">M6.3 / CONFIG GOVERNANCE</span>
        <div class="identity" :title="principal.email">
          <strong>{{ principal.tenant_name }}</strong><span>{{ roleLabel }} · {{ principal.email }}</span>
        </div>
        <button type="button" class="logout-action" :disabled="signingOut" @click="emit('logout')">{{ signingOut ? "退出中…" : "退出" }}</button>
        <div class="connection" aria-live="polite">
          <span class="status-light" :class="apiStatus" aria-hidden="true" />
          API {{ apiStatus === "checking" ? "检测中" : apiStatus === "online" ? "已连接" : "未连接" }}
        </div>
      </div>
    </header>

    <p v-if="authError" class="shell-auth-error" role="alert">{{ authError }}</p>

    <main v-show="activeView === 'workspace'" class="workspace">
      <aside class="sessions" aria-labelledby="sessions-title">
        <div class="sessions-heading">
          <div><span class="section-index">01 / SESSIONS</span><h2 id="sessions-title">会话</h2></div>
          <button v-if="canOperate" type="button" class="new-session" :disabled="creatingSession" @click="startSession">
            {{ creatingSession ? "创建中…" : "+ 新会话" }}
          </button>
        </div>
        <p class="sessions-intro">每轮输入、结果与执行记录都保存在服务端。</p>
        <p v-if="loadingSessions && !sessions.length" class="session-empty">正在读取会话…</p>
        <p v-else-if="!sessions.length" class="session-empty">还没有会话。创建一个会话开始演示。</p>
        <nav v-else aria-label="会话列表" class="session-list">
          <button
            v-for="item in sessions" :key="item.id" type="button" class="session-item"
            :class="{ selected: item.id === selectedSessionId }"
            :aria-current="item.id === selectedSessionId ? 'page' : undefined"
            @click="selectSession(item.id)"
          >
            <span class="session-glyph" aria-hidden="true">▰</span>
            <span class="session-text"><strong>{{ item.title }}</strong><small>{{ eventTime(item.updated_at) }} · {{ item.id.slice(0, 8) }}</small></span>
          </button>
        </nav>
        <button v-if="nextSessionCursor" type="button" class="more-button" :disabled="loadingSessions" @click="loadMoreSessions">
          {{ loadingSessions ? "读取中…" : "加载更多会话" }}
        </button>
        <p class="session-limit">当前租户：{{ principal.tenant_name }} · 历史匿名记录不可见</p>
      </aside>

      <section class="dialogue" aria-labelledby="workspace-title">
        <div class="section-topline"><span>02 / WORKSPACE</span><span class="scope-tag">会话历史 · 固定追问演示</span></div>

        <div v-if="loadingTurns && !turns.length" class="welcome loading-welcome">
          <p class="eyebrow">LOADING SESSION</p><h1 id="workspace-title">正在读取<br /><em>会话历史。</em></h1>
        </div>
        <div v-else-if="!turns.length" class="welcome">
          <div class="welcome-accent" aria-hidden="true"><span /><span /><span /></div>
          <p class="eyebrow">{{ selectedSession ? "会话已创建 · 开始第一轮" : "创建会话 · 开始可追踪的执行" }}</p>
          <h1 id="workspace-title">让 Agent 的每一步<br /><em>都看得见。</em></h1>
          <p class="welcome-description">输入“生产分析 2026-12-01 A”查看模拟生产、质量、设备与异常，也可以输入“生产日报 2026-12-01 A”查看原有产量指标。</p>
          <div class="demo-note"><span>CURRENT CAPABILITY</span>
            <p>会话历史用于展示与追踪。规则演示模型仅对精确追问“那昨天呢？”读取最近已完成的同会话固定命令；其他输入仍按本轮固定命令或 echo 执行，不具备自然语言记忆。</p>
          </div>
        </div>
        <div v-else class="conversation">
          <div class="conversation-head">
            <div><p class="eyebrow">{{ selectedSession?.title }} / {{ turns.length }} 轮已加载</p>
              <h1 id="workspace-title">每轮执行<em>可回看。</em></h1>
            </div>
            <span v-if="activeRunId && status" class="run-pill" :class="status">
              <span class="pill-dot" aria-hidden="true" />当前查看：{{ statusLabels[status] ?? status }}
            </span>
          </div>
          <button v-if="nextBeforeTurn" type="button" class="more-button older-turns" :disabled="loadingTurns" @click="loadOlderTurns">
            {{ loadingTurns ? "读取中…" : "加载更早轮次" }}
          </button>
          <div class="turns">
            <article v-for="turn in turns" :key="turn.id" class="turn-card" :class="{ selected: turn.id === activeRunId }">
              <div class="turn-head">
                <span>TURN {{ String(turn.turn_index).padStart(2, "0") }}</span>
                <button type="button" class="turn-selector" :aria-pressed="turn.id === activeRunId" @click="selectTurn(turn.id)">
                  <span class="pill-dot" aria-hidden="true" />{{ statusLabels[displayStatus(turn)] ?? displayStatus(turn) }}
                  <span aria-hidden="true">↗</span><span class="sr-only">查看第 {{ turn.turn_index }} 轮执行详情</span>
                </button>
              </div>
              <div class="message user-message">
                <div class="message-header"><span class="message-avatar user-avatar">你</span><span>你的输入</span></div>
                <p>{{ turn.prompt }}</p>
              </div>
              <div class="message agent-message" aria-live="polite">
                <div class="message-header"><span class="message-avatar agent-avatar">F</span><span>ForgeAgent</span><span class="message-meta">{{ modelLabel(turn.id === activeRunId && run?.id === turn.id ? run : turn) }}</span></div>
                <p v-if="displayStatus(turn) === 'completed' && displayResult(turn)" class="answer">{{ displayResult(turn) }}</p>
                <p v-else-if="displayStatus(turn) === 'failed'" class="answer muted">执行失败：{{ displayResult(turn) || "请查看执行记录。" }}</p>
                <p v-else-if="displayStatus(turn) === 'cancelled'" class="answer muted">本轮运行已取消。</p>
                <p v-else-if="displayStatus(turn) === 'rejected'" class="answer muted">本轮报告交付已被拒绝，审批决定保留在执行记录中。</p>
                <p v-else-if="displayStatus(turn) === 'waiting_approval'" class="answer">{{ turn.id === activeRunId ? draftAnswer || "分析已完成，等待本地演示审批。" : "分析已完成，等待本地演示审批。" }}</p>
                <div v-else class="thinking"><span class="thinking-pulse" aria-hidden="true" />{{ displayStatus(turn) === "queued" ? "任务已排队，等待 Worker 接收…" : "正在执行，结果会在这里出现…" }}</div>
              </div>

              <template v-if="turn.id === activeRunId">
                <p v-if="opening" class="detail-loading">正在读取本轮步骤和历史事件…</p>
                <section v-if="status === 'waiting_approval'" class="approval-panel" aria-labelledby="approval-title">
                  <div class="approval-indicator" aria-hidden="true">!</div>
                  <div class="approval-content"><span>APPROVAL GATE / LOCAL DEMO</span><h2 id="approval-title">报告等待审批</h2>
                    <p>请核对上方分析结果。只有当前租户的审批人或管理员可以记录决定；本地账号不等同企业签发身份。</p>
                    <div v-if="canApprove" class="approval-actions">
                      <button type="button" class="approval-accept" :disabled="!canDecideApproval" @click="decideApproval('approved')">{{ decidingApproval ? "提交中…" : "批准交付" }}</button>
                      <button type="button" class="approval-reject" :disabled="!canDecideApproval" @click="decideApproval('rejected')">拒绝交付</button>
                    </div>
                  </div>
                </section>
                <div v-if="run?.steps.length" class="step-strip" aria-label="执行步骤">
                  <span class="step-strip-title">已记录步骤 · {{ run.steps.length }}</span>
                  <div class="step-details">
                    <details v-for="step in run.steps" :key="step.sequence" class="step-detail">
                      <summary><b>{{ String(step.sequence).padStart(2, "0") }}</b><span>{{ step.kind === "tool" ? "工具调用" : step.kind === "model" ? "模型回答" : "执行步骤" }}</span><small>{{ String(step.payload.name ?? step.status) }}</small></summary>
                      <pre>{{ JSON.stringify(step.payload, null, 2) }}</pre>
                    </details>
                  </div>
                </div>
                <div v-if="reportUrl || reportHasNoData" class="report-delivery">
                  <div class="report-copy"><span>REPORT / XLSX</span><strong>生产分析 Excel 报告</strong>
                    <p v-if="reportUrl">根据本轮 Run 保存的分析结果生成 · 模拟数据 · {{ run?.approval?.status === "approved" ? "本地演示审批已通过" : "未审批" }}</p>
                    <p v-else>本轮没有匹配的生产、质量或设备记录，无法生成报告。</p>
                    <p v-if="downloadError" class="report-error" role="alert">{{ downloadError }}</p>
                  </div>
                  <button v-if="reportUrl" type="button" class="report-download" :disabled="downloadingReport" @click="downloadReport">{{ downloadingReport ? "正在下载…" : "下载 Excel 报告" }} <span aria-hidden="true">↗</span></button>
                </div>
              </template>
            </article>
          </div>
        </div>

        <div v-if="sessionError || error" class="error-notice" role="alert"><span class="error-mark" aria-hidden="true">!</span><p>{{ sessionError || error }}</p><button v-if="activeRunId" type="button" class="text-action" @click="selectTurn(activeRunId)">重新加载本轮</button></div>
        <form class="composer" @submit.prevent="send">
          <div class="composer-topline"><label for="prompt-input">输入下一轮指令</label><span :class="{ 'over-limit': promptLength > 500 }">{{ promptLength }} / 500</span></div>
          <textarea id="prompt-input" v-model="prompt" rows="3" placeholder="例如：生产分析 2026-12-01 A" :aria-invalid="promptLength > 500" :disabled="!canOperate || submitting || !selectedSessionId" @keydown="onComposerKeydown" />
          <div class="composer-model">
            <label for="run-model">本轮执行模型</label>
            <select id="run-model" v-model="modelChoice" :disabled="!canOperate || submitting || !selectedSessionId || modelOptionsLoading">
              <option v-for="option in modelOptions" :key="option.id" :value="option.id">{{ option.label }}</option>
            </select>
            <button type="button" class="model-refresh" :disabled="modelOptionsLoading || submitting" @click="loadModelOptions">{{ modelOptionsLoading ? "读取中…" : "刷新模型选项" }}</button>
          </div>
          <p v-if="modelOptionsError" class="model-options-error" role="status">{{ modelOptionsError }}</p>
          <p class="model-disclosure" :class="{ external: selectedModelOption.external }">
            {{ selectedModelOption.external ? "选择 DeepSeek 后，本轮输入、所选会话历史和工具结果会发送给 DeepSeek。" : selectedModelOption.disclosure ?? "在本地运行规则演示模型。" }}
            <small v-if="selectedModelOption.external">{{ selectedModelOption.disclosure }}</small>
          </p>
          <div class="composer-bottom"><span class="composer-hint">{{ !canOperate ? "当前角色为只读或审批人" : !selectedSessionId ? "请先创建会话" : activeTurn ? "当前会话有任务运行或等待审批" : "Enter 发送 · Shift + Enter 换行" }}</span>
            <div class="composer-actions">
              <button v-if="canOperate && (status === 'queued' || status === 'running' || status === 'waiting_approval')" type="button" class="cancel-button" :disabled="cancelling || !canCancel" @click="cancel">{{ cancelling ? "取消中…" : "取消运行" }}</button>
              <button v-if="canOperate" type="submit" class="send-button" :disabled="!canSend">{{ submitting ? "提交中…" : "发送指令" }}<svg viewBox="0 0 18 18" aria-hidden="true"><path d="M3 9h11m-4-4 4 4-4 4" /></svg></button>
            </div>
          </div>
        </form>
      </section>

      <aside class="trace" aria-labelledby="trace-title">
        <div class="trace-heading"><div><span class="section-index">03 / EXECUTION TRACE</span><h2 id="trace-title">执行记录</h2></div><span class="trace-count">{{ String(events.length).padStart(2, "0") }} EVENTS</span></div>
        <div v-if="activeRunId" class="trace-body">
          <div class="run-meta"><span>SELECTED RUN ID</span><code>{{ activeRunId }}</code></div>
          <div v-if="selectedBoundModel" class="run-model-meta">
            <span>本轮保存的模型绑定</span>
            <strong>{{ modelLabel(selectedBoundModel) }}</strong>
            <small>{{ selectedBoundModel.model_provider ?? "demo" }} · {{ selectedBoundModel.model_name ?? "manufacturing-demo" }} · Prompt {{ selectedBoundModel.prompt_version ?? "未记录（旧记录）" }}</small>
          </div>
          <div class="stream-state" aria-live="polite"><span class="stream-light" :class="streamStatus" aria-hidden="true" />{{ streamStatus === "connecting" ? "正在连接事件流" : streamStatus === "connected" ? "事件流已连接" : streamStatus === "reconnecting" ? "连接中断，正在重连" : "历史事件已载入" }}<button v-if="streamStatus === 'reconnecting'" type="button" class="text-action" @click="refreshRun">检查状态</button></div>
          <ol class="timeline" role="log" aria-live="polite" aria-label="执行事件">
            <li v-for="(item, index) in events" :key="item.id" class="timeline-item"><span class="timeline-index">{{ String(index + 1).padStart(2, "0") }}</span><div class="timeline-content"><strong>{{ eventLabels[item.kind] ?? item.kind }}</strong><span>{{ eventTime(item.created_at) }} · {{ item.kind }}</span></div></li>
          </ol>
          <p v-if="!events.length" class="trace-waiting">{{ opening ? "正在读取历史事件…" : "等待第一条执行事件…" }}</p>
          <button v-if="status === 'completed' || status === 'rejected' || status === 'failed' || status === 'cancelled'" type="button" class="refresh-button" @click="refreshRun">刷新最终状态 <span aria-hidden="true">↗</span></button>
          <section class="audit-panel" aria-labelledby="audit-title">
            <div class="audit-heading">
              <div><span>AUDIT / RUN RECORD</span><h3 id="audit-title">审计记录</h3></div>
              <button type="button" :disabled="loadingAudit || loadingMoreAudit" @click="refreshAudit">刷新</button>
            </div>
            <p class="audit-note">记录服务端审批与报告生成。下载后可刷新核对；生成记录不证明浏览器已收到文件。</p>
            <p v-if="loadingAudit && !auditItems.length" class="audit-state" role="status">正在读取审计记录…</p>
            <p v-if="auditError" class="audit-state audit-error" role="alert">{{ auditError }} <button type="button" @click="refreshAudit">重试</button></p>
            <p v-else-if="!loadingAudit && !auditItems.length" class="audit-state">这次 Run 暂无审计记录。</p>
            <ol v-if="auditItems.length" class="audit-list">
              <li v-for="item in auditItems" :key="item.id" class="audit-item">
                <div class="audit-item-head"><strong>{{ item.action === "approval_decided" ? "审批决定" : item.action === "report_generated" ? "报告已生成" : item.action }}</strong><span>#{{ item.id }}</span></div>
                <time :datetime="item.created_at">{{ auditTime(item.created_at) }}</time>
                <p v-if="item.action === 'approval_decided'">{{ approvalDecision(item) }}<span v-if="item.actor"> · 操作人 {{ item.actor }}</span></p>
                <template v-else-if="item.action === 'report_generated'">
                  <p>生成 {{ reportSize(item) }}</p>
                  <code v-if="reportDigest(item)" class="audit-hash">SHA-256 {{ reportDigest(item) }}</code>
                </template>
              </li>
            </ol>
            <button v-if="nextAuditBeforeId !== null" type="button" class="audit-more" :disabled="loadingAudit || loadingMoreAudit" @click="loadMoreAudit">{{ loadingMoreAudit ? "读取中…" : "加载更早记录" }}</button>
          </section>
        </div>
        <div v-else class="trace-empty"><div class="trace-schematic" aria-hidden="true"><span class="schematic-line" /><i /><i /><i /></div><p>选择一轮查看执行过程</p><span>持久事件、工具步骤和报告状态会显示在这里。</span><div class="trace-legend"><span>REQUEST</span><span>TOOL</span><span>RESPONSE</span></div></div>
      </aside>
    </main>

    <KnowledgeView
      v-if="activeView === 'knowledge'"
      :can-manage="canManageKnowledge"
      :can-admin="canAdminKnowledge"
    />
    <IdentityAdminView v-else-if="activeView === 'identity' && principal.role === 'admin'" />
    <GovernanceView v-else-if="activeView === 'governance' && principal.role === 'admin'" />
    <AdminConfigurationView v-else-if="activeView === 'catalog' && principal.role === 'admin'" />
    <OperationsView
      v-else-if="activeView === 'approvals' || activeView === 'reports' || activeView === 'catalog'"
      :key="activeView"
      :view="activeView"
      :can-approve="canApprove"
    />

    <footer class="footer">
      <span>ForgeAgent / {{ principal.auth_method === "oidc" ? "ENTERPRISE WORKSPACE" : "LOCAL WORKSPACE" }}</span>
      <span>{{ principal.auth_method === "oidc" ? "企业身份已验证 · 权限由 ForgeAgent 服务端执行" : "本地账号与租户隔离演示" }}</span>
    </footer>
  </div>
</template>

<style>
@import url("https://fonts.googleapis.com/css2?family=Barlow+Condensed:wght@500;600;700&family=IBM+Plex+Mono:wght@400;500;600&display=swap");
:root { font-family: "IBM Plex Mono", "PingFang SC", "Microsoft YaHei", monospace; color: #e8efeb; background: #0b1416; font-synthesis: none; }
* { box-sizing: border-box; }
body { margin: 0; min-width: 320px; }
button, textarea, select { font: inherit; }
button { cursor: pointer; }
button:disabled { cursor: not-allowed; }
button:focus-visible, textarea:focus-visible, select:focus-visible { outline: 2px solid #b9e8d1; outline-offset: 3px; }
.app-shell { --line: rgba(190,225,211,.14); --line-strong: rgba(190,225,211,.28); --mint: #b5e2cb; --muted: #92aaa5; min-height: 100vh; display: flex; flex-direction: column; background: linear-gradient(90deg,rgba(128,184,160,.035) 1px,transparent 1px) 0 0/96px 96px,radial-gradient(circle at 22% 18%,rgba(59,106,92,.22),transparent 38%),linear-gradient(142deg,#0b1416 0%,#111e20 50%,#0d181b 100%); }
.topbar, .workspace, .footer { width: min(100% - 72px, 1400px); margin-inline: auto; }
.topbar { height: 86px; flex: none; display: flex; align-items: center; justify-content: space-between; border-bottom: 1px solid var(--line); gap: 24px; }
.brand, .topbar-right, .connection { display: flex; align-items: center; }
.brand { gap: 12px; flex: none; }
.brand-mark { display: grid; place-items: center; width: 36px; height: 36px; background: #bce4d0; color: #10221d; font: 700 1.55rem/1 "Barlow Condensed",sans-serif; clip-path: polygon(0 0,100% 0,100% 78%,78% 100%,0 100%); }
.brand-copy { display: flex; flex-direction: column; gap: 1px; }
.brand-copy strong { font: 700 1.55rem/1 "Barlow Condensed",sans-serif; letter-spacing: .01em; }
.brand-copy span { font-size: .53rem; letter-spacing: .15em; color: #83a79c; }
.primary-nav { display: flex; align-items: center; gap: 24px; margin-left: auto; }
.primary-nav a { position: relative; padding: 12px 1px; color: #88a99b; font-size: .72rem; text-decoration: none; white-space: nowrap; transition: color .18s ease; }
.primary-nav a:hover, .primary-nav a[aria-current="page"] { color: #e1f1e5; }
.primary-nav a[aria-current="page"]::after { content: ""; position: absolute; left: 0; right: 0; bottom: 3px; height: 1px; background: #b5e2cb; }
.primary-nav a:focus-visible { outline: 2px solid #b9e8d1; outline-offset: 3px; }
.topbar-right { gap: 32px; }
.identity { display:flex; flex-direction:column; gap:3px; min-width:0; max-width:205px; }
.identity strong { color:#d4e9d9; font-size:.68rem; font-weight:500; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.identity span { color:#88a99b; font-size:.57rem; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.logout-action { flex:none; min-height:31px; padding:0 10px; color:#b9ddc7; border:1px solid var(--line-strong); background:transparent; font-size:.65rem; }
.logout-action:hover:not(:disabled) { background:rgba(163,218,186,.1); }
.logout-action:disabled { opacity:.5; }
.shell-auth-error { width:min(100% - 72px,1400px); margin:12px auto 0; color:#e8b1a1; font-size:.72rem; }
.phase, .connection, .section-topline, .section-index, .trace-count, .eyebrow, .demo-note span, .message-header, .step-strip-title, .run-meta, .stream-state, .trace-legend, .footer { font-size: .67rem; letter-spacing: .12em; }
.phase { color: #84a79c; white-space: nowrap; }
.connection { gap: 10px; color: #c8d7d0; white-space: nowrap; }
.status-light, .stream-light, .pill-dot { width: 7px; height: 7px; border-radius: 50%; background: #d3ad72; display: inline-block; flex: none; box-shadow: 0 0 0 4px rgba(211,173,114,.08); }
.status-light.online, .stream-light.connected, .pill-dot { background: #a8dfbb; box-shadow: 0 0 0 4px rgba(168,223,187,.08),0 0 12px rgba(168,223,187,.22); }
.status-light.offline, .stream-light.reconnecting { background: #df947d; box-shadow: 0 0 0 4px rgba(223,148,125,.08); }
.workspace { flex: 1; display: grid; grid-template-columns: minmax(0,1.42fr) minmax(320px,.8fr); gap: 48px; padding-block: 48px 64px; }
.dialogue, .trace { min-width: 0; }
.dialogue { display: flex; flex-direction: column; min-height: 680px; }
.section-topline { display: flex; justify-content: space-between; align-items: center; gap: 16px; color: #8db3a4; padding-bottom: 18px; border-bottom: 1px solid var(--line); }
.scope-tag { color: #b9e3cd; border: 1px solid var(--line-strong); padding: 7px 10px; letter-spacing: .05em; }
.welcome { position: relative; flex: 1; display: flex; flex-direction: column; justify-content: center; padding: 72px 12px 48px 0; }
.welcome-accent { position: absolute; top: 64px; right: 9%; width: 98px; height: 98px; border: 1px solid rgba(173,220,196,.22); transform: rotate(-18deg); }
.welcome-accent::before, .welcome-accent::after { content: ""; position: absolute; border: 1px solid rgba(173,220,196,.13); inset: 12px; }
.welcome-accent::after { inset: 28px; border-color: rgba(173,220,196,.38); }
.welcome-accent span { position: absolute; width: 4px; height: 4px; background: #a3dabc; }
.welcome-accent span:nth-child(1) { top: -2px; left: -2px; }
.welcome-accent span:nth-child(2) { right: -2px; bottom: -2px; }
.welcome-accent span:nth-child(3) { top: 50%; left: 50%; transform: translate(-50%,-50%); }
.eyebrow { margin: 0 0 24px; color: #9fceb7; }
h1, h2 { font-family: "Barlow Condensed","PingFang SC",sans-serif; }
h1 { margin: 0; font-size: clamp(3.5rem,5.7vw,6rem); font-weight: 600; line-height: 1.08; letter-spacing: -.028em; }
h1 em { color: var(--mint); font-style: normal; }
.welcome-description { margin: 32px 0 0; color: #a6bab3; max-width: 510px; font-size: .85rem; line-height: 1.9; }
.demo-note { margin-top: 56px; padding: 16px 0 0 18px; border-left: 1px solid #9dceb3; max-width: 500px; }
.demo-note span { color: #9fceb7; }
.demo-note p { margin: 8px 0 0; color: #8fa7a0; font-size: .73rem; line-height: 1.75; }
.conversation { flex: 1; padding: 44px 0 48px; }
.conversation-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 20px; margin-bottom: 50px; }
.conversation h1 { font-size: clamp(2.7rem,4vw,4.2rem); }
.run-pill { display: inline-flex; align-items: center; gap: 9px; flex: none; padding: 10px 12px; font-size: .7rem; color: #c5e6d3; border: 1px solid rgba(163,218,186,.3); background: rgba(163,218,186,.06); }
.run-pill.failed, .run-pill.cancelled { color: #ebad9b; border-color: rgba(235,173,155,.27); background: rgba(235,173,155,.05); }
.run-pill.rejected { color: #ebad9b; border-color: rgba(235,173,155,.27); background: rgba(235,173,155,.05); }
.run-pill.failed .pill-dot, .run-pill.cancelled .pill-dot, .run-pill.rejected .pill-dot { background: #df947d; }
.run-pill.queued .pill-dot, .run-pill.waiting_approval .pill-dot { background: #d3ad72; }
.message { padding: 0 0 32px; margin-bottom: 30px; border-bottom: 1px solid var(--line); }
.message-header { display: flex; align-items: center; gap: 10px; color: #a5b8b0; }
.message-avatar { display: grid; place-items: center; width: 27px; height: 27px; font-size: .75rem; letter-spacing: 0; }
.user-avatar { border: 1px solid var(--line-strong); color: #b8d6c9; }
.agent-avatar { background: #b5e2cb; color: #142722; font: 700 1rem/1 "Barlow Condensed",sans-serif; }
.message-meta { margin-left: auto; color: #6c9285; font-size: .57rem; }
.message p { white-space: pre-wrap; overflow-wrap: anywhere; margin: 20px 0 0 37px; max-width: 620px; font-size: .9rem; line-height: 1.85; }
.agent-message { border-bottom: none; }
.agent-message .answer { color: #e8f1e9; font-size: 1rem; }
.agent-message .answer.muted { color: #bdc5bd; }
.thinking { margin: 22px 0 0 37px; display: flex; align-items: center; gap: 12px; color: #95afa4; font-size: .8rem; }
.thinking-pulse { width: 9px; height: 9px; border-radius: 50%; background: #a9dcc0; animation: pulse 1.8s ease-in-out infinite; }
.approval-panel { display: flex; gap: 18px; margin: 4px 0 34px 37px; padding: 21px 23px; border: 1px solid rgba(217,181,122,.43); background: linear-gradient(118deg,rgba(105,80,43,.16),rgba(35,49,44,.3)); }
.approval-indicator { display: grid; place-items: center; flex: none; width: 26px; height: 26px; border: 1px solid rgba(230,194,135,.62); color: #e5c892; font-size: .79rem; }
.approval-content { min-width: 0; }
.approval-content > span { color: #d5b681; font-size: .59rem; letter-spacing: .12em; }
.approval-content h2 { margin: 8px 0 7px; color: #f1e4c6; font-size: 1.7rem; line-height: 1.15; }
.approval-content p { margin: 0; color: #b6b9a7; font-size: .72rem; line-height: 1.8; }
.approval-actions { display: flex; flex-wrap: wrap; gap: 10px; margin-top: 19px; }
.approval-actions button { min-height: 39px; padding: 0 15px; font-size: .7rem; border: 1px solid transparent; }
.approval-actions button:disabled { opacity: .45; }
.approval-accept { color: #172921; background: #b8e3ca; }
.approval-accept:hover:not(:disabled) { background: #d3f4df; }
.approval-reject { color: #e5b5a4; border-color: rgba(229,181,164,.4) !important; background: transparent; }
.approval-reject:hover:not(:disabled) { background: rgba(229,181,164,.09); }
.step-strip { margin-left: 37px; padding-top: 12px; }
.step-strip-title { color: #789b8b; }
.step-list { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 12px; }
.step-chip { display: inline-flex; gap: 9px; align-items: center; padding: 9px 11px; color: #b2c5ba; border: 1px solid var(--line); font-size: .68rem; }
.step-chip b { color: #a2d7b9; font-weight: 600; }
.report-delivery { display: flex; align-items: center; justify-content: space-between; gap: 24px; margin: 30px 0 0 37px; padding: 20px 22px; border: 1px solid rgba(175,224,200,.24); background: rgba(30,56,49,.32); }
.report-copy { min-width: 0; display: flex; flex-direction: column; gap: 8px; }
.report-copy span { color: #8db3a4; font-size: .59rem; letter-spacing: .12em; }
.report-copy strong { color: #e1eee5; font-size: .82rem; font-weight: 500; }
.report-copy p { margin: 0; color: #92aaa0; font-size: .67rem; line-height: 1.6; }
.report-copy .report-error { color: #f0b9a8; }
.report-download { flex: none; display: inline-flex; align-items: center; gap: 16px; padding: 10px 13px; color: #14241e; border: 0; background: #b8e3ca; font-size: .7rem; font-weight: 600; cursor: pointer; }
.report-download:hover { background: #d3f4df; }
.report-download:disabled { opacity: .65; cursor: wait; }
.report-download:focus-visible { outline: 2px solid #d3f4df; outline-offset: 3px; }
.error-notice { display: flex; align-items: center; gap: 12px; margin-bottom: 16px; padding: 14px 16px; color: #f0b9a8; border: 1px solid rgba(230,145,123,.3); background: rgba(146,65,49,.14); font-size: .76rem; line-height: 1.6; }
.error-notice p { margin: 0; flex: 1; }
.error-mark { display: grid; place-items: center; width: 20px; height: 20px; border: 1px solid currentColor; flex: none; font-size: .75rem; }
.text-action { border: none; background: none; color: #d9e8dc; padding: 3px 0; font-size: .69rem; text-decoration: underline; text-underline-offset: 3px; white-space: nowrap; }
.text-action:hover { color: #fff; }
.composer { flex: none; background: rgba(24,42,42,.84); border: 1px solid rgba(175,224,200,.31); padding: 20px 22px 18px; box-shadow: 0 18px 60px rgba(0,0,0,.16); }
.composer:focus-within { border-color: rgba(185,232,209,.65); }
.composer-topline, .composer-bottom { display: flex; justify-content: space-between; align-items: center; gap: 12px; }
.composer-topline { color: #bad9ca; font-size: .7rem; letter-spacing: .07em; }
.composer-topline span { color: #779a8c; font-size: .64rem; }
.composer-topline span.over-limit { color: #e9a28d; }
.composer textarea { display: block; width: 100%; min-height: 90px; resize: vertical; border: 0; outline: none; padding: 20px 0; color: #e5f0e8; background: transparent; font-size: .87rem; line-height: 1.7; }
.composer textarea:focus-visible { outline: 2px solid #b9e8d1; outline-offset: 4px; }
.composer textarea::placeholder { color: #6f8e84; }
.composer textarea:disabled { opacity: .55; }
.composer-model { display: flex; align-items: center; gap: 12px; padding: 0 0 15px; }
.composer-model label { flex: none; color: #bad9ca; font-size: .67rem; }
.composer-model select { min-width: 0; max-width: 240px; flex: 1; padding: 8px 26px 8px 10px; border: 1px solid var(--line-strong); border-radius: 0; background: #152a28; color: #e4efe7; font-size: .7rem; }
.composer-model select:disabled { opacity: .55; }
.model-refresh { margin-left: auto; padding: 6px 0; color: #c4dfcb; background: none; border: 0; text-decoration: underline; text-underline-offset: 3px; font-size: .63rem; }
.model-options-error { margin: 0 0 12px; color: #ddb394; font-size: .65rem; line-height: 1.6; }
.model-disclosure { margin: 0 0 15px; color: #8eaa9d; font-size: .64rem; line-height: 1.65; }
.model-disclosure.external { color: #e2c18b; }
.model-disclosure small { display: block; color: #abaaa0; font-size: .61rem; }
.composer-bottom { padding-top: 16px; border-top: 1px solid var(--line); }
.composer-hint { color: #738f86; font-size: .63rem; }
.composer-actions { display: flex; align-items: center; gap: 10px; }
.send-button, .cancel-button { min-height: 39px; display: inline-flex; align-items: center; justify-content: center; gap: 18px; padding: 0 14px; font-size: .73rem; white-space: nowrap; border: 1px solid transparent; }
.send-button { background: #b8e3ca; color: #14241e; font-weight: 600; }
.send-button:hover:not(:disabled) { background: #d3f4df; }
.send-button:disabled { opacity: .44; }
.send-button svg { width: 16px; height: 16px; fill: none; stroke: currentColor; stroke-width: 1.6; stroke-linecap: round; stroke-linejoin: round; }
.cancel-button { background: transparent; color: #e4ad9d; border-color: rgba(228,173,157,.38); }
.cancel-button:hover:not(:disabled) { background: rgba(228,173,157,.09); }
.cancel-button:disabled { opacity: .5; }
.trace { min-height: 680px; border-left: 1px solid var(--line); padding-left: 48px; display: flex; flex-direction: column; }
.trace-heading { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; padding: 1px 0 25px; border-bottom: 1px solid var(--line); }
.section-index, .trace-count { color: #7fa092; }
.trace-heading h2 { font-size: 2rem; font-weight: 600; margin: 8px 0 0; line-height: 1; }
.trace-count { padding-top: 3px; white-space: nowrap; }
.trace-body { padding-top: 26px; }
.run-meta { display: flex; flex-direction: column; gap: 7px; color: #739889; }
.run-meta code { max-width: 100%; overflow-wrap: anywhere; color: #b3d3bd; font-size: .66rem; letter-spacing: .04em; }
.run-model-meta { display: flex; flex-direction: column; gap: 7px; margin-top: 21px; padding: 15px 17px; border: 1px solid var(--line-strong); background: rgba(163,218,186,.045); }
.run-model-meta span { color: #84ad96; font-size: .6rem; letter-spacing: .09em; }
.run-model-meta strong { color: #d6e9da; font-size: .78rem; font-weight: 500; overflow-wrap: anywhere; }
.run-model-meta small { color: #8aab98; font-size: .59rem; line-height: 1.6; overflow-wrap: anywhere; }
.stream-state { display: flex; align-items: center; gap: 10px; padding: 22px 0; margin-top: 20px; border-top: 1px solid var(--line); border-bottom: 1px solid var(--line); color: #9ab6a7; letter-spacing: .04em; }
.stream-state .text-action { margin-left: auto; }
.stream-light.idle { background: #748e84; box-shadow: none; }
.timeline { position: relative; list-style: none; margin: 28px 0 0; padding: 0; }
.timeline::before { content: ""; position: absolute; top: 12px; bottom: 15px; left: 12px; width: 1px; background: rgba(159,207,177,.23); }
.timeline-item { position: relative; display: flex; gap: 21px; min-height: 76px; }
.timeline-index { position: relative; z-index: 1; flex: none; width: 25px; height: 25px; display: grid; place-items: center; border: 1px solid rgba(170,219,191,.4); background: #142522; color: #b5dcc0; font-size: .6rem; letter-spacing: .02em; }
.timeline-content { min-width: 0; padding: 2px 0 21px; display: flex; flex-direction: column; gap: 7px; }
.timeline-content strong { color: #dcebe0; font-size: .76rem; font-weight: 500; }
.timeline-content span { color: #6f9284; font-size: .6rem; letter-spacing: .04em; overflow-wrap: anywhere; }
.trace-waiting { color: #83a393; font-size: .76rem; line-height: 1.7; margin: 25px 0; }
.refresh-button { width: 100%; display: flex; align-items: center; justify-content: space-between; padding: 13px 0; border: 0; border-top: 1px solid var(--line); background: none; color: #add5b9; font-size: .72rem; text-align: left; }
.refresh-button:hover { color: #e5f5e9; }
.audit-panel { margin-top: 34px; padding-top: 25px; border-top: 1px solid var(--line); }
.audit-heading { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; }
.audit-heading span { color: #739889; font-size: .58rem; letter-spacing: .13em; }
.audit-heading h3 { margin: 8px 0 0; color: #dcebe0; font: 600 1.6rem/1 "Barlow Condensed","PingFang SC",sans-serif; }
.audit-heading button { border: 1px solid var(--line-strong); background: transparent; color: #b8dcc5; padding: 7px 11px; font-size: .67rem; }
.audit-heading button:hover:not(:disabled), .audit-more:hover:not(:disabled) { background: rgba(163,218,186,.09); }
.audit-heading button:disabled, .audit-more:disabled { opacity: .5; }
.audit-note, .audit-state { margin: 16px 0 0; color: #8ca89b; font-size: .68rem; line-height: 1.75; }
.audit-error { color: #e7ad9e; }
.audit-error button { margin-left: 6px; border: 0; background: none; color: #f0c6b9; text-decoration: underline; cursor: pointer; }
.audit-list { list-style: none; margin: 22px 0 0; padding: 0; border-top: 1px solid var(--line); }
.audit-item { padding: 15px 0 17px; border-bottom: 1px solid var(--line); min-width: 0; }
.audit-item-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.audit-item-head strong { color: #d8e8dc; font-size: .73rem; font-weight: 500; }
.audit-item-head span, .audit-item time { color: #719484; font-size: .6rem; letter-spacing: .05em; }
.audit-item time { display: block; margin-top: 7px; }
.audit-item p { margin: 11px 0 0; color: #b1cabb; font-size: .69rem; line-height: 1.6; overflow-wrap: anywhere; }
.audit-hash { display: block; margin-top: 9px; color: #83bda0; font-size: .57rem; line-height: 1.65; overflow-wrap: anywhere; }
.audit-more { width: 100%; margin-top: 15px; padding: 10px; border: 1px solid var(--line-strong); color: #b8dcc5; background: transparent; font-size: .67rem; }
.trace-empty { flex: 1; display: flex; flex-direction: column; justify-content: center; min-height: 400px; }
.trace-schematic { position: relative; display: flex; align-items: center; justify-content: space-between; width: 100%; max-width: 310px; height: 50px; }
.schematic-line { position: absolute; left: 0; right: 0; top: 50%; height: 1px; background: linear-gradient(90deg,rgba(155,213,177,.5),rgba(155,213,177,.08)); }
.trace-schematic i { position: relative; display: block; width: 15px; height: 15px; border: 1px solid #8abf9f; background: #12221e; transform: rotate(45deg); }
.trace-schematic i:nth-child(3) { border-color: rgba(138,191,159,.5); }
.trace-schematic i:nth-child(4) { border-color: rgba(138,191,159,.25); }
.trace-empty p { margin: 27px 0 10px; color: #d3e3d8; font-size: .93rem; }
.trace-empty > span { display: block; max-width: 300px; color: #7e9c8e; font-size: .72rem; line-height: 1.9; }
.trace-legend { display: flex; justify-content: space-between; max-width: 310px; margin-top: 36px; color: #608678; font-size: .59rem; }
.footer { display: flex; justify-content: space-between; gap: 16px; border-top: 1px solid var(--line); padding: 22px 0 26px; color: #6b8f80; }
@keyframes pulse { 50% { opacity: .32; transform: scale(.75); } }
@media (max-width: 1100px) { .workspace { gap: 32px; grid-template-columns: minmax(0,1.2fr) minmax(280px,.8fr); } .trace { padding-left: 32px; } .topbar, .workspace, .footer { width: min(100% - 48px,1400px); } }
@media (max-width: 1050px) { .topbar { height:auto; min-height:86px; flex-wrap:wrap; padding-block:16px; row-gap:6px; }.primary-nav { order:3; width:100%; margin:0; justify-content:space-between; }.topbar-right { margin-left:auto; gap:15px; }.shell-auth-error { width:min(100% - 48px,1400px); } }
@media (max-width: 800px) { .workspace { display: flex; flex-direction: column; gap: 48px; padding-block: 36px 56px; } .dialogue, .trace { min-height: 0; } .welcome { min-height: 380px; padding-block: 58px 40px; } .trace { padding-left: 0; border-left: 0; border-top: 1px solid var(--line); padding-top: 35px; } .trace-empty { min-height: 190px; padding-top: 34px; } }
@media (max-width: 600px) { .topbar, .workspace, .footer { width: min(100% - 32px,1400px); } .topbar { height: 70px; } .brand-mark { width: 31px; height: 31px; } .brand-copy strong { font-size: 1.35rem; } .brand-copy span { font-size: .46rem; } .phase { display: none; } .connection { font-size: .61rem; } .section-topline { font-size: .58rem; } .scope-tag { padding: 6px 8px; } .welcome { min-height: 350px; padding: 48px 0 35px; } .welcome-accent { width: 68px; height: 68px; top: 40px; right: 4px; opacity: .7; } .welcome-accent::after { inset: 22px; } .eyebrow { font-size: .6rem; margin-bottom: 18px; } h1 { font-size: clamp(2.6rem,11vw,4rem); } .welcome-description { margin-top: 24px; font-size: .78rem; } .demo-note { margin-top: 34px; } .conversation { padding: 35px 0 28px; } .conversation-head { flex-direction: column; margin-bottom: 35px; } .conversation h1 { font-size: 2.65rem; } .message p, .thinking, .step-strip, .report-delivery, .approval-panel { margin-left: 0; } .message p { font-size: .84rem; } .approval-panel { padding: 17px; gap: 12px; } .approval-content h2 { font-size: 1.5rem; } .report-delivery { flex-direction: column; align-items: flex-start; gap: 16px; } .composer { padding: 16px; } .composer-bottom { flex-direction: column; align-items: stretch; } .composer-hint { order: 2; } .composer-actions { justify-content: flex-end; } .send-button, .cancel-button { min-height: 42px; } .error-notice { flex-wrap: wrap; } .trace-heading h2 { font-size: 1.85rem; } .footer { font-size: .56rem; line-height: 1.6; } .footer span:last-child { text-align: right; } }
@media (max-width: 600px) { .topbar { height:auto; min-height:70px; }.topbar-right { gap:8px; }.connection { display:none; }.identity { max-width:110px; }.primary-nav { gap:12px; }.shell-auth-error { width:min(100% - 32px,1400px); } }
@media (prefers-reduced-motion: reduce) { .thinking-pulse { animation: none; } }
.workspace { grid-template-columns: 220px minmax(0,1.35fr) minmax(280px,.8fr); gap: 30px; }
.sessions { min-width: 0; border-right: 1px solid var(--line); padding-right: 22px; display: flex; flex-direction: column; }
.sessions-heading { display: flex; justify-content: space-between; align-items: flex-end; gap: 10px; padding-bottom: 21px; border-bottom: 1px solid var(--line); }
.sessions-heading h2 { font-size: 2rem; font-weight: 600; margin: 8px 0 0; line-height: 1; }
.new-session { flex: none; min-height: 34px; padding: 0 9px; color: #13241f; background: #b8e3ca; border: 1px solid transparent; font-size: .67rem; }
.new-session:hover:not(:disabled) { background: #d3f4df; }
.new-session:disabled, .more-button:disabled { opacity: .5; }
.sessions-intro, .session-limit, .session-empty { color: #8fa99d; font-size: .69rem; line-height: 1.8; }
.sessions-intro { margin: 20px 0; }
.session-empty { margin: 14px 0 24px; }
.session-list { display: flex; flex-direction: column; gap: 7px; max-height: min(65vh,640px); overflow: auto; padding-right: 5px; }
.session-item { width: 100%; min-width: 0; display: flex; align-items: flex-start; gap: 10px; padding: 13px 11px; text-align: left; color: #a3b9ac; background: transparent; border: 1px solid transparent; }
.session-item:hover { background: rgba(170,217,187,.07); }
.session-item.selected { color: #d8ebdf; border-color: rgba(174,223,193,.29); background: rgba(170,217,187,.09); }
.session-glyph { color: #82b99a; font-size: .82rem; line-height: 1.2; }
.session-text { display: flex; flex-direction: column; gap: 7px; min-width: 0; }
.session-text strong { font-size: .73rem; font-weight: 500; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.session-text small { color: #78978a; font-size: .57rem; letter-spacing: .02em; white-space: nowrap; }
.more-button { width: 100%; margin-top: 18px; padding: 10px 0; border: 1px solid var(--line-strong); color: #b8dcc5; background: rgba(163,218,186,.04); font-size: .68rem; }
.more-button:hover:not(:disabled) { background: rgba(163,218,186,.1); }
.session-limit { margin: auto 0 0; padding-top: 30px; color: #728c80; font-size: .6rem; }
.loading-welcome { min-height: 420px; }
.turns { display: flex; flex-direction: column; gap: 22px; }
.turn-card { padding: 19px 19px 23px; border-left: 2px solid rgba(170,219,191,.19); background: rgba(17,34,33,.22); }
.turn-card.selected { border-left-color: #b5e2cb; background: rgba(40,70,57,.18); }
.turn-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 24px; color: #8bb39f; font-size: .62rem; letter-spacing: .11em; }
.turn-selector { display: inline-flex; align-items: center; gap: 9px; color: #b4d6bd; background: none; border: 1px solid var(--line-strong); padding: 8px 10px; font-size: .66rem; letter-spacing: .03em; }
.turn-selector:hover { background: rgba(163,218,186,.09); }
.turn-selector .pill-dot { width: 6px; height: 6px; }
.turn-card .message { margin-bottom: 20px; padding-bottom: 23px; }
.turn-card .agent-message { margin-bottom: 0; padding-bottom: 8px; }
.turn-card .message p { margin-top: 15px; }
.older-turns { margin: 0 0 22px; }
.detail-loading { color: #8ea99b; font-size: .7rem; margin: 20px 0 0 37px; }
.step-details { display: flex; flex-direction: column; gap: 7px; margin-top: 13px; }
.step-detail { border: 1px solid var(--line); color: #bad5c1; }
.step-detail summary { display: flex; align-items: center; gap: 10px; cursor: pointer; padding: 10px 12px; font-size: .67rem; }
.step-detail summary:hover { background: rgba(163,218,186,.07); }
.step-detail summary b { color: #a2d7b9; }
.step-detail summary small { margin-left: auto; color: #7fa08f; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.step-detail pre { overflow: auto; max-height: 260px; margin: 0; padding: 14px; border-top: 1px solid var(--line); color: #a3c5b1; font-size: .62rem; line-height: 1.6; white-space: pre-wrap; overflow-wrap: anywhere; }
.sr-only { position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip: rect(0,0,0,0); white-space: nowrap; border: 0; }
@media (max-width: 1180px) {
  .workspace { grid-template-columns: minmax(0,1.15fr) minmax(280px,.85fr); gap: 32px; }
  .sessions { grid-column: 1 / -1; border-right: 0; border-bottom: 1px solid var(--line); padding: 0 0 24px; }
  .sessions-heading { border: 0; padding-bottom: 0; }
  .sessions-intro { margin: 8px 0 14px; }
  .session-list { display: flex; flex-direction: row; overflow-x: auto; max-height: none; padding: 0 0 5px; }
  .session-item { flex: 0 0 190px; }
  .session-limit { display: none; }
  .trace { padding-left: 32px; }
}
@media (max-width: 800px) {
  .workspace { display: flex; flex-direction: column; gap: 34px; }
  .sessions { width: 100%; }
  .trace { padding-left: 0; }
}
@media (max-width: 600px) {
  .sessions-heading h2 { font-size: 1.7rem; }
  .session-item { flex-basis: 165px; }
  .turn-card { padding: 16px 12px 18px; }
  .turn-head { margin-bottom: 18px; }
  .turn-selector { padding: 7px; }
  .detail-loading { margin-left: 0; }
  .turn-card .message p { margin-left: 0; }
  .composer-model { flex-wrap: wrap; }
  .composer-model select { max-width: none; flex: 1 1 180px; }
  .model-refresh { margin-left: 0; }
}
@media (max-width: 1050px) {
  .topbar { flex-wrap: wrap; height: auto; min-height: 86px; padding-top: 17px; }
  .primary-nav { order: 3; width: 100%; margin-left: 0; gap: 24px; overflow-x: auto; }
  .primary-nav a { padding-block: 11px 15px; }
  .topbar-right { margin-left: auto; }
}
@media (max-width: 600px) {
  .topbar { min-height: 70px; padding-top: 12px; }
  .primary-nav { gap: 25px; }
  .primary-nav a { font-size: .68rem; }
}
</style>
