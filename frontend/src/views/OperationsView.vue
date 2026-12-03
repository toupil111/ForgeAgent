<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from "vue";
import {
  getCatalog, listApprovals, listReports, safeReportUrl,
  type ApprovalFilter, type ApprovalQueueItem, type OperationsCatalog, type ReportItem,
} from "../api/operations";
import { downloadRunReport, getRun, RunApiError, submitApproval, type ApprovalDecision, type RunDetail } from "../api/runs";

type View = "approvals" | "reports" | "catalog";
const props = defineProps<{ view: View; canApprove: boolean }>();

const approvalFilters: { value: ApprovalFilter; label: string }[] = [
  { value: "pending", label: "待处理" },
  { value: "approved", label: "已批准" },
  { value: "rejected", label: "已拒绝" },
  { value: "cancelled", label: "已取消" },
  { value: "all", label: "全部" },
];
const filter = ref<ApprovalFilter>("pending");
const approvals = ref<ApprovalQueueItem[]>([]);
const reports = ref<ReportItem[]>([]);
const catalog = ref<OperationsCatalog | null>(null);
const nextCursor = ref<string | null>(null);
const loading = ref(false);
const loadingMore = ref(false);
const listError = ref("");
const failedAppend = ref(false);
const selectedRunId = ref<string | null>(null);
const selectedRun = ref<RunDetail | null>(null);
const loadingRun = ref(false);
const reviewError = ref("");
const deciding = ref(false);
const decisionMessage = ref("");
const downloadingRunId = ref<string | null>(null);
const downloadError = ref("");
let listController: AbortController | null = null;
let detailController: AbortController | null = null;

const title = computed(() => ({
  approvals: "审批队列", reports: "分析报告", catalog: "运行配置",
})[props.view]);
const eyebrow = computed(() => ({
  approvals: "01 / APPROVAL QUEUE", reports: "02 / REPORT LIBRARY", catalog: "03 / RUNTIME CATALOG",
})[props.view]);
const canDecide = computed(() => props.canApprove && selectedRun.value?.status === "waiting_approval"
  && selectedRun.value.approval?.status === "pending");
const draftAnswer = computed(() => {
  const step = selectedRun.value?.steps.find((item) => item.kind === "model" && item.status === "completed");
  return typeof step?.payload.answer === "string" ? step.payload.answer : null;
});

function describeError(cause: unknown): string {
  if (cause instanceof RunApiError) {
    if (cause.status === 409) return "服务端状态已变化，请重新读取后再操作。";
    if (cause.status === 404) return "记录已不存在，请刷新列表。";
    return `请求失败（HTTP ${cause.status}），请稍后重试。`;
  }
  return "连接失败，请检查 API 和网络后重试。";
}

function formatTime(value: string | null): string {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString("zh-CN", { hour12: false });
}

async function downloadReport(item: ReportItem): Promise<void> {
  if (!safeReportUrl(item) || downloadingRunId.value) return;
  downloadingRunId.value = item.run_id;
  downloadError.value = "";
  try {
    await downloadRunReport(item.run_id);
  } catch (cause) {
    if (!(cause instanceof RunApiError && cause.status === 401)) {
      downloadError.value = describeError(cause);
    }
  } finally {
    downloadingRunId.value = null;
  }
}

function approvalLabel(value: string | null): string {
  return ({ pending: "待处理", approved: "已批准", rejected: "已拒绝", cancelled: "已取消" } as Record<string, string>)[value ?? ""] ?? "未审批";
}

async function loadList(append = false): Promise<void> {
  if (props.view === "catalog") return;
  listController?.abort();
  const controller = new AbortController();
  listController = controller;
  if (append) loadingMore.value = true;
  else loading.value = true;
  listError.value = "";
  failedAppend.value = false;
  try {
    const cursor = append ? nextCursor.value ?? undefined : undefined;
    if (props.view === "approvals") {
      const page = await listApprovals(filter.value, cursor, controller.signal);
      if (controller.signal.aborted) return;
      approvals.value = append ? [...approvals.value, ...page.items] : page.items;
      nextCursor.value = page.next_cursor;
    } else {
      const page = await listReports(cursor, controller.signal);
      if (controller.signal.aborted) return;
      reports.value = append ? [...reports.value, ...page.items] : page.items;
      nextCursor.value = page.next_cursor;
    }
  } catch (cause) {
    if (!controller.signal.aborted) {
      listError.value = describeError(cause);
      failedAppend.value = append;
    }
  } finally {
    if (listController === controller) {
      loading.value = false;
      loadingMore.value = false;
    }
  }
}

async function loadCatalog(): Promise<void> {
  listController?.abort();
  const controller = new AbortController();
  listController = controller;
  loading.value = true;
  listError.value = "";
  try {
    const result = await getCatalog(controller.signal);
    if (!controller.signal.aborted) catalog.value = result;
  } catch (cause) {
    if (!controller.signal.aborted) listError.value = describeError(cause);
  } finally {
    if (listController === controller) loading.value = false;
  }
}

function refresh(): void {
  if (props.view === "catalog") void loadCatalog();
  else void loadList();
}

function retryLastError(): void {
  if (failedAppend.value && nextCursor.value) void loadList(true);
  else refresh();
}

function chooseFilter(value: ApprovalFilter): void {
  if (filter.value === value) return;
  filter.value = value;
  approvals.value = [];
  nextCursor.value = null;
  selectedRunId.value = null;
  selectedRun.value = null;
  detailController?.abort();
  void loadList();
}

async function review(item: ApprovalQueueItem): Promise<void> {
  detailController?.abort();
  const controller = new AbortController();
  detailController = controller;
  selectedRunId.value = item.run_id;
  selectedRun.value = null;
  reviewError.value = "";
  decisionMessage.value = "";
  loadingRun.value = true;
  try {
    const detail = await getRun(item.run_id, controller.signal);
    if (!controller.signal.aborted) selectedRun.value = detail;
  } catch (cause) {
    if (!controller.signal.aborted) reviewError.value = describeError(cause);
  } finally {
    if (detailController === controller) loadingRun.value = false;
  }
}

async function decide(decision: ApprovalDecision): Promise<void> {
  const current = selectedRun.value;
  if (!canDecide.value || !current || deciding.value) return;
  deciding.value = true;
  reviewError.value = "";
  decisionMessage.value = "";
  try {
    await submitApproval(current.id, decision);
    // 决定后的状态可能先变成 queued；以重新读取的服务端记录为准。
    const updated = await getRun(current.id);
    if (selectedRunId.value === current.id) {
      selectedRun.value = updated;
      decisionMessage.value = decision === "approved" ? "批准已记录，Worker 正在继续执行。" : "拒绝已记录，报告不会交付。";
    }
    await loadList();
  } catch (cause) {
    if (selectedRunId.value === current.id) {
      reviewError.value = describeError(cause);
      try {
        const latest = await getRun(current.id);
        if (selectedRunId.value === current.id) selectedRun.value = latest;
      } catch { /* 保留可见的错误提示。 */ }
    }
  } finally {
    deciding.value = false;
  }
}

onMounted(refresh);
onUnmounted(() => { listController?.abort(); detailController?.abort(); });
</script>

<template>
  <main class="operations" :aria-labelledby="`${view}-title`">
    <div class="operations-heading">
      <div class="heading-copy">
        <span class="eyebrow">{{ eyebrow }} / LOCAL DEMO</span>
        <h1 :id="`${view}-title`">{{ title }}<span aria-hidden="true">.</span></h1>
        <p v-if="view === 'approvals'">查看当前租户的审批记录，复核保存的分析步骤后由审批人记录决定。</p>
        <p v-else-if="view === 'reports'">只列出已完成且可下载的生产分析。Excel 根据该 Run 保存的快照生成。</p>
        <p v-else>查看当前 Agent 与 Tool 的实际运行边界。配置仍为只读，写入治理能力待后续建设。</p>
      </div>
      <div class="heading-mark" aria-hidden="true"><span>{{ view === 'approvals' ? 'A' : view === 'reports' ? 'R' : 'C' }}</span><i /><i /></div>
    </div>

    <section class="operations-body" :aria-label="title">
      <div class="section-bar">
        <div><span class="section-line" aria-hidden="true" />{{ view === "catalog" ? "已注册能力" : view === "approvals" ? "审批记录" : "可交付文件" }}</div>
        <button type="button" class="refresh-action" :disabled="loading || loadingMore" @click="refresh">刷新列表 <span aria-hidden="true">↗</span></button>
      </div>

      <div v-if="view === 'approvals'" class="filter-bar" role="group" aria-label="审批状态筛选">
        <button v-for="option in approvalFilters" :key="option.value" type="button"
          :aria-pressed="filter === option.value" :class="{ active: filter === option.value }"
          @click="chooseFilter(option.value)">{{ option.label }}</button>
      </div>

      <p v-if="loading" class="state-note" role="status">正在读取服务端记录…</p>
      <div v-else-if="listError && !approvals.length && !reports.length && !catalog" class="state-error" role="alert"><p>{{ listError }}</p><button type="button" @click="refresh">重试读取</button></div>

      <template v-else-if="view === 'approvals'">
        <div v-if="approvals.length" class="record-list">
          <article v-for="item in approvals" :key="item.run_id" class="record-row" :class="{ selected: item.run_id === selectedRunId }">
            <span class="record-sign" aria-hidden="true">{{ item.approval_status === 'pending' ? '!' : '✓' }}</span>
            <div class="record-main"><span class="record-overline">{{ item.turn_index ? `SESSION / TURN ${String(item.turn_index).padStart(2, '0')}` : 'INDEPENDENT RUN' }} · {{ formatTime(item.created_at) }}</span><h2>{{ item.prompt }}</h2><code>{{ item.run_id }}</code></div>
            <span class="record-status" :class="item.approval_status">{{ approvalLabel(item.approval_status) }}</span>
            <button type="button" class="record-action" :aria-label="`复核 Run ${item.run_id}`" @click="review(item)">复核记录 <span aria-hidden="true">↗</span></button>
          </article>
        </div>
        <p v-else class="state-note empty-note">{{ filter === 'pending' ? '当前没有待处理审批。' : '当前筛选下没有审批记录。' }}</p>

        <section v-if="selectedRunId" class="review-panel" aria-label="审批复核">
          <div class="review-head"><div><span>RUN REVIEW / {{ selectedRunId.slice(0, 8) }}</span><h2>执行依据</h2></div><button type="button" class="close-review" @click="selectedRunId = null; selectedRun = null">关闭复核</button></div>
          <p v-if="loadingRun" class="state-note">正在读取 Run 详情…</p>
          <p v-if="reviewError" class="state-error" role="alert">{{ reviewError }}</p>
          <template v-if="selectedRun">
            <p class="review-prompt">{{ selectedRun.prompt }}</p>
            <p class="review-meta">运行：{{ selectedRun.status }} · 审批：{{ approvalLabel(selectedRun.approval?.status ?? null) }} · 保存步骤：{{ selectedRun.steps.length }}</p>
            <div v-if="draftAnswer" class="review-draft"><span>已保存的模型草稿</span><p>{{ draftAnswer }}</p></div>
            <details v-for="step in selectedRun.steps" :key="step.sequence" class="review-step"><summary>{{ String(step.sequence).padStart(2, "0") }} / {{ step.kind === 'tool' ? '工具结果' : '模型步骤' }} · {{ String(step.payload.name ?? step.status) }}</summary><pre>{{ JSON.stringify(step.payload, null, 2) }}</pre></details>
            <div v-if="canDecide" class="review-actions"><p>请核对上方分析结果。此决定仅用于本地演示。</p><button type="button" class="approve" :disabled="deciding" @click="decide('approved')">批准交付</button><button type="button" class="reject" :disabled="deciding" @click="decide('rejected')">拒绝交付</button></div>
            <p v-if="decisionMessage" class="decision-message" role="status">{{ decisionMessage }}</p>
          </template>
        </section>
      </template>

      <template v-else-if="view === 'reports'">
        <div v-if="reports.length" class="record-list">
          <article v-for="item in reports" :key="item.run_id" class="record-row report-row">
            <span class="record-sign" aria-hidden="true">↗</span>
            <div class="record-main"><span class="record-overline">{{ item.production_date }} / {{ item.line_id ?? '全部产线' }} · 最后更新 {{ formatTime(item.updated_at) }}</span><h2>{{ item.prompt }}</h2><code>{{ item.run_id }}</code></div>
            <span class="record-status approved">{{ approvalLabel(item.approval_status) }}</span>
            <button v-if="safeReportUrl(item)" type="button" class="record-action" :disabled="downloadingRunId !== null" @click="downloadReport(item)">{{ downloadingRunId === item.run_id ? "正在下载…" : "下载 Excel" }} <span aria-hidden="true">↗</span></button>
            <span v-else class="record-unavailable">下载地址无效</span>
          </article>
        </div>
        <p v-else class="state-note empty-note">暂无已完成且可下载的生产分析报告。</p>
        <p v-if="downloadError" class="state-error" role="alert">{{ downloadError }}</p>
      </template>

      <template v-else-if="catalog">
        <div class="catalog-label">AGENTS / {{ String(catalog.agents.length).padStart(2, '0') }}</div>
        <div v-if="catalog.agents.length" class="agent-list"><article v-for="agent in catalog.agents" :key="agent.id" class="agent-row"><span class="agent-symbol" aria-hidden="true">F</span><div><span>{{ agent.id }} · {{ agent.status }}</span><h2>{{ agent.name }}</h2><p>{{ agent.description }}</p></div><code>{{ agent.model_mode }}</code></article></div>
        <p v-else class="state-note">当前没有已注册 Agent。</p>
        <div class="catalog-label tools-label">TOOLS / {{ String(catalog.tools.length).padStart(2, '0') }}</div>
        <div v-if="catalog.tools.length" class="tool-list"><details v-for="tool in catalog.tools" :key="tool.name" class="tool-row"><summary><span class="tool-glyph" aria-hidden="true">◇</span><span><strong>{{ tool.name }}</strong><small>{{ tool.description }}</small></span><em>{{ tool.read_only ? '只读' : '非只读' }}</em></summary><pre>{{ JSON.stringify(tool.input_schema, null, 2) }}</pre></details></div>
        <p v-else class="state-note">当前没有已注册 Tool。</p>
        <p class="catalog-boundary">以上为只读运行清单。正式配置变更、发布和授权需在后续治理阶段实现。</p>
      </template>

      <button v-if="nextCursor && !loading" type="button" class="load-more" :disabled="loadingMore" @click="loadList(true)">{{ loadingMore ? "读取中…" : "加载更多记录" }}</button>
      <p v-if="listError && (approvals.length || reports.length || catalog)" class="state-error" role="alert">{{ listError }} <button type="button" @click="retryLastError">重试</button></p>
    </section>
  </main>
</template>

<style scoped>
.operations { width: min(100% - 72px, 1400px); margin: 0 auto; padding: 48px 0 100px; flex: 1; }
.operations-heading { display: flex; align-items: flex-start; justify-content: space-between; gap: 32px; min-height: 250px; border-bottom: 1px solid var(--line); }
.heading-copy { max-width: 750px; }
.eyebrow, .catalog-label, .record-overline, .review-head span, .review-draft span { color: #94bea8; font-size: .65rem; letter-spacing: .13em; }
.operations h1 { margin: 19px 0 15px; color: #e8efeb; font-size: clamp(3.5rem, 7vw, 6.4rem); font-weight: 600; line-height: 1; }
.operations h1 span { color: #b4e0c5; }
.heading-copy p { max-width: 630px; margin: 0; color: #91ada0; font-size: .81rem; line-height: 1.9; }
.heading-mark { position: relative; display: grid; place-items: center; width: 124px; height: 124px; margin: 10px 22px 0 0; border: 1px solid rgba(163,218,186,.3); transform: rotate(-16deg); flex: none; }
.heading-mark span { color: rgba(181,226,203,.6); font: 600 4rem/1 "Barlow Condensed",sans-serif; transform: rotate(16deg); }
.heading-mark i { position: absolute; display: block; width: 8px; height: 8px; background: #b4e0c5; }
.heading-mark i:nth-child(2) { top: -4px; left: -4px; }.heading-mark i:nth-child(3) { right: -4px; bottom: -4px; }
.operations-body { padding-top: 28px; }
.section-bar { display: flex; align-items: center; justify-content: space-between; gap: 20px; color: #c6dbcf; font-size: .76rem; }
.section-bar > div { display: flex; align-items: center; gap: 11px; }.section-line { display: block; width: 22px; height: 1px; background: #a3daba; }
.refresh-action, .close-review { padding: 9px 0; border: 0; background: none; color: #a5d4b8; font-size: .69rem; }
.refresh-action:hover:not(:disabled), .close-review:hover { color: #fff; }.refresh-action:disabled { opacity: .5; }
.filter-bar { display: flex; flex-wrap: wrap; gap: 8px; margin: 28px 0 22px; }
.filter-bar button { min-height: 36px; padding: 0 14px; color: #9db6a8; border: 1px solid var(--line); background: transparent; font-size: .7rem; }
.filter-bar button:hover { color: #e2f0e6; border-color: var(--line-strong); }.filter-bar button.active { color: #11231d; background: #b5e2cb; border-color: #b5e2cb; }
.record-list { margin-top: 18px; border-top: 1px solid var(--line); }
.record-row { display: grid; grid-template-columns: 34px minmax(0,1fr) 105px 120px; align-items: center; gap: 22px; padding: 25px 5px; border-bottom: 1px solid var(--line); }
.record-row.selected { background: linear-gradient(90deg,rgba(163,218,186,.08),transparent 65%); }
.record-sign { display: grid; place-items: center; width: 27px; height: 27px; color: #e1c894; border: 1px solid rgba(225,200,148,.5); font-size: .75rem; }.report-row .record-sign { color: #c6e6d1; border-color: rgba(184,226,199,.45); }
.record-main { min-width: 0; }.record-main h2 { margin: 10px 0 8px; color: #e4eee8; font-size: clamp(1.15rem,1.8vw,1.55rem); font-weight: 500; line-height: 1.25; overflow-wrap: anywhere; }.record-main code { color: #6c9482; font-size: .65rem; overflow-wrap: anywhere; }
.record-status { display: inline-flex; align-items: center; justify-content: center; min-height: 30px; color: #cdbd99; border: 1px solid rgba(213,182,129,.3); font-size: .67rem; white-space: nowrap; }.record-status.approved { color: #b9ddc6; border-color: rgba(163,218,186,.32); }.record-status.rejected,.record-status.cancelled { color: #e3ae9b; border-color: rgba(227,174,155,.3); }
.record-action { display: inline-flex; align-items: center; justify-content: space-between; gap: 8px; min-height: 36px; padding: 0 11px; color: #b9e6c9; border: 1px solid rgba(174,223,193,.36); background: rgba(174,223,193,.04); font-size: .68rem; text-decoration: none; white-space: nowrap; cursor: pointer; }.record-action:hover { background: rgba(174,223,193,.13); }.record-action:disabled { opacity: .65; cursor: wait; }.record-unavailable { color: #e4a992; font-size: .68rem; }
.state-note { margin: 24px 0; color: #8baa98; font-size: .77rem; line-height: 1.8; }.empty-note { min-height: 220px; display: flex; align-items: center; border-top: 1px solid var(--line); }
.state-error { margin: 24px 0; padding: 13px 17px; color: #e8b1a1; border: 1px solid rgba(230,145,123,.3); background: rgba(146,65,49,.14); font-size: .75rem; line-height: 1.7; }.state-error p { margin: 0 0 8px; }.state-error button { color: inherit; padding: 0; border: 0; background: none; text-decoration: underline; }
.load-more { display: block; width: 100%; margin-top: 22px; padding: 13px; color: #add5b9; border: 1px solid var(--line); background: rgba(163,218,186,.04); font-size: .7rem; }.load-more:hover:not(:disabled) { background: rgba(163,218,186,.11); }.load-more:disabled { opacity: .5; }
.review-panel { margin-top: 48px; padding: 28px 32px; border: 1px solid rgba(174,223,193,.26); background: rgba(22,43,38,.47); }.review-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 20px; }.review-head h2 { margin: 7px 0 0; color: #e2eee6; font-size: 2rem; font-weight: 500; }.review-prompt { color: #dbe9df; font-size: 1.1rem; line-height: 1.6; }.review-meta { color: #8eb29d; font-size: .69rem; overflow-wrap: anywhere; }.review-draft { padding: 16px 0; border-top: 1px solid var(--line); }.review-draft p { color: #d6e9db; font-size: .85rem; line-height: 1.8; white-space: pre-wrap; }
.review-step { border-top: 1px solid var(--line); color: #aec9b8; font-size: .72rem; }.review-step summary { cursor: pointer; padding: 14px 0; }.review-step pre,.tool-row pre { max-height: 320px; overflow: auto; margin: 0 0 16px; padding: 16px; color: #aec9b8; background: rgba(8,22,21,.6); font-size: .66rem; line-height: 1.6; white-space: pre-wrap; overflow-wrap: anywhere; }
.review-actions { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; padding-top: 20px; border-top: 1px solid var(--line); }.review-actions p { flex: 1 1 100%; margin: 0 0 5px; color: #a8bba8; font-size: .71rem; }.review-actions button { min-height: 38px; padding: 0 17px; font-size: .7rem; }.review-actions .approve { color: #152820; border: 0; background: #b5e2cb; }.review-actions .reject { color: #e7b1a0; border: 1px solid rgba(231,177,160,.4); background: transparent; }.review-actions button:disabled { opacity: .5; }.decision-message { color: #b5e2cb; font-size: .72rem; }
.catalog-label { margin: 34px 0 16px; }.tools-label { margin-top: 64px; }.agent-row { display: flex; align-items: flex-start; gap: 22px; padding: 25px 4px; border-top: 1px solid var(--line); border-bottom: 1px solid var(--line); }.agent-symbol { display: grid; place-items: center; width: 42px; height: 42px; flex: none; color: #10231c; background: #b5e2cb; font: 700 1.8rem/1 "Barlow Condensed",sans-serif; }.agent-row > div { flex: 1; min-width: 0; }.agent-row div span { color: #92b69f; font-size: .64rem; letter-spacing: .12em; }.agent-row h2 { margin: 6px 0; color: #edf4ed; font-size: 1.7rem; font-weight: 500; }.agent-row p { margin: 0; color: #9bb4a3; font-size: .75rem; line-height: 1.8; }.agent-row code { color: #b5dac2; border: 1px solid var(--line-strong); padding: 8px 10px; font-size: .66rem; white-space: nowrap; }
.tool-row { border-top: 1px solid var(--line); }.tool-row:last-child { border-bottom: 1px solid var(--line); }.tool-row summary { display: flex; align-items: center; gap: 16px; min-height: 70px; cursor: pointer; list-style: none; }.tool-row summary::-webkit-details-marker { display: none; }.tool-glyph { color: #afd9bd; font-size: 1.25rem; }.tool-row summary > span:nth-child(2) { display: flex; flex: 1; min-width: 0; flex-direction: column; gap: 5px; }.tool-row strong { color: #dcebe0; font-size: .8rem; font-weight: 500; }.tool-row small { color: #91a99a; font-size: .69rem; line-height: 1.5; }.tool-row em { color: #a7d5b6; font-style: normal; font-size: .65rem; border: 1px solid var(--line); padding: 5px 8px; white-space: nowrap; }.catalog-boundary { color: #7f9d8b; padding: 18px 0 0; font-size: .7rem; line-height: 1.8; }
@media(max-width:800px){.operations { width: min(100% - 48px,1400px); padding-top: 36px; }.operations-heading { min-height: 220px; }.heading-mark { width: 90px; height: 90px; margin-right: 5px; }.heading-mark span { font-size: 3rem; }.record-row { grid-template-columns: 30px minmax(0,1fr) 90px; gap: 15px; }.record-action,.record-unavailable { grid-column: 2/-1; justify-self: start; }.review-panel { padding: 22px; }}
@media(max-width:600px){.operations { width: min(100% - 32px,1400px); padding-top: 28px; }.operations-heading { min-height: 205px; }.operations h1 { font-size: 3.45rem; }.heading-copy p { font-size: .74rem; }.heading-mark { width: 50px; height: 50px; margin-top: 30px; }.heading-mark span { font-size: 1.8rem; }.heading-mark i { width: 5px; height: 5px; }.record-row { grid-template-columns: 25px minmax(0,1fr); gap: 10px 12px; padding: 21px 0; }.record-status { grid-column: 2; justify-self: start; min-height: 27px; padding: 0 10px; }.record-action,.record-unavailable { grid-column: 2; }.record-main h2 { font-size: 1.18rem; }.review-panel { margin-top: 32px; padding: 17px; }.review-head h2 { font-size: 1.7rem; }.agent-row { gap: 14px; }.agent-row code { align-self: flex-end; max-width: 90px; overflow-wrap: anywhere; white-space: normal; }.tool-row summary { align-items: flex-start; padding: 17px 0; }.tool-row em { margin-left: auto; }}
</style>
