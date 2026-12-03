import { computed, ref } from "vue";
import {
  RunApiError,
  cancelRun,
  createRun,
  getRun,
  getRunEventHistory,
  getRunModelOptions,
  runEventsUrl,
  runReportUrl,
  submitApproval,
  type ApprovalDecision,
  type RunDetail,
  type RunEvent,
  type RunModelChoice,
  type RunModelOption,
  type RunStatus,
} from "../api/runs";
import { createSessionRun } from "../api/sessions";

type StreamStatus = "idle" | "connecting" | "connected" | "reconnecting";

const eventKinds = [
  "run_queued",
  "run_started",
  "tool_started",
  "step_recorded",
  "approval_requested",
  "approval_decided",
  "run_completed",
  "run_rejected",
  "run_failed",
  "run_cancelled",
] as const;

const terminalStatuses = new Set<RunStatus>(["completed", "rejected", "failed", "cancelled"]);
const supportedModelChoices = new Set<RunModelChoice>(["demo", "deepseek-flash", "deepseek-v4-pro"]);
const demoModelOption: RunModelOption = {
  id: "demo", label: "规则演示模型", external: false, disclosure: "在本地运行规则演示模型。",
};

function describeError(cause: unknown): string {
  if (cause instanceof RunApiError) {
    if (cause.status === 400) return "所选模型当前不可用，请刷新模型选项后重试。";
    if (cause.status === 422) return "输入未通过校验；请检查内容长度，或重新加载模型选项确认模型可用。";
    if (cause.status === 503) return "任务服务暂不可用，请稍后重试。";
    if (cause.status === 404) return "找不到这次任务，请重新发送。";
    if (cause.status === 409) return "任务或审批状态已变化，请刷新后查看。";
    return `请求失败（HTTP ${cause.status}），请重试。`;
  }
  return "连接失败，请检查 API 与网络后重试。";
}

/** 只管理当前选中的 Run；切换时废弃旧请求和 SSE。 */
export function useRunWorkspace() {
  const prompt = ref("");
  const modelChoice = ref<RunModelChoice>("demo");
  const modelOptions = ref<RunModelOption[]>([demoModelOption]);
  const modelOptionsLoading = ref(false);
  const modelOptionsError = ref("");
  const apiStatus = ref<"checking" | "online" | "offline">("checking");
  const activePrompt = ref("");
  const activeRunId = ref<string | null>(null);
  const run = ref<RunDetail | null>(null);
  const status = ref<RunStatus | null>(null);
  const events = ref<RunEvent[]>([]);
  const error = ref("");
  const streamStatus = ref<StreamStatus>("idle");
  const submitting = ref(false);
  const cancelling = ref(false);
  const decidingApproval = ref(false);
  const opening = ref(false);

  let source: EventSource | null = null;
  let createController: AbortController | null = null;
  let generation = 0;
  let modelOptionsSequence = 0;
  let lastEventId = 0;
  let refreshSequence = 0;

  const promptLength = computed(() => Array.from(prompt.value.trim()).length);
  const selectedModelOption = computed(() =>
    modelOptions.value.find((option) => option.id === modelChoice.value) ?? demoModelOption,
  );
  const canSubmit = computed(
    () =>
      !submitting.value &&
      promptLength.value >= 1 &&
      promptLength.value <= 500 &&
      modelOptions.value.some((option) => option.id === modelChoice.value) &&
      (status.value === null || terminalStatuses.has(status.value)),
  );
  const canCancel = computed(
    () =>
      !cancelling.value &&
      !decidingApproval.value &&
      activeRunId.value !== null &&
      (status.value === "queued" || status.value === "running" || status.value === "waiting_approval"),
  );
  const canDecideApproval = computed(
    () =>
      !decidingApproval.value &&
      !cancelling.value &&
      activeRunId.value !== null &&
      run.value?.id === activeRunId.value &&
      status.value === "waiting_approval" &&
      run.value.status === "waiting_approval" &&
      run.value.approval?.status === "pending",
  );

  const analysisResult = computed(() => {
    const detail = run.value;
    // 只使用当前已完成 Run 的分析工具快照；原日报和回声任务没有下载入口。
    if (
      !detail ||
      detail.id !== activeRunId.value ||
      detail.status !== "completed" ||
      status.value !== "completed"
    ) return null;
    const step = detail.steps.find(
      (item) =>
        item.kind === "tool" &&
        item.status === "completed" &&
        item.payload.name === "manufacturing_daily_analysis",
    );
    const result = step?.payload.result;
    return result !== null && typeof result === "object" && !Array.isArray(result)
      ? result as Record<string, unknown>
      : null;
  });
  const reportUrl = computed(() =>
    analysisResult.value?.found === true && activeRunId.value
      ? runReportUrl(activeRunId.value)
      : null,
  );
  const reportHasNoData = computed(() => analysisResult.value?.found === false);

  function closeStream(): void {
    source?.close();
    source = null;
    streamStatus.value = "idle";
  }

  function clearRun(): void {
    generation += 1;
    createController?.abort();
    createController = null;
    closeStream();
    lastEventId = 0;
    refreshSequence = 0;
    activeRunId.value = null;
    activePrompt.value = "";
    run.value = null;
    status.value = null;
    events.value = [];
    error.value = "";
    submitting.value = false;
    cancelling.value = false;
    decidingApproval.value = false;
    opening.value = false;
  }

  async function checkHealth(): Promise<void> {
    const currentGeneration = generation;
    try {
      const response = await fetch("/api/health", { signal: AbortSignal.timeout(3000) });
      if (currentGeneration === generation) apiStatus.value = response.ok ? "online" : "offline";
    } catch {
      if (currentGeneration === generation) apiStatus.value = "offline";
    }
  }

  async function loadModelOptions(): Promise<void> {
    const sequence = ++modelOptionsSequence;
    modelOptionsLoading.value = true;
    modelOptionsError.value = "";
    try {
      const response = await getRunModelOptions();
      if (sequence !== modelOptionsSequence) return;
      // 只显示客户端认识的选项；服务端仍在创建事务中最终校验选择。
      const available = response.options.filter((option) =>
        supportedModelChoices.has(option.id) &&
        typeof option.label === "string" &&
        (option.id === "demo" ? option.disclosure === null || typeof option.disclosure === "string" : typeof option.disclosure === "string") &&
        option.external === (option.id !== "demo"),
      );
      modelOptions.value = [
        available.find((option) => option.id === "demo") ?? demoModelOption,
        ...available.filter((option) => option.id !== "demo"),
      ];
      if (!modelOptions.value.some((option) => option.id === modelChoice.value)) modelChoice.value = "demo";
    } catch {
      if (sequence !== modelOptionsSequence) return;
      modelOptions.value = [demoModelOption];
      modelChoice.value = "demo";
      modelOptionsError.value = "模型选项读取失败，当前仅显示规则演示模型。";
    } finally {
      if (sequence === modelOptionsSequence) modelOptionsLoading.value = false;
    }
  }

  async function refreshRun(): Promise<void> {
    const runId = activeRunId.value;
    if (!runId) return;
    const currentGeneration = generation;
    const sequence = ++refreshSequence;
    try {
      const detail = await getRun(runId);
      // 多个 GET 可能乱序返回，只接受当前任务的最新请求。
      if (currentGeneration !== generation || sequence !== refreshSequence) return;
      run.value = detail;
      activePrompt.value = detail.prompt;
      status.value = detail.status;
      error.value = "";
      if (terminalStatuses.has(detail.status)) {
        // 终态可能落在历史页和 SSE 建连之间，关闭连接前补齐缺口。
        try {
          await loadHistory(runId, lastEventId, currentGeneration);
        } catch (cause) {
          if (currentGeneration === generation && sequence === refreshSequence) {
            error.value = `历史事件读取失败。${describeError(cause)}`;
          }
        }
        if (currentGeneration === generation && sequence === refreshSequence) closeStream();
      }
    } catch (cause) {
      if (currentGeneration === generation && sequence === refreshSequence) {
        if (status.value && terminalStatuses.has(status.value)) {
          try {
            await loadHistory(runId, lastEventId, currentGeneration);
          } catch {
            // 终态事件已观察到；下次手动重新加载可补齐历史。
          }
          if (currentGeneration === generation && sequence === refreshSequence) closeStream();
        }
        if (currentGeneration === generation && sequence === refreshSequence) {
          error.value = describeError(cause);
        }
      }
    }
  }

  async function loadHistory(runId: string, afterId: number, currentGeneration: number): Promise<void> {
    let cursor = afterId;
    let hasMore = true;
    while (hasMore) {
      const history = await getRunEventHistory(runId, cursor);
      if (currentGeneration !== generation || activeRunId.value !== runId) return;
      for (const item of history.items) {
        if (!Number.isSafeInteger(item.id) || item.id <= lastEventId) continue;
        events.value.push(item);
        lastEventId = item.id;
      }
      hasMore = history.next_after_id !== null && history.next_after_id > cursor;
      if (history.next_after_id !== null) cursor = history.next_after_id;
    }
  }

  /** 先读取持久事件，再接 SSE；SSE 会重放事件，按全局事件 ID 去重。 */
  async function selectRun(runId: string): Promise<void> {
    clearRun();
    const currentGeneration = generation;
    activeRunId.value = runId;
    opening.value = true;
    try {
      const detail = await getRun(runId);
      if (currentGeneration !== generation) return;
      run.value = detail;
      activePrompt.value = detail.prompt;
      status.value = detail.status;

      try {
        await loadHistory(runId, 0, currentGeneration);
      } catch (cause) {
        if (currentGeneration !== generation) return;
        error.value = `历史事件读取失败。${describeError(cause)}`;
      }

      if (!terminalStatuses.has(detail.status)) {
        try {
          startStream(runId, currentGeneration);
        } catch {
          error.value = "事件流不可用，请刷新任务状态。";
        }
        // 加载历史与建立连接之间可能已改变状态，再查一次服务端。
        await refreshRun();
      }
    } catch (cause) {
      if (currentGeneration === generation) error.value = describeError(cause);
    } finally {
      if (currentGeneration === generation) opening.value = false;
    }
  }

  function startStream(runId: string, currentGeneration: number): void {
    closeStream();
    const connection = new EventSource(runEventsUrl(runId));
    source = connection;
    streamStatus.value = "connecting";

    const isCurrent = () => currentGeneration === generation && activeRunId.value === runId;
    connection.onopen = () => {
      if (isCurrent()) streamStatus.value = "connected";
    };
    connection.onerror = () => {
      if (!isCurrent()) return;
      // EventSource 会自行重连；查询权威状态可发现断线期间已完成的 Run。
      streamStatus.value = "reconnecting";
      void refreshRun();
    };

    for (const kind of eventKinds) {
      connection.addEventListener(kind, (message) => {
        if (!isCurrent()) return;
        let item: RunEvent;
        try {
          item = JSON.parse((message as MessageEvent).data) as RunEvent;
        } catch {
          error.value = "执行事件格式错误，请刷新任务状态。";
          return;
        }
        if (
          !Number.isSafeInteger(item.id) ||
          typeof item.kind !== "string" ||
          item.kind !== kind ||
          item.id <= lastEventId
        ) return;
        lastEventId = item.id;
        events.value.push(item);
        if (kind === "run_started") status.value = "running";
        if (kind === "approval_requested") {
          status.value = "waiting_approval";
          void refreshRun();
        }
        if (kind === "approval_decided") void refreshRun();
        if (kind === "run_completed" || kind === "run_rejected" || kind === "run_failed" || kind === "run_cancelled") {
          status.value = kind.slice(4) as RunStatus;
          void refreshRun();
        }
      });
    }
  }

  async function submit(
    sessionId?: string,
    clientTurnId?: string,
    requestedModel: RunModelChoice = modelChoice.value,
  ): Promise<string | null> {
    const text = prompt.value.trim();
    const length = Array.from(text).length;
    if (length < 1 || length > 500) {
      error.value = "请输入 1–500 个字符。";
      return null;
    }
    if (!modelOptions.value.some((option) => option.id === requestedModel)) {
      error.value = "所选模型当前不可用，请重新选择。";
      return null;
    }
    if (submitting.value || (status.value !== null && !terminalStatuses.has(status.value))) return null;

    // 新任务废弃旧流和旧 GET 回调，防止迟到事件覆盖当前页面。
    const currentGeneration = ++generation;
    closeStream();
    lastEventId = 0;
    refreshSequence = 0;
    events.value = [];
    run.value = null;
    status.value = null;
    activeRunId.value = null;
    activePrompt.value = text;
    error.value = "";
    submitting.value = true;
    decidingApproval.value = false;
    createController = new AbortController();
    try {
      const created = sessionId && clientTurnId
        ? await createSessionRun(sessionId, text, clientTurnId, requestedModel, createController.signal)
        : await createRun(text, requestedModel, createController.signal);
      if (currentGeneration !== generation) return null;
      prompt.value = "";
      // 下一轮重新从本地规则模型开始；外部发送需要每轮显式选择。
      modelChoice.value = "demo";
      if (sessionId) {
        await selectRun(created.id);
        return created.id;
      }
      activeRunId.value = created.id;
      status.value = created.status;
      try {
        startStream(created.id, currentGeneration);
      } catch {
        error.value = "事件流不可用，请刷新任务状态。";
        void refreshRun();
      }
      return created.id;
    } catch (cause) {
      if (currentGeneration === generation) {
        error.value = describeError(cause);
        activePrompt.value = "";
      }
      return null;
    } finally {
      if (currentGeneration === generation) submitting.value = false;
      if (currentGeneration === generation) createController = null;
    }
  }

  async function cancel(): Promise<void> {
    const runId = activeRunId.value;
    if (!runId || !canCancel.value) return;
    const currentGeneration = generation;
    cancelling.value = true;
    try {
      const response = await cancelRun(runId);
      if (currentGeneration !== generation || activeRunId.value !== runId) return;
      // cancelled=false 可能意味着 Worker 已完成；使用服务器返回的真实状态。
      // SSE 可能已收到终态；迟到的 HTTP 响应不能把页面倒退回队列。
      if (status.value === null || !terminalStatuses.has(status.value)) {
        status.value = response.status;
      }
      if (terminalStatuses.has(response.status)) {
        closeStream();
        await refreshRun();
      }
    } catch (cause) {
      if (currentGeneration === generation) error.value = describeError(cause);
    } finally {
      if (currentGeneration === generation) cancelling.value = false;
    }
  }

  async function decideApproval(decision: ApprovalDecision): Promise<void> {
    const runId = activeRunId.value;
    if (!runId || !canDecideApproval.value) return;
    const currentGeneration = generation;
    decidingApproval.value = true;
    error.value = "";
    try {
      const response = await submitApproval(runId, decision);
      if (currentGeneration !== generation || activeRunId.value !== runId) return;
      // Worker 可能已消费恢复任务；直接读取服务端状态，避免本地推断审批结果。
      // 审批决定已入队后，Worker 可能比 POST 响应更快完成。
      if (status.value === null || !terminalStatuses.has(status.value)) {
        status.value = response.status;
      }
      await refreshRun();
    } catch (cause) {
      if (currentGeneration === generation && activeRunId.value === runId) {
        await refreshRun();
        error.value = describeError(cause);
      }
    } finally {
      if (currentGeneration === generation) decidingApproval.value = false;
    }
  }

  function dispose(): void {
    generation += 1;
    modelOptionsSequence += 1;
    createController?.abort();
    closeStream();
  }

  return {
    prompt,
    modelChoice,
    modelOptions,
    modelOptionsLoading,
    modelOptionsError,
    selectedModelOption,
    apiStatus,
    activePrompt,
    activeRunId,
    run,
    status,
    events,
    error,
    streamStatus,
    submitting,
    cancelling,
    decidingApproval,
    opening,
    canSubmit,
    canCancel,
    canDecideApproval,
    reportUrl,
    reportHasNoData,
    checkHealth,
    loadModelOptions,
    submit,
    cancel,
    decideApproval,
    refreshRun,
    selectRun,
    clearRun,
    dispose,
  };
}
