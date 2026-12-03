import { computed, ref, watch } from "vue";
import { RunApiError, type RunDetail, type RunModelChoice, type RunStatus } from "../api/runs";
import {
  createSession,
  getSession,
  listSessionRuns,
  listSessions,
  type SessionRunSummary,
  type SessionSummary,
} from "../api/sessions";
import { useRunWorkspace } from "./useRunWorkspace";

const selectedSessionKey = "forgeagent.selectedSessionId";
const activeStatuses = new Set<RunStatus>(["queued", "running", "waiting_approval"]);

function describeSessionError(cause: unknown): string {
  if (cause instanceof RunApiError) {
    if (cause.status === 404) return "会话已不存在，请选择其他会话。";
    if (cause.status === 409) return "当前会话仍有运行或待审批任务，请先处理。";
    return `会话请求失败（HTTP ${cause.status}），请重试。`;
  }
  return "会话连接失败，请检查 API 与网络后重试。";
}

function readSelectedSession(): string | null {
  try { return localStorage.getItem(selectedSessionKey); } catch { return null; }
}

function saveSelectedSession(value: string | null): void {
  try {
    if (value) localStorage.setItem(selectedSessionKey, value);
    else localStorage.removeItem(selectedSessionKey);
  } catch { /* 禁用本地存储时仍可使用当前页面。 */ }
}

/** 会话列表和轮次属于服务端；本地只记住用户当前选择和待重试幂等键。 */
export function useSessionWorkspace() {
  const runWorkspace = useRunWorkspace();
  const sessions = ref<SessionSummary[]>([]);
  const selectedSessionId = ref<string | null>(null);
  const turns = ref<SessionRunSummary[]>([]);
  const nextSessionCursor = ref<string | null>(null);
  const nextBeforeTurn = ref<number | null>(null);
  const loadingSessions = ref(false);
  const loadingTurns = ref(false);
  const creatingSession = ref(false);
  const sessionError = ref("");

  let selectionGeneration = 0;
  let listSequence = 0;
  let turnsSequence = 0;
  let activeTurnPoll: ReturnType<typeof setInterval> | null = null;
  let pendingTurn: { sessionId: string; prompt: string; model: RunModelChoice; id: string } | null = null;

  const selectedSession = computed(() =>
    sessions.value.find((item) => item.id === selectedSessionId.value) ?? null,
  );
  const activeTurn = computed(() => turns.value.find((item) => activeStatuses.has(item.status)) ?? null);
  const canSend = computed(() =>
    selectedSessionId.value !== null &&
    !loadingTurns.value &&
    !creatingSession.value &&
    activeTurn.value === null &&
    runWorkspace.canSubmit.value,
  );

  async function refreshSessions(): Promise<void> {
    const sequence = ++listSequence;
    loadingSessions.value = true;
    try {
      const page = await listSessions();
      if (sequence !== listSequence) return;
      const selected = sessions.value.find((item) => item.id === selectedSessionId.value);
      sessions.value = page.items;
      if (selected && !page.items.some((item) => item.id === selected.id)) {
        sessions.value.push(selected);
      }
      nextSessionCursor.value = page.next_cursor;
      sessionError.value = "";
    } catch (cause) {
      if (sequence === listSequence) sessionError.value = describeSessionError(cause);
    } finally {
      if (sequence === listSequence) loadingSessions.value = false;
    }
  }

  async function loadMoreSessions(): Promise<void> {
    const cursor = nextSessionCursor.value;
    if (!cursor || loadingSessions.value) return;
    const sequence = ++listSequence;
    loadingSessions.value = true;
    try {
      const page = await listSessions(cursor);
      if (sequence !== listSequence) return;
      const known = new Set(sessions.value.map((item) => item.id));
      sessions.value.push(...page.items.filter((item) => !known.has(item.id)));
      nextSessionCursor.value = page.next_cursor;
    } catch (cause) {
      if (sequence === listSequence) sessionError.value = describeSessionError(cause);
    } finally {
      if (sequence === listSequence) loadingSessions.value = false;
    }
  }

  async function refreshTurns(): Promise<void> {
    const sessionId = selectedSessionId.value;
    if (!sessionId) return;
    const currentGeneration = selectionGeneration;
    const sequence = ++turnsSequence;
    loadingTurns.value = true;
    try {
      const page = await listSessionRuns(sessionId);
      if (currentGeneration !== selectionGeneration || sequence !== turnsSequence) return;
      // 后台刷新最新状态时保留用户已加载的更早轮次。
      const hadTurns = turns.value.length > 0;
      const merged = new Map(turns.value.map((item) => [item.id, item]));
      for (const item of page.items) merged.set(item.id, item);
      turns.value = [...merged.values()].sort((a, b) => a.turn_index - b.turn_index);
      if (!hadTurns) nextBeforeTurn.value = page.next_before_turn;
      else if (nextBeforeTurn.value !== null && page.next_before_turn !== null) {
        nextBeforeTurn.value = Math.min(nextBeforeTurn.value, page.next_before_turn);
      } else if (page.next_before_turn === null) {
        nextBeforeTurn.value = null;
      }
      sessionError.value = "";
    } catch (cause) {
      if (currentGeneration === selectionGeneration && sequence === turnsSequence) {
        sessionError.value = describeSessionError(cause);
      }
    } finally {
      if (currentGeneration === selectionGeneration && sequence === turnsSequence) loadingTurns.value = false;
    }
  }

  async function loadOlderTurns(): Promise<void> {
    const sessionId = selectedSessionId.value;
    const beforeTurn = nextBeforeTurn.value;
    if (!sessionId || !beforeTurn || loadingTurns.value) return;
    const currentGeneration = selectionGeneration;
    const sequence = ++turnsSequence;
    loadingTurns.value = true;
    try {
      const page = await listSessionRuns(sessionId, beforeTurn);
      if (currentGeneration !== selectionGeneration || sequence !== turnsSequence) return;
      const known = new Set(turns.value.map((item) => item.id));
      turns.value = [...page.items.filter((item) => !known.has(item.id)).reverse(), ...turns.value];
      nextBeforeTurn.value = page.next_before_turn;
    } catch (cause) {
      if (currentGeneration === selectionGeneration && sequence === turnsSequence) {
        sessionError.value = describeSessionError(cause);
      }
    } finally {
      if (currentGeneration === selectionGeneration && sequence === turnsSequence) loadingTurns.value = false;
    }
  }

  async function selectSession(sessionId: string): Promise<void> {
    const currentGeneration = ++selectionGeneration;
    turnsSequence += 1;
    selectedSessionId.value = sessionId;
    saveSelectedSession(sessionId);
    turns.value = [];
    nextBeforeTurn.value = null;
    sessionError.value = "";
    runWorkspace.clearRun();
    await refreshTurns();
    if (currentGeneration !== selectionGeneration) return;
    const latest = turns.value.at(-1);
    if (latest) await runWorkspace.selectRun(latest.id);
  }

  async function selectTurn(runId: string): Promise<void> {
    if (!turns.value.some((item) => item.id === runId)) return;
    await runWorkspace.selectRun(runId);
  }

  async function initialize(): Promise<void> {
    runWorkspace.checkHealth();
    void runWorkspace.loadModelOptions();
    const initialGeneration = selectionGeneration;
    await refreshSessions();
    if (initialGeneration !== selectionGeneration) return;
    const remembered = readSelectedSession();
    if (remembered && !sessions.value.some((item) => item.id === remembered)) {
      try {
        sessions.value.push(await getSession(remembered));
      } catch {
        saveSelectedSession(null);
      }
    }
    if (initialGeneration !== selectionGeneration) return;
    const initial = sessions.value.find((item) => item.id === remembered) ?? sessions.value[0];
    if (initial) await selectSession(initial.id);
  }

  async function startSession(): Promise<void> {
    if (creatingSession.value) return;
    const currentGeneration = selectionGeneration;
    creatingSession.value = true;
    sessionError.value = "";
    try {
      const created = await createSession();
      sessions.value.unshift(created);
      // 创建响应迟到时保留新会话在列表，但尊重用户随后做出的切换。
      if (currentGeneration === selectionGeneration) await selectSession(created.id);
    } catch (cause) {
      sessionError.value = describeSessionError(cause);
    } finally {
      creatingSession.value = false;
    }
  }

  async function send(): Promise<void> {
    const sessionId = selectedSessionId.value;
    if (!sessionId || !canSend.value) return;
    const prompt = runWorkspace.prompt.value.trim();
    const model = runWorkspace.modelChoice.value;
    const currentGeneration = selectionGeneration;
    // 同一输入和模型的网络重试复用键；换模型必须创建新的轮次请求键。
    if (!pendingTurn || pendingTurn.sessionId !== sessionId || pendingTurn.prompt !== prompt || pendingTurn.model !== model) {
      pendingTurn = { sessionId, prompt, model, id: crypto.randomUUID() };
    }
    const createdId = await runWorkspace.submit(sessionId, pendingTurn.id, model);
    if (currentGeneration !== selectionGeneration) return;
    if (createdId) {
      pendingTurn = null;
      await Promise.all([refreshTurns(), refreshSessions()]);
    } else {
      const message = runWorkspace.error.value;
      await refreshTurns();
      const latest = turns.value.at(-1);
      if (latest && activeStatuses.has(latest.status)) {
        await runWorkspace.selectRun(latest.id);
        pendingTurn = null;
      }
      sessionError.value = message;
    }
  }

  watch(runWorkspace.run, (detail: RunDetail | null) => {
    if (!detail || detail.session_id !== selectedSessionId.value) return;
    const turn = turns.value.find((item) => item.id === detail.id);
    if (turn) {
      turn.status = detail.status;
      turn.result = detail.result;
      turn.updated_at = detail.updated_at;
      turn.approval_status = detail.approval?.status ?? null;
      turn.model_provider = detail.model_provider;
      turn.model_name = detail.model_name;
      turn.prompt_version = detail.prompt_version;
    }
    if (activeStatuses.has(detail.status)) return;
    void refreshTurns();
    void refreshSessions();
  });

  watch([() => activeTurn.value?.id, runWorkspace.activeRunId], ([activeId, selectedRunId]) => {
    if (activeTurnPoll) clearInterval(activeTurnPoll);
    activeTurnPoll = null;
    // 用户回看旧轮时，后台继续查询最新轮状态，以便终态后解锁下一轮。
    if (activeId && activeId !== selectedRunId) {
      activeTurnPoll = setInterval(() => void refreshTurns(), 3000);
    }
  }, { immediate: true });

  function dispose(): void {
    if (activeTurnPoll) clearInterval(activeTurnPoll);
    activeTurnPoll = null;
    selectionGeneration += 1;
    listSequence += 1;
    turnsSequence += 1;
    runWorkspace.dispose();
  }

  return {
    runWorkspace,
    sessions,
    selectedSessionId,
    selectedSession,
    turns,
    nextSessionCursor,
    nextBeforeTurn,
    loadingSessions,
    loadingTurns,
    creatingSession,
    sessionError,
    activeTurn,
    canSend,
    initialize,
    refreshSessions,
    loadMoreSessions,
    refreshTurns,
    loadOlderTurns,
    selectSession,
    selectTurn,
    startSession,
    send,
    dispose,
  };
}
