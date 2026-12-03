<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import {
  ConfigurationApiError,
  createAgent,
  createAgentVersion,
  createPolicyVersion,
  createPrompt,
  createToolVersion,
  createWorkflowVersion,
  disableAgentVersion,
  getAgent,
  getGovernanceCatalog,
  listAgents,
  listConfigurationAudit,
  listPolicyVersions,
  listToolAdapters,
  listToolVersions,
  listWorkflowVersions,
  publishAgentVersion,
  replaceAgentGovernance,
  replaceAgentTools,
  transitionPolicyVersion,
  transitionToolVersion,
  transitionWorkflowVersion,
  type AgentDetail,
  type AgentVersion,
  type ConfigurationAuditEvent,
  type PolicyContract,
  type PolicyVersion,
  type ToolAdapter,
  type ToolVersion,
  type WorkflowContract,
  type WorkflowVersion,
} from "../api/configuration";
import { getRunModelOptions, type RunModelChoice, type RunModelOption } from "../api/runs";

const agents = ref<Awaited<ReturnType<typeof listAgents>>>([]);
const selectedAgentId = ref("");
const agent = ref<AgentDetail | null>(null);
const selectedVersionId = ref("");
const toolAdapters = ref<ToolAdapter[]>([]);
const toolVersions = ref<ToolVersion[]>([]);
const workflowCatalog = ref<WorkflowContract[]>([]);
const policyCatalog = ref<PolicyContract[]>([]);
const workflowVersions = ref<WorkflowVersion[]>([]);
const policyVersions = ref<PolicyVersion[]>([]);
const auditEvents = ref<ConfigurationAuditEvent[]>([]);
const modelOptions = ref<RunModelOption[]>([]);
const loading = ref(true);
const busy = ref(false);
const error = ref("");
const message = ref("");

const newAgent = ref({ slug: "", name: "" });
const promptKind = ref<"demo_rules" | "system">("demo_rules");
const promptContent = ref("");
const modelChoice = ref<RunModelChoice>("demo");
const promptVersionId = ref("");
const selectedToolIds = ref<string[]>([]);
const workflowVersionId = ref("");
const policyVersionId = ref("");
const newToolAdapter = ref("echo");
const newToolTimeout = ref(1);
const newWorkflowKey = ref("manufacturing_approval_v1");
const newPolicyKey = ref("manufacturing_standard_v1");

const selectedVersion = computed<AgentVersion | null>(() =>
  agent.value?.versions.find((item) => item.id === selectedVersionId.value) ?? null,
);
const compatiblePrompts = computed(() =>
  (agent.value?.prompts ?? []).filter((item) =>
    modelChoice.value === "demo" ? item.kind === "demo_rules" : item.kind === "system",
  ),
);
const publishedTools = computed(() => toolVersions.value.filter((item) => item.status === "published"));
const publishedWorkflows = computed(() => workflowVersions.value.filter((item) => item.status === "published"));
const publishedPolicies = computed(() => policyVersions.value.filter((item) => item.status === "published"));

function explain(cause: unknown): string {
  if (cause instanceof ConfigurationApiError) {
    if (cause.status === 409) return "服务端版本状态已经变化；已保留当前画面，请刷新后重试。";
    if (cause.status === 422) return "配置不符合服务端白名单合同，请检查选择。";
    return `配置请求失败（HTTP ${cause.status}）：${cause.detail}`;
  }
  return "无法连接配置服务，请确认 API 与数据库正在运行。";
}

function time(value: string): string {
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? value : parsed.toLocaleString("zh-CN", { hour12: false });
}

function statusLabel(status: string): string {
  return ({ draft: "草稿", published: "已发布", disabled: "已停用" } as Record<string, string>)[status] ?? status;
}

function auditLabel(item: ConfigurationAuditEvent): string {
  const action = ({ published: "发布", disabled: "停用", governance_bound: "治理绑定" } as Record<string, string>)[item.action];
  const entity = ({ workflow_version: "Workflow", policy_version: "Policy", agent_version: "Agent" } as Record<string, string>)[item.entity_type];
  return `${entity} ${action}`;
}

async function loadAgentDetail(): Promise<void> {
  if (!selectedAgentId.value) {
    agent.value = null;
    selectedVersionId.value = "";
    return;
  }
  agent.value = await getAgent(selectedAgentId.value);
  if (!agent.value.versions.some((item) => item.id === selectedVersionId.value)) {
    selectedVersionId.value = agent.value.versions[0]?.id ?? "";
  }
}

async function refreshAll(): Promise<void> {
  const [agentItems, adapters, tools, governance, workflows, policies, audit, models] = await Promise.all([
    listAgents(),
    listToolAdapters(),
    listToolVersions(),
    getGovernanceCatalog(),
    listWorkflowVersions(),
    listPolicyVersions(),
    listConfigurationAudit(),
    getRunModelOptions(),
  ]);
  agents.value = agentItems;
  toolAdapters.value = adapters;
  toolVersions.value = tools;
  workflowCatalog.value = governance.workflows;
  policyCatalog.value = governance.policies;
  workflowVersions.value = workflows;
  policyVersions.value = policies;
  auditEvents.value = audit;
  modelOptions.value = models.options;
  if (!agents.value.some((item) => item.id === selectedAgentId.value)) {
    selectedAgentId.value = agents.value[0]?.id ?? "";
  }
  await loadAgentDetail();
}

async function reload(): Promise<void> {
  loading.value = true;
  error.value = "";
  try {
    await refreshAll();
  } catch (cause) {
    error.value = explain(cause);
  } finally {
    loading.value = false;
  }
}

async function perform(label: string, action: () => Promise<unknown>): Promise<void> {
  if (busy.value) return;
  busy.value = true;
  error.value = "";
  message.value = "";
  try {
    await action();
    await refreshAll();
    message.value = `${label}完成，已重新读取服务端状态。`;
  } catch (cause) {
    error.value = explain(cause);
  } finally {
    busy.value = false;
  }
}

async function addAgent(): Promise<void> {
  await perform("Agent 创建", async () => {
    const created = await createAgent(newAgent.value.slug.trim(), newAgent.value.name.trim());
    selectedAgentId.value = created.id;
    newAgent.value = { slug: "", name: "" };
  });
}

async function addPrompt(): Promise<void> {
  if (!agent.value) return;
  await perform("Prompt 版本创建", async () => {
    await createPrompt(agent.value!.id, promptKind.value, promptKind.value === "demo_rules" ? "" : promptContent.value);
    promptContent.value = "";
  });
}

async function addAgentVersion(): Promise<void> {
  if (!agent.value || !promptVersionId.value) return;
  await perform("Agent 草稿创建", () => createAgentVersion(
    agent.value!.id, modelChoice.value, promptVersionId.value,
  ));
}

async function bindTools(): Promise<void> {
  if (!agent.value || !selectedVersion.value) return;
  await perform("Tool 绑定", () => replaceAgentTools(
    agent.value!.id, selectedVersion.value!.id, selectedToolIds.value,
  ));
}

async function bindGovernance(): Promise<void> {
  if (!agent.value || !selectedVersion.value) return;
  await perform("Workflow / Policy 绑定", () => replaceAgentGovernance(
    agent.value!.id,
    selectedVersion.value!.id,
    workflowVersionId.value,
    policyVersionId.value,
  ));
}

async function publishSelectedAgent(): Promise<void> {
  if (!agent.value || !selectedVersion.value) return;
  await perform("Agent 版本发布", () => publishAgentVersion(agent.value!.id, selectedVersion.value!.id));
}

async function disableSelectedAgent(): Promise<void> {
  if (!agent.value || !selectedVersion.value) return;
  await perform("Agent 版本停用", () => disableAgentVersion(agent.value!.id, selectedVersion.value!.id));
}

watch(selectedAgentId, () => { if (!loading.value) void perform("Agent 切换", loadAgentDetail); });
watch(modelChoice, () => { promptVersionId.value = compatiblePrompts.value[0]?.id ?? ""; });
watch(selectedVersion, (version) => {
  selectedToolIds.value = version?.tools.map((item) => item.id) ?? [];
  workflowVersionId.value = version?.governance?.workflow_version_id ?? publishedWorkflows.value[0]?.id ?? "";
  policyVersionId.value = version?.governance?.policy_version_id ?? publishedPolicies.value[0]?.id ?? "";
});
watch(compatiblePrompts, (items) => {
  if (!items.some((item) => item.id === promptVersionId.value)) promptVersionId.value = items[0]?.id ?? "";
});

onMounted(() => { void reload(); });
</script>

<template>
  <main class="configuration-room" aria-labelledby="configuration-title">
    <header class="room-heading">
      <div>
        <span class="room-index">03 / POLICY INTELLIGENCE ROOM</span>
        <h1 id="configuration-title">配置控制室<span>.</span></h1>
        <p>把 Agent、Prompt、Tool、Workflow 与 Policy 组合成可追溯版本。执行能力仍来自服务端编译合同。</p>
      </div>
      <div class="governance-signal" aria-label="治理状态">
        <i /><span>SERVER ENFORCED</span><strong>{{ agents.length }}</strong><small>AGENTS</small>
      </div>
    </header>

    <div class="command-strip">
      <span><i /> tenant scope active</span>
      <span>immutable releases</span>
      <span>compiled contracts only</span>
      <button type="button" :disabled="loading || busy" @click="reload">重新读取 <b>↗</b></button>
    </div>

    <p v-if="loading" class="room-state" role="status">正在同步配置轨道…</p>
    <p v-if="error" class="room-state error" role="alert">{{ error }}</p>
    <p v-if="message" class="room-state success" role="status">{{ message }}</p>

    <div v-if="!loading" class="room-grid">
      <aside class="agent-rail">
        <div class="surface-title"><span>01 / AGENT RAIL</span><h2>Agent 轨道</h2></div>
        <button
          v-for="item in agents" :key="item.id" type="button" class="agent-node"
          :class="{ active: item.id === selectedAgentId }" @click="selectedAgentId = item.id"
        >
          <i aria-hidden="true" /><span><strong>{{ item.name }}</strong><small>{{ item.slug }}</small></span>
          <b>{{ item.id.slice(0, 4) }}</b>
        </button>
        <p v-if="!agents.length" class="empty-copy">还没有 Agent。创建第一条配置轨道。</p>
        <form class="rail-form" @submit.prevent="addAgent">
          <label>标识<input v-model="newAgent.slug" required pattern="[a-z0-9](?:[a-z0-9]|-){0,61}[a-z0-9]" placeholder="production-agent" /></label>
          <label>名称<input v-model="newAgent.name" required maxlength="100" placeholder="生产分析 Agent" /></label>
          <button type="submit" :disabled="busy">+ 创建 Agent</button>
        </form>
      </aside>

      <section class="composer-stage">
        <div class="surface-title stage-title">
          <div><span>02 / VERSION COMPOSER</span><h2>{{ agent?.name ?? "选择 Agent" }}</h2></div>
          <span v-if="agent" class="agent-code">{{ agent.slug }} / {{ agent.id.slice(0, 8) }}</span>
        </div>

        <template v-if="agent">
          <div class="version-track" aria-label="Agent 版本">
            <button
              v-for="version in agent.versions" :key="version.id" type="button"
              :class="[version.status, { active: version.id === selectedVersionId }]"
              @click="selectedVersionId = version.id"
            ><span>V{{ version.revision }}</span><small>{{ statusLabel(version.status) }}</small></button>
            <span v-if="!agent.versions.length" class="empty-copy">尚无版本草稿</span>
          </div>

          <div class="compose-grid">
            <form class="compose-block" @submit.prevent="addPrompt">
              <div class="block-head"><span>PROMPT</span><strong>{{ agent.prompts.length }}</strong></div>
              <label>类型<select v-model="promptKind"><option value="demo_rules">规则演示</option><option value="system">外部模型系统指令</option></select></label>
              <label v-if="promptKind === 'system'">正文<textarea v-model="promptContent" required maxlength="6000" rows="4" placeholder="写入可审阅的系统指令…" /></label>
              <p v-else>规则模型的 Prompt 正文固定为空，行为由确定性代码实现。</p>
              <button type="submit" :disabled="busy">创建 Prompt 版本</button>
            </form>

            <form class="compose-block" @submit.prevent="addAgentVersion">
              <div class="block-head"><span>AGENT DRAFT</span><strong>+</strong></div>
              <label>模型<select v-model="modelChoice"><option v-for="item in modelOptions" :key="item.id" :value="item.id">{{ item.label }}</option></select></label>
              <label>Prompt<select v-model="promptVersionId" required><option v-for="item in compatiblePrompts" :key="item.id" :value="item.id">R{{ item.revision }} · {{ item.kind }}</option></select></label>
              <p>新草稿自动固定当前租户最新的已发布 Tool、Workflow 与 Policy。</p>
              <button type="submit" :disabled="busy || !promptVersionId">创建 Agent 草稿</button>
            </form>
          </div>

          <section v-if="selectedVersion" class="binding-plane">
            <div class="binding-head">
              <div><span>RELEASE BINDING</span><h3>V{{ selectedVersion.revision }} · {{ selectedVersion.model_name }}</h3></div>
              <span class="status-badge" :class="selectedVersion.status">{{ statusLabel(selectedVersion.status) }}</span>
            </div>
            <div class="binding-columns">
              <fieldset :disabled="selectedVersion.status !== 'draft' || busy">
                <legend>固定 Tool 集</legend>
                <label v-for="item in publishedTools" :key="item.id" class="check-row">
                  <input v-model="selectedToolIds" type="checkbox" :value="item.id" />
                  <span><strong>{{ item.adapter_key }}</strong><small>R{{ item.revision }} · {{ item.timeout_seconds }}s</small></span>
                </label>
                <button type="button" :disabled="!selectedToolIds.length" @click="bindTools">保存 Tool 绑定</button>
              </fieldset>
              <fieldset :disabled="selectedVersion.status !== 'draft' || busy">
                <legend>固定治理合同</legend>
                <label>Workflow<select v-model="workflowVersionId"><option v-for="item in publishedWorkflows" :key="item.id" :value="item.id">R{{ item.revision }} · {{ item.name }}</option></select></label>
                <label>Policy<select v-model="policyVersionId"><option v-for="item in publishedPolicies" :key="item.id" :value="item.id">R{{ item.revision }} · {{ item.name }}</option></select></label>
                <button type="button" :disabled="!workflowVersionId || !policyVersionId" @click="bindGovernance">保存治理绑定</button>
              </fieldset>
            </div>
            <div class="release-actions">
              <p>发布后内容与绑定不可改写；停用只阻止新 Run，旧 Run 仍按固定版本恢复。</p>
              <button v-if="selectedVersion.status === 'draft'" type="button" class="publish" :disabled="busy" @click="publishSelectedAgent">发布 V{{ selectedVersion.revision }}</button>
              <button v-else-if="selectedVersion.status === 'published'" type="button" class="disable" :disabled="busy" @click="disableSelectedAgent">停用版本</button>
            </div>
          </section>
        </template>
        <p v-else class="empty-stage">选择或创建 Agent，开始组合可发布版本。</p>
      </section>
    </div>

    <section v-if="!loading" class="runtime-library">
      <div class="surface-title"><span>03 / RUNTIME LIBRARY</span><h2>编译合同库</h2></div>
      <div class="library-grid">
        <article class="library-column">
          <header><div><span>TOOL</span><strong>{{ toolVersions.length }}</strong></div><p>只读适配器与超时边界</p></header>
          <form class="inline-create" @submit.prevent="perform('Tool 版本创建', () => createToolVersion(newToolAdapter, newToolTimeout))">
            <select v-model="newToolAdapter"><option v-for="item in toolAdapters" :key="item.adapter_key" :value="item.adapter_key">{{ item.adapter_key }}</option></select>
            <input v-model.number="newToolTimeout" type="number" min="0.1" max="10" step="0.1" aria-label="Tool 超时秒数" />
            <button :disabled="busy">新版本</button>
          </form>
          <div v-for="item in toolVersions" :key="item.id" class="library-row">
            <div><strong>{{ item.adapter_key }}</strong><small>R{{ item.revision }} · {{ item.timeout_seconds }}s</small></div>
            <span :class="item.status">{{ statusLabel(item.status) }}</span>
            <button v-if="item.status === 'draft'" :disabled="busy" @click="perform('Tool 发布', () => transitionToolVersion(item.id, 'publish'))">发布</button>
            <button v-else-if="item.status === 'published'" :disabled="busy" @click="perform('Tool 停用', () => transitionToolVersion(item.id, 'disable'))">停用</button>
          </div>
        </article>

        <article class="library-column">
          <header><div><span>WORKFLOW</span><strong>{{ workflowVersions.length }}</strong></div><p>LangGraph 审批与 Checkpoint</p></header>
          <form class="inline-create" @submit.prevent="perform('Workflow 版本创建', () => createWorkflowVersion(newWorkflowKey))">
            <select v-model="newWorkflowKey"><option v-for="item in workflowCatalog" :key="item.adapter_key" :value="item.adapter_key">{{ item.name }}</option></select><button :disabled="busy">新版本</button>
          </form>
          <div v-for="item in workflowVersions" :key="item.id" class="library-row">
            <div><strong>{{ item.name }}</strong><small>R{{ item.revision }} · {{ item.adapter_key }}</small></div>
            <span :class="item.status">{{ statusLabel(item.status) }}</span>
            <button v-if="item.status === 'draft'" :disabled="busy" @click="perform('Workflow 发布', () => transitionWorkflowVersion(item.id, 'publish'))">发布</button>
            <button v-else-if="item.status === 'published'" :disabled="busy" @click="perform('Workflow 停用', () => transitionWorkflowVersion(item.id, 'disable'))">停用</button>
          </div>
        </article>

        <article class="library-column">
          <header><div><span>POLICY</span><strong>{{ policyVersions.length }}</strong></div><p>审批触发与决定角色</p></header>
          <form class="inline-create" @submit.prevent="perform('Policy 版本创建', () => createPolicyVersion(newPolicyKey))">
            <select v-model="newPolicyKey"><option v-for="item in policyCatalog" :key="item.policy_key" :value="item.policy_key">{{ item.name }}</option></select><button :disabled="busy">新版本</button>
          </form>
          <div v-for="item in policyVersions" :key="item.id" class="library-row">
            <div><strong>{{ item.name }}</strong><small>R{{ item.revision }} · {{ item.policy_key }}</small></div>
            <span :class="item.status">{{ statusLabel(item.status) }}</span>
            <button v-if="item.status === 'draft'" :disabled="busy" @click="perform('Policy 发布', () => transitionPolicyVersion(item.id, 'publish'))">发布</button>
            <button v-else-if="item.status === 'published'" :disabled="busy" @click="perform('Policy 停用', () => transitionPolicyVersion(item.id, 'disable'))">停用</button>
          </div>
        </article>
      </div>
    </section>

    <section v-if="!loading" class="audit-horizon">
      <div class="surface-title"><span>04 / CONFIGURATION AUDIT</span><h2>发布轨迹</h2></div>
      <div v-if="auditEvents.length" class="audit-track">
        <article v-for="item in auditEvents" :key="item.id">
          <i /><time :datetime="item.created_at">{{ time(item.created_at) }}</time>
          <strong>{{ auditLabel(item) }}</strong><code>{{ item.entity_id.slice(0, 8) }}</code>
          <small>{{ item.actor }}</small>
        </article>
      </div>
      <p v-else class="empty-copy">尚无人工配置发布记录。自动创建的 revision 0 不冒充人工审计。</p>
    </section>
  </main>
</template>

<style scoped>
.configuration-room { --mint:#b8e3cc; --line:rgba(190,225,211,.15); --strong:rgba(190,225,211,.3); width:min(100% - 72px,1400px); margin:0 auto; flex:1; padding:56px 0 88px; color:#e8efeb; }
.room-heading { display:flex; justify-content:space-between; gap:48px; align-items:flex-end; padding-bottom:44px; }
.room-index,.surface-title span,.command-strip,.block-head,.library-column header span { color:#8eb8a6; font-size:.64rem; letter-spacing:.14em; }
.room-heading h1 { margin:15px 0 18px; font:600 clamp(3.8rem,6vw,6.5rem)/.9 "Barlow Condensed","PingFang SC",sans-serif; letter-spacing:-.035em; }
.room-heading h1 span { color:var(--mint); }
.room-heading p { max-width:670px; margin:0; color:#91a9a2; font-size:.78rem; line-height:1.85; }
.governance-signal { position:relative; min-width:190px; display:grid; grid-template-columns:1fr auto; align-items:end; gap:2px 16px; padding:22px 0 0 28px; border-left:1px solid var(--strong); }
.governance-signal i { position:absolute; left:-4px; top:0; width:7px; height:7px; border-radius:50%; background:#a7dfbc; box-shadow:0 0 16px #77b995; }
.governance-signal span,.governance-signal small { color:#83a99a; font-size:.58rem; letter-spacing:.11em; }
.governance-signal strong { grid-row:1/3; grid-column:2; font:600 3.4rem/1 "Barlow Condensed",sans-serif; color:#cae9d6; }
.command-strip { display:flex; align-items:center; gap:28px; min-height:48px; padding:0 14px; border:1px solid var(--line); background:rgba(12,29,27,.44); color:#84a49a; }
.command-strip span:first-child { color:#b9dcc9; }
.command-strip i { display:inline-block; width:6px; height:6px; margin-right:8px; border-radius:50%; background:#9bd9b3; }
.command-strip button { margin-left:auto; padding:7px 9px; border:0; color:#cbe7d5; background:transparent; }
.command-strip b { color:var(--mint); }
.room-state { margin:18px 0 0; padding:12px 14px; border-left:2px solid #91bca8; background:rgba(125,177,151,.07); color:#aac5b8; font-size:.7rem; }
.room-state.error { border-color:#d78f79; color:#e4ac9b; }.room-state.success { border-color:#9fd8b6; color:#bce3cb; }
.room-grid { display:grid; grid-template-columns:260px minmax(0,1fr); gap:40px; padding-top:48px; }
.agent-rail { min-width:0; border-right:1px solid var(--line); padding-right:24px; }
.surface-title { display:flex; align-items:flex-end; justify-content:space-between; gap:16px; margin-bottom:25px; }
.surface-title h2 { margin:7px 0 0; font:600 2rem/1 "Barlow Condensed","PingFang SC",sans-serif; }
.agent-node { width:100%; display:grid; grid-template-columns:10px minmax(0,1fr) auto; gap:12px; align-items:center; padding:15px 8px; border:0; border-bottom:1px solid var(--line); color:#90aaa0; background:transparent; text-align:left; }
.agent-node i { width:5px; height:5px; border-radius:50%; background:#4e6e63; }.agent-node span { display:flex; min-width:0; flex-direction:column; gap:4px; }
.agent-node strong { overflow:hidden; text-overflow:ellipsis; color:#bed3c8; font-size:.72rem; }.agent-node small { overflow:hidden; text-overflow:ellipsis; color:#688b7e; font-size:.58rem; }
.agent-node b { color:#56786b; font-size:.58rem; }.agent-node:hover,.agent-node.active { background:linear-gradient(90deg,rgba(144,211,174,.1),transparent); }
.agent-node.active i { background:#a8e0bd; box-shadow:0 0 12px rgba(168,224,189,.5); }.agent-node.active strong { color:#e4f1e9; }.agent-node.active b { color:#a6d5bb; }
.rail-form,.compose-block,.inline-create { display:flex; flex-direction:column; gap:12px; }.rail-form { margin-top:28px; }
label { display:flex; flex-direction:column; gap:7px; color:#86a399; font-size:.62rem; }
input,select,textarea { width:100%; min-width:0; color:#d9e9df; background:#0c1b1a; border:1px solid var(--line); padding:10px 11px; font:inherit; font-size:.68rem; }
textarea { resize:vertical; line-height:1.6; }
button { transition:background .18s ease,border-color .18s ease,color .18s ease; }
.rail-form button,.compose-block button,fieldset button,.inline-create button { padding:10px 12px; color:#bfe2cf; border:1px solid var(--strong); background:rgba(132,190,160,.08); font-size:.65rem; }
.rail-form button:hover:not(:disabled),.compose-block button:hover:not(:disabled),fieldset button:hover:not(:disabled),.inline-create button:hover:not(:disabled) { background:rgba(150,210,179,.16); }
.stage-title { padding-bottom:20px; border-bottom:1px solid var(--line); }.agent-code { color:#6f9184!important; letter-spacing:.05em!important; }
.version-track { display:flex; gap:0; overflow-x:auto; padding:24px 0 32px; }
.version-track button { min-width:88px; padding:12px 18px; border:0; border-bottom:1px solid var(--strong); color:#739187; background:transparent; }
.version-track button span,.version-track button small { display:block; }.version-track button span { font:600 1.25rem "Barlow Condensed",sans-serif; }.version-track button small { margin-top:3px; font-size:.56rem; }
.version-track button.active { color:#d8eee1; border-bottom-color:#b6e3ca; background:linear-gradient(0deg,rgba(156,217,183,.12),transparent); }
.version-track button.published span { color:#a7dabb; }.version-track button.disabled { opacity:.55; }
.compose-grid { display:grid; grid-template-columns:1fr 1fr; gap:18px; }.compose-block { min-height:220px; padding:20px; border:1px solid var(--line); background:rgba(11,29,27,.36); }
.compose-block p { margin:0; color:#789489; font-size:.63rem; line-height:1.7; }.block-head { display:flex; justify-content:space-between; color:#91b9a7; }.block-head strong { font:500 1.2rem "Barlow Condensed",sans-serif; }
.binding-plane { margin-top:18px; padding:24px; border:1px solid var(--strong); background:linear-gradient(135deg,rgba(18,48,42,.48),rgba(10,27,26,.3)); }
.binding-head,.release-actions { display:flex; align-items:center; justify-content:space-between; gap:24px; }.binding-head span:first-child { color:#86ad9b; font-size:.61rem; letter-spacing:.13em; }.binding-head h3 { margin:7px 0 0; font:600 1.65rem "Barlow Condensed",sans-serif; }
.status-badge,.library-row>span { padding:5px 8px; border:1px solid var(--line); color:#92aca2; font-size:.57rem; }.status-badge.published,.library-row>span.published { color:#b9e3ca; border-color:rgba(155,218,181,.3); }.status-badge.disabled,.library-row>span.disabled { color:#d3a593; }
.binding-columns { display:grid; grid-template-columns:1fr 1fr; gap:20px; margin-top:24px; }
fieldset { min-width:0; display:flex; flex-direction:column; gap:12px; padding:18px; border:1px solid var(--line); }fieldset:disabled { opacity:.58; }legend { color:#9ac4b0; padding:0 7px; font-size:.62rem; }
.check-row { flex-direction:row; align-items:center; }.check-row input { width:15px; height:15px; accent-color:#9cd4b6; }.check-row span { display:flex; min-width:0; flex-direction:column; gap:3px; }.check-row strong { color:#c4d9ce; font-size:.65rem; }.check-row small { color:#759589; font-size:.56rem; }
.release-actions { margin-top:24px; padding-top:18px; border-top:1px solid var(--line); }.release-actions p { max-width:580px; margin:0; color:#819c92; font-size:.61rem; line-height:1.7; }
.release-actions button { flex:none; padding:10px 16px; border:1px solid var(--strong); background:transparent; color:#bedfcd; }.release-actions .publish { color:#14271f; background:#b5dfc8; }.release-actions .disable { color:#dfaf9d; border-color:rgba(218,149,126,.3); }
.runtime-library,.audit-horizon { margin-top:64px; padding-top:36px; border-top:1px solid var(--line); }
.library-grid { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:18px; }.library-column { min-width:0; padding:20px; border:1px solid var(--line); background:rgba(10,26,25,.32); }
.library-column header { min-height:62px; }.library-column header div { display:flex; justify-content:space-between; }.library-column header strong { font:600 2rem/1 "Barlow Condensed",sans-serif; color:#cde7d8; }.library-column header p { margin:7px 0 0; color:#708f83; font-size:.6rem; }
.inline-create { flex-direction:row; margin:15px 0 18px; }.inline-create input { max-width:72px; }.inline-create button { flex:none; }.library-column:nth-child(n+2) .inline-create select { min-width:0; }
.library-row { display:grid; grid-template-columns:minmax(0,1fr) auto auto; gap:9px; align-items:center; padding:12px 0; border-top:1px solid var(--line); }.library-row div { min-width:0; }.library-row strong,.library-row small { display:block; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }.library-row strong { color:#bdd3c7; font-size:.63rem; }.library-row small { margin-top:4px; color:#648579; font-size:.53rem; }.library-row button { padding:5px 7px; color:#a9cbb8; border:0; background:transparent; font-size:.56rem; }
.audit-track { display:grid; grid-template-columns:repeat(5,minmax(180px,1fr)); overflow-x:auto; padding-top:10px; }.audit-track article { position:relative; display:flex; flex-direction:column; gap:6px; padding:24px 18px 12px 0; border-top:1px solid var(--strong); }.audit-track i { position:absolute; top:-4px; left:0; width:7px; height:7px; border-radius:50%; background:#a8dcbc; }.audit-track time,.audit-track small { color:#6f9184; font-size:.54rem; }.audit-track strong { color:#c5dbce; font-size:.65rem; }.audit-track code { color:#8caf9f; font-size:.58rem; }
.empty-copy,.empty-stage { color:#708d82; font-size:.65rem; line-height:1.7; }.empty-stage { padding:70px 0; text-align:center; }
button:disabled { opacity:.45; cursor:not-allowed; }
@media(max-width:1050px){.room-grid { grid-template-columns:220px minmax(0,1fr); gap:28px; }.library-grid { grid-template-columns:1fr; }.library-column { display:grid; grid-template-columns:200px minmax(0,1fr); gap:0 20px; }.library-column header { grid-row:1/3; }.library-row { grid-column:2; }}
@media(max-width:780px){.configuration-room { width:min(100% - 32px,1400px); padding-top:38px; }.room-heading { align-items:flex-start; flex-direction:column; gap:28px; }.room-heading h1 { font-size:3.7rem; }.governance-signal { align-self:flex-end; }.command-strip { overflow-x:auto; }.command-strip span { white-space:nowrap; }.room-grid { grid-template-columns:1fr; }.agent-rail { border-right:0; border-bottom:1px solid var(--line); padding:0 0 30px; }.compose-grid,.binding-columns { grid-template-columns:1fr; }.library-column { display:block; }.library-row { grid-column:auto; }.release-actions { align-items:flex-start; flex-direction:column; }.audit-track { grid-template-columns:repeat(5,210px); }}
@media(max-width:480px){.configuration-room { width:min(100% - 24px,1400px); }.room-heading h1 { font-size:3.1rem; }.governance-signal { align-self:stretch; }.command-strip { margin-inline:-12px; }.compose-block,.binding-plane,.library-column { padding:16px; }.inline-create { flex-wrap:wrap; }.inline-create select { flex:1 1 170px; }.inline-create button { flex:1; }.binding-head { align-items:flex-start; }.agent-code { display:none; }}
</style>
