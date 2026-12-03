import { ref } from "vue";
import { getRunAudit, RunApiError, type RunAuditEvent } from "../api/runs";

function describeAuditError(cause: unknown): string {
  if (cause instanceof RunApiError) {
    if (cause.status === 404) return "这次运行已不存在，请重新选择。";
    return `审计记录读取失败（HTTP ${cause.status}），请重试。`;
  }
  return "审计记录连接失败，请检查网络后重试。";
}

/** 审计是服务端追加记录；切换 Run 时废弃旧请求，避免跨轮混入。 */
export function useRunAudit() {
  const selectedRunId = ref<string | null>(null);
  const items = ref<RunAuditEvent[]>([]);
  const nextBeforeId = ref<number | null>(null);
  const loading = ref(false);
  const loadingMore = ref(false);
  const error = ref("");

  let generation = 0;
  let controller: AbortController | null = null;

  async function loadPage(append: boolean, currentGeneration: number): Promise<void> {
    const runId = selectedRunId.value;
    if (!runId) return;
    const beforeId = append ? nextBeforeId.value ?? undefined : undefined;
    if (append && beforeId === undefined) return;

    const request = new AbortController();
    controller = request;
    if (append) loadingMore.value = true;
    else loading.value = true;
    error.value = "";
    try {
      const page = await getRunAudit(runId, beforeId, request.signal);
      if (currentGeneration !== generation || request.signal.aborted) return;
      items.value = append ? [...items.value, ...page.items] : page.items;
      nextBeforeId.value = page.next_before_id;
    } catch (cause) {
      if (currentGeneration === generation && !request.signal.aborted) {
        error.value = describeAuditError(cause);
      }
    } finally {
      if (currentGeneration === generation && controller === request) {
        loading.value = false;
        loadingMore.value = false;
        controller = null;
      }
    }
  }

  function clear(): void {
    generation += 1;
    controller?.abort();
    controller = null;
    selectedRunId.value = null;
    items.value = [];
    nextBeforeId.value = null;
    loading.value = false;
    loadingMore.value = false;
    error.value = "";
  }

  async function selectRun(runId: string | null): Promise<void> {
    clear();
    selectedRunId.value = runId;
    if (runId) await loadPage(false, generation);
  }

  async function refresh(): Promise<void> {
    const runId = selectedRunId.value;
    if (!runId) return;
    await selectRun(runId);
  }

  async function loadMore(): Promise<void> {
    if (loading.value || loadingMore.value || nextBeforeId.value === null) return;
    await loadPage(true, generation);
  }

  return {
    selectedRunId,
    items,
    nextBeforeId,
    loading,
    loadingMore,
    error,
    selectRun,
    refresh,
    loadMore,
    clear,
  };
}
