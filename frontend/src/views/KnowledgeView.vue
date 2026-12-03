<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from "vue";
import {
  createEquipmentAsset, createKnowledgeDocument, getKnowledgeDocument, KnowledgeApiError,
  listEquipmentAssets, listKnowledgeChunks, listKnowledgeDocuments, listManufacturingLines,
  publishEquipmentDocument, retryKnowledgeVersion, searchKnowledge, uploadKnowledgeVersion,
  type EquipmentAsset, type EquipmentDocumentCategory, type KnowledgeDocumentKind,
  type KnowledgeChunk, type KnowledgeDocumentDetail, type KnowledgeDocumentSummary,
  type KnowledgeSearchHit, type KnowledgeVersion, type ManufacturingLineOption,
} from "../api/knowledge";
import {
  commandTutorial, createTutorial, listTutorials, retireTutorial,
  type TutorialCommandResult, type TutorialStepInput,
  type TutorialSummary,
} from "../api/tutorials";

const props = defineProps<{ canManage: boolean; canAdmin?: boolean }>();
const documents = ref<KnowledgeDocumentSummary[]>([]);
const assets = ref<EquipmentAsset[]>([]);
const lines = ref<ManufacturingLineOption[]>([]);
const tutorials = ref<TutorialSummary[]>([]);
const selected = ref<KnowledgeDocumentDetail | null>(null);
const chunks = ref<KnowledgeChunk[]>([]);
const searchQuery = ref("");
const searchResults = ref<KnowledgeSearchHit[]>([]);
const hasSearched = ref(false);
const title = ref("");
const documentKind = ref<KnowledgeDocumentKind>("general");
const equipmentAssetId = ref("");
const equipmentCategory = ref<EquipmentDocumentCategory>("manual");
const languageCode = ref("zh-CN");
const businessVersion = ref("1.0");
const effectiveFrom = ref(new Date().toISOString().slice(0, 10));
const effectiveTo = ref("");
const assetForm = ref({
  line_id: "", asset_code: "", name: "", manufacturer: "", model: "", equipment_type: "",
});
interface TutorialDraftStep extends Omit<TutorialStepInput, "required_ppe"> {
  required_ppe_text: string;
}
const tutorialTitle = ref("");
const tutorialQuestion = ref("");
const tutorialDraft = ref<TutorialDraftStep[]>([]);
const tutorialInteractionId = `lesson-${Date.now().toString(36)}`;
const tutorialResult = ref<TutorialCommandResult | null>(null);
const file = ref<File | null>(null);
const loading = ref(false);
const mutating = ref(false);
const error = ref("");
let controller: AbortController | null = null;

const selectedVersion = computed(() => selected.value?.versions[0] ?? null);
const tutorialDraftValid = computed(() => tutorialDraft.value.length > 0 && tutorialDraft.value.every((step) => (
  step.title.trim() && (step.risk_level !== "high" && step.risk_level !== "critical" || (
    step.required_ppe_text.split(",").some((item) => item.trim())
    && step.requires_shutdown && step.requires_loto && Boolean(step.confirmation_prompt?.trim())
  ))
)));
const statusLabel: Record<string, string> = {
  queued: "等待解析", parsing: "正在解析", completed: "解析完成", failed: "解析失败",
};
const validityLabel: Record<string, string> = {
  draft: "草稿未批准", future: "等待生效", effective: "当前有效", expired: "已过期", retired: "已退役",
};
const categoryLabel: Record<EquipmentDocumentCategory, string> = {
  manual: "设备手册", sop: "标准作业", inspection: "点检规程", troubleshooting: "故障排查",
  training: "培训材料", safety: "安全规程",
};

function describe(cause: unknown): string {
  if (cause instanceof KnowledgeApiError) {
    if (cause.status === 413) return "文件超过 20 MiB。";
    if (cause.status === 415) return "文件类型不受支持。";
    if (cause.status === 409) return "版本状态已经变化，请刷新。";
    return `知识服务请求失败（HTTP ${cause.status}）。`;
  }
  return "无法连接知识服务，请稍后重试。";
}

async function refresh(selectId?: string): Promise<void> {
  controller?.abort();
  const current = new AbortController();
  controller = current;
  loading.value = true;
  error.value = "";
  try {
    const [documentRows, tutorialRows] = await Promise.all([
      listKnowledgeDocuments(current.signal), listTutorials(current.signal),
    ]);
    let assetRows: EquipmentAsset[] = [];
    let lineRows: ManufacturingLineOption[] = [];
    if (props.canAdmin) {
      [assetRows, lineRows] = await Promise.all([
        listEquipmentAssets(current.signal), listManufacturingLines(current.signal),
      ]);
    }
    documents.value = documentRows;
    tutorials.value = tutorialRows;
    assets.value = assetRows;
    lines.value = lineRows;
    if (!equipmentAssetId.value && assets.value.length) equipmentAssetId.value = assets.value[0].id;
    if (!assetForm.value.line_id && lines.value.length) assetForm.value.line_id = lines.value[0].id;
    const target = selectId ?? selected.value?.id ?? documents.value[0]?.id;
    selected.value = target ? await getKnowledgeDocument(target, current.signal) : null;
    chunks.value = [];
    const version = selected.value?.versions[0];
    if (version?.status === "completed") chunks.value = await listKnowledgeChunks(selected.value!.id, version.id);
  } catch (cause) {
    if (!current.signal.aborted) error.value = describe(cause);
  } finally {
    if (controller === current) loading.value = false;
  }
}

function prepareTutorial(): void {
  if (!selected.value || !selectedVersion.value || !chunks.value.length) return;
  tutorialTitle.value = `${selected.value.asset_code ?? selected.value.title} 操作学习`;
  tutorialQuestion.value = "如何按规程操作";
  tutorialDraft.value = chunks.value.map((chunk, index) => ({
    title: `步骤 ${index + 1}`,
    chunk_ordinal: chunk.ordinal,
    risk_level: "low",
    required_ppe_text: "",
    requires_shutdown: false,
    requires_loto: false,
    confirmation_prompt: null,
  }));
}

async function saveTutorial(): Promise<void> {
  if (!selected.value || !selectedVersion.value || !tutorialDraftValid.value || mutating.value) return;
  mutating.value = true; error.value = "";
  try {
    await createTutorial({
      document_id: selected.value.id,
      document_version_id: selectedVersion.value.id,
      title: tutorialTitle.value.trim(),
      trigger_question: tutorialQuestion.value.trim(),
      steps: tutorialDraft.value.map((step) => ({
        title: step.title.trim(), chunk_ordinal: step.chunk_ordinal,
        risk_level: step.risk_level,
        required_ppe: step.required_ppe_text.split(",").map((item) => item.trim()).filter(Boolean),
        requires_shutdown: step.requires_shutdown, requires_loto: step.requires_loto,
        confirmation_prompt: step.confirmation_prompt?.trim() || null,
      })),
    });
    tutorialDraft.value = [];
    await refresh(selected.value.id);
  } catch (cause) { error.value = describe(cause); }
  finally { mutating.value = false; }
}

async function runTutorialCommand(command: string): Promise<void> {
  if (mutating.value) return;
  mutating.value = true; error.value = "";
  try { tutorialResult.value = await commandTutorial(tutorialInteractionId, command); }
  catch (cause) { error.value = describe(cause); }
  finally { mutating.value = false; }
}

async function startTutorial(item: TutorialSummary): Promise<void> {
  if (!item.asset_code) return;
  await runTutorialCommand(`设备教程 ${item.asset_code} ${item.trigger_question}`);
}

async function retire(item: TutorialSummary): Promise<void> {
  if (mutating.value) return;
  mutating.value = true; error.value = "";
  try { await retireTutorial(item.id); await refresh(selected.value?.id); }
  catch (cause) { error.value = describe(cause); }
  finally { mutating.value = false; }
}

async function choose(item: KnowledgeDocumentSummary): Promise<void> { await refresh(item.id); }

async function create(): Promise<void> {
  if (!title.value.trim() || mutating.value) return;
  if (documentKind.value === "equipment" && !equipmentAssetId.value) return;
  mutating.value = true; error.value = "";
  try {
    const created = await createKnowledgeDocument({
      title: title.value.trim(),
      document_kind: documentKind.value,
      ...(documentKind.value === "equipment" ? { equipment: {
        asset_id: equipmentAssetId.value,
        category: equipmentCategory.value,
        language_code: languageCode.value,
        business_version: businessVersion.value.trim(),
        effective_from: effectiveFrom.value,
        effective_to: effectiveTo.value || null,
      } } : {}),
    });
    title.value = "";
    await refresh(created.id);
  } catch (cause) { error.value = describe(cause); }
  finally { mutating.value = false; }
}

async function createAsset(): Promise<void> {
  if (mutating.value || !Object.values(assetForm.value).every((value) => value.trim())) return;
  mutating.value = true; error.value = "";
  try {
    const created = await createEquipmentAsset(assetForm.value);
    equipmentAssetId.value = created.id;
    assetForm.value = { line_id: lines.value[0]?.id ?? "", asset_code: "", name: "", manufacturer: "", model: "", equipment_type: "" };
    await refresh();
  } catch (cause) { error.value = describe(cause); }
  finally { mutating.value = false; }
}

async function publishSelected(): Promise<void> {
  if (!selected.value || mutating.value) return;
  mutating.value = true; error.value = "";
  try { await publishEquipmentDocument(selected.value.id); await refresh(selected.value.id); }
  catch (cause) { error.value = describe(cause); }
  finally { mutating.value = false; }
}

function selectFile(event: Event): void {
  file.value = (event.target as HTMLInputElement).files?.[0] ?? null;
}

async function upload(): Promise<void> {
  if (!selected.value || !file.value || mutating.value) return;
  mutating.value = true; error.value = "";
  try {
    await uploadKnowledgeVersion(selected.value.id, file.value);
    file.value = null;
    await refresh(selected.value.id);
  } catch (cause) { error.value = describe(cause); }
  finally { mutating.value = false; }
}

async function retry(version: KnowledgeVersion): Promise<void> {
  if (!selected.value || mutating.value) return;
  mutating.value = true; error.value = "";
  try { await retryKnowledgeVersion(selected.value.id, version.id); await refresh(selected.value.id); }
  catch (cause) { error.value = describe(cause); }
  finally { mutating.value = false; }
}

async function search(): Promise<void> {
  const query = searchQuery.value.trim();
  if (query.length < 2 || loading.value) return;
  controller?.abort();
  const current = new AbortController();
  controller = current;
  loading.value = true; error.value = ""; hasSearched.value = false; searchResults.value = [];
  try { searchResults.value = await searchKnowledge(query, current.signal); hasSearched.value = true; }
  catch (cause) { if (!current.signal.aborted) error.value = describe(cause); }
  finally { if (controller === current) loading.value = false; }
}

onMounted(() => void refresh());
onUnmounted(() => controller?.abort());
</script>

<template>
  <main class="knowledge-page">
    <header class="knowledge-heading">
      <div><span>04 / KNOWLEDGE RETRIEVAL</span><h1>知识文档<span>.</span></h1><p>原件、不可变版本、解析片段与引用检索均按当前租户隔离。</p></div>
      <button type="button" :disabled="loading" @click="refresh()">刷新状态 ↗</button>
    </header>
    <p v-if="error" class="knowledge-error" role="alert">{{ error }}</p>
    <section class="knowledge-search" aria-labelledby="knowledge-search-title">
      <div><span>LEXICAL RETRIEVAL / M7.4</span><h2 id="knowledge-search-title">检索可核对的原文证据</h2><p>当前是确定性词法基线，不做语义猜测；没有匹配片段时返回空结果。</p></div>
      <form @submit.prevent="search"><label>查询内容<input v-model="searchQuery" minlength="2" maxlength="200" placeholder="例如：安全停机步骤" /></label><button type="submit" :disabled="searchQuery.trim().length < 2 || loading">检索证据</button></form>
      <p v-if="hasSearched && !loading && !searchResults.length" class="search-empty">没有找到匹配证据，本次不会生成推测答案。</p>
      <div v-if="searchResults.length" class="search-results">
        <article v-for="hit in searchResults" :key="`${hit.version_id}:${hit.chunk_ordinal}`">
          <span>{{ hit.citation_id }} / SCORE {{ hit.score }}</span><h3>{{ hit.document_title }} · V{{ hit.version_number }} · 片段 {{ hit.chunk_ordinal + 1 }}</h3><p>{{ hit.content }}</p><small>{{ hit.original_filename }} · {{ hit.char_start }}–{{ hit.char_end }} · {{ hit.content_sha256.slice(0, 12) }}</small>
        </article>
      </div>
    </section>
    <section v-if="props.canAdmin" class="asset-create" aria-labelledby="asset-create-title">
      <div><span>ASSET SCOPE / ADMIN</span><h2 id="asset-create-title">登记设备资产</h2><p>资产必须绑定已有制造产线，后续文档沿用该产线授权。</p></div>
      <div class="asset-fields">
        <label>产线<select v-model="assetForm.line_id"><option v-for="line in lines" :key="line.id" :value="line.id">{{ line.factory_code }} / {{ line.code }} · {{ line.name }}</option></select></label>
        <label>资产编码<input v-model="assetForm.asset_code" maxlength="64" placeholder="CNC-A-01" /></label>
        <label>设备名称<input v-model="assetForm.name" maxlength="100" placeholder="A 线一号机床" /></label>
        <label>厂商<input v-model="assetForm.manufacturer" maxlength="100" placeholder="Forge Machines" /></label>
        <label>型号<input v-model="assetForm.model" maxlength="100" placeholder="FM-1000" /></label>
        <label>设备类型<input v-model="assetForm.equipment_type" maxlength="100" placeholder="CNC" /></label>
      </div>
      <button type="button" :disabled="mutating || !Object.values(assetForm).every((value) => value.trim())" @click="createAsset">登记资产</button>
    </section>
    <section v-if="canManage" class="knowledge-create">
      <label>知识类型<select v-model="documentKind"><option value="general">普通知识</option><option v-if="props.canAdmin" value="equipment">设备知识</option></select></label>
      <label>新文档名称<input v-model="title" maxlength="200" placeholder="例如：A 产线安全操作规程" /></label>
      <template v-if="documentKind === 'equipment'">
        <label>设备资产<select v-model="equipmentAssetId"><option v-for="asset in assets" :key="asset.id" :value="asset.id">{{ asset.asset_code }} · {{ asset.manufacturer }} {{ asset.model }} / {{ asset.line_code }}</option></select></label>
        <label>文档类别<select v-model="equipmentCategory"><option v-for="(label, value) in categoryLabel" :key="value" :value="value">{{ label }}</option></select></label>
        <label>语言<input v-model="languageCode" pattern="[a-z]{2}(-[A-Z]{2})?" maxlength="5" /></label>
        <label>业务版本<input v-model="businessVersion" maxlength="50" /></label>
        <label>生效日期<input v-model="effectiveFrom" type="date" /></label>
        <label>失效日期（可选）<input v-model="effectiveTo" type="date" :min="effectiveFrom" /></label>
      </template>
      <button type="button" :disabled="!title.trim() || mutating || (documentKind === 'equipment' && (!equipmentAssetId || !businessVersion.trim()))" @click="create">建立文档</button>
    </section>
    <section class="tutorial-learning" aria-labelledby="tutorial-learning-title">
      <div class="tutorial-heading"><div><span>GUIDED LEARNING / M10</span><h2 id="tutorial-learning-title">设备操机教程</h2><p>步骤固定引用已批准文档；学习记录不代表取得操作资质，也不会控制设备。</p></div><strong>{{ tutorials.length }} TUTORIALS</strong></div>
      <div v-if="tutorials.length" class="tutorial-cards">
        <article v-for="item in tutorials" :key="item.id">
          <span>{{ item.asset_code }} / {{ item.line_code }} / {{ item.status }}</span>
          <h3>{{ item.title }}</h3><p>{{ item.trigger_question }}</p>
          <small>{{ item.document_title }} · V{{ item.version_number }} · {{ item.step_count }} 步<span v-if="item.has_high_risk"> · 含高风险门槛</span></small>
          <div><button type="button" :disabled="mutating || item.status !== 'published'" @click="startTutorial(item)">开始教程</button><button v-if="props.canAdmin && item.status === 'published'" type="button" class="danger-action" :disabled="mutating" @click="retire(item)">退役</button></div>
        </article>
      </div>
      <p v-else class="search-empty">当前授权范围内没有可用教程。</p>
      <article v-if="tutorialResult" class="tutorial-console" :class="{ blocked: tutorialResult.blocked }">
        <span>{{ tutorialResult.status.toUpperCase() }} / {{ tutorialResult.action }}</span>
        <pre>{{ tutorialResult.answer }}</pre>
        <div v-if="tutorialResult.status === 'active'" class="tutorial-actions">
          <button type="button" :disabled="mutating" @click="runTutorialCommand('返回上一步')">返回上一步</button>
          <button type="button" :disabled="mutating" @click="runTutorialCommand('重复')">重复</button>
          <button type="button" :disabled="mutating" @click="runTutorialCommand('为什么')">为什么</button>
          <button v-if="tutorialResult.blocked && tutorialResult.confirmation_token" type="button" class="safety-confirm" :disabled="mutating" @click="runTutorialCommand(`确认安全条件 ${tutorialResult.confirmation_token}`)">我已现场确认安全条件</button>
          <button type="button" :disabled="mutating || tutorialResult.blocked" @click="runTutorialCommand('下一步')">下一步</button>
        </div>
      </article>
    </section>
    <div class="knowledge-grid">
      <aside>
        <span class="section-label">DOCUMENTS / {{ documents.length }}</span>
        <p v-if="loading && !documents.length">正在读取…</p>
        <p v-else-if="!documents.length">当前租户还没有知识文档。</p>
        <button v-for="item in documents" :key="item.id" type="button" class="document-item" :class="{ active: selected?.id === item.id }" @click="choose(item)">
          <strong>{{ item.title }}</strong><small>{{ item.document_kind === "equipment" ? `${item.asset_code} · ${item.business_version} · ${validityLabel[item.validity_status ?? "draft"]}` : "普通知识" }}</small><small>{{ item.version_number ? `V${item.version_number}` : "尚无版本" }} · {{ item.status ? statusLabel[item.status] : "等待上传" }}</small>
        </button>
      </aside>
      <article v-if="selected" class="knowledge-detail">
        <div class="detail-title"><div><span>DOCUMENT / {{ selected.id.slice(0, 8) }}</span><h2>{{ selected.title }}</h2></div><strong v-if="selectedVersion" :class="`state-${selectedVersion.status}`">{{ statusLabel[selectedVersion.status] }}</strong></div>
        <section v-if="selected.document_kind === 'equipment'" class="equipment-profile">
          <div><span>设备</span><strong>{{ selected.asset_code }} · {{ selected.manufacturer }} {{ selected.equipment_model }}</strong></div>
          <div><span>范围</span><strong>{{ selected.line_code }} · {{ selected.equipment_type }}</strong></div>
          <div><span>文档</span><strong>{{ categoryLabel[selected.document_category!] }} · {{ selected.language_code }} · {{ selected.business_version }}</strong></div>
          <div><span>状态</span><strong :class="`validity-${selected.validity_status}`">{{ validityLabel[selected.validity_status ?? 'draft'] }}</strong></div>
          <small>有效期 {{ selected.effective_from }} 至 {{ selected.effective_to || "长期" }}；只有已批准且当前有效的版本可作为用户与 Agent 的检索证据。</small>
          <button v-if="props.canAdmin && selected.publication_status === 'draft' && selectedVersion?.status === 'completed'" type="button" :disabled="mutating" @click="publishSelected">批准并按有效期生效</button>
        </section>
        <div v-if="canManage" class="upload-row">
          <label>上传新版本<input type="file" accept=".txt,.md,.markdown,.pdf,.doc,.docx,.ppt,.pptx" :disabled="mutating" @change="selectFile" /></label>
          <button type="button" :disabled="!file || mutating" @click="upload">{{ mutating ? "处理中…" : "提交解析" }}</button>
        </div>
        <p class="boundary-note">纯文本与 Markdown 本地解析；PDF 和 Office 需要部署固定的 MinerU 服务。单文件上限 20 MiB。</p>
        <section v-if="selectedVersion" class="version-card">
          <div><span>最新版本</span><strong>V{{ selectedVersion.version_number }} · {{ selectedVersion.original_filename }}</strong></div>
          <dl><dt>解析器</dt><dd>{{ selectedVersion.parser || "—" }}</dd><dt>尝试次数</dt><dd>{{ selectedVersion.attempt_count }}</dd><dt>SHA-256</dt><dd><code>{{ selectedVersion.sha256 }}</code></dd></dl>
          <p v-if="selectedVersion.error_code" class="version-error">{{ selectedVersion.error_code }}</p>
          <button v-if="canManage && selectedVersion.status === 'failed'" type="button" :disabled="mutating" @click="retry(selectedVersion)">重新进入解析队列</button>
        </section>
        <section class="chunk-list"><span class="section-label">TRACEABLE CHUNKS / {{ chunks.length }}</span><p v-if="selectedVersion?.status === 'completed' && !chunks.length">没有可显示片段。</p><p v-else-if="selectedVersion?.status !== 'completed'">解析完成后显示可追溯片段。</p><article v-for="chunk in chunks" :key="chunk.ordinal"><span>#{{ String(chunk.ordinal + 1).padStart(2, '0') }} · {{ chunk.char_start }}–{{ chunk.char_end }}</span><p>{{ chunk.content }}</p></article></section>
        <section v-if="props.canAdmin && selected.document_kind === 'equipment' && selected.publication_status === 'approved' && selectedVersion?.status === 'completed' && chunks.length" class="tutorial-builder">
          <div><span>ADMIN / EVIDENCE-BOUND STEPS</span><h3>从原文片段编排教程</h3><p>系统直接使用片段原文作为步骤正文；管理员只设置标题、顺序和安全元数据。</p></div>
          <button v-if="!tutorialDraft.length" type="button" :disabled="mutating" @click="prepareTutorial">载入全部片段</button>
          <template v-else>
            <div class="tutorial-meta"><label>教程名称<input v-model="tutorialTitle" maxlength="200" /></label><label>固定触发问题<input v-model="tutorialQuestion" maxlength="200" /></label></div>
            <article v-for="(step, index) in tutorialDraft" :key="step.chunk_ordinal" class="tutorial-step-editor">
              <span>STEP {{ index + 1 }} / SOURCE CHUNK {{ step.chunk_ordinal + 1 }}</span>
              <p>{{ chunks.find((item) => item.ordinal === step.chunk_ordinal)?.content }}</p>
              <div><label>步骤标题<input v-model="step.title" maxlength="200" /></label><label>风险等级<select v-model="step.risk_level"><option value="low">低</option><option value="medium">中</option><option value="high">高</option><option value="critical">严重</option></select></label></div>
              <div v-if="step.risk_level === 'high' || step.risk_level === 'critical'" class="safety-fields"><label>PPE（逗号分隔）<input v-model="step.required_ppe_text" placeholder="护目镜,绝缘手套" /></label><label><input v-model="step.requires_shutdown" type="checkbox" /> 必须停机</label><label><input v-model="step.requires_loto" type="checkbox" /> 必须上锁挂牌</label><label>现场确认文案<input v-model="step.confirmation_prompt" maxlength="300" /></label></div>
            </article>
            <button type="button" :disabled="mutating || !tutorialTitle.trim() || !tutorialQuestion.trim() || !tutorialDraftValid" @click="saveTutorial">发布教程</button>
          </template>
        </section>
      </article>
      <article v-else class="knowledge-empty"><p>选择或创建一份文档。</p></article>
    </div>
  </main>
</template>

<style scoped>
.knowledge-page{width:min(100% - 72px,1400px);margin:0 auto;padding:58px 0 80px;color:#e8efeb}.knowledge-heading{display:flex;justify-content:space-between;gap:30px;align-items:end;padding-bottom:35px;border-bottom:1px solid rgba(190,225,211,.16)}.knowledge-heading span,.section-label,.detail-title span,.knowledge-search span{color:#88ac9d;font-size:.62rem;letter-spacing:.13em}.knowledge-heading h1{margin:11px 0 14px;font:600 3.8rem/1 "Barlow Condensed",sans-serif}.knowledge-heading h1 span{color:#b5e2cb;font-size:inherit}.knowledge-heading p,.boundary-note,.knowledge-empty,.knowledge-grid aside>p,.chunk-list>p,.knowledge-search>div>p,.search-empty{color:#91aaa0;font-size:.73rem;line-height:1.8}.knowledge-heading button,.knowledge-create button,.upload-row button,.version-card button,.knowledge-search button{min-height:40px;padding:0 15px;color:#14241e;background:#b8e3ca;border:0}.knowledge-error{padding:12px 15px;color:#efb9aa;border:1px solid rgba(229,181,164,.35);background:rgba(90,40,30,.15)}.knowledge-search{margin:28px 0;padding:24px;border:1px solid rgba(181,226,203,.2);background:rgba(16,39,36,.35)}.knowledge-search h2{margin:7px 0 4px;font:600 1.8rem "Barlow Condensed",sans-serif}.knowledge-search form{display:flex;gap:12px;align-items:end;margin-top:18px}.knowledge-search label{display:flex;flex:1;flex-direction:column;gap:8px;color:#9fbaae;font-size:.68rem}.knowledge-search input{min-height:42px;padding:8px 11px;color:#e8efeb;background:#0c1b1b;border:1px solid rgba(190,225,211,.25)}.search-results{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:12px;margin-top:18px}.search-results article{padding:17px;border-left:2px solid #8dbca6;background:rgba(8,24,23,.7)}.search-results h3{margin:7px 0;font-size:.82rem}.search-results p{white-space:pre-wrap;color:#cadbd3;font-size:.73rem;line-height:1.7}.search-results small{color:#739286;font-size:.58rem;overflow-wrap:anywhere}.knowledge-create{display:flex;gap:12px;align-items:end;margin:28px 0}.knowledge-create label,.upload-row label{display:flex;flex:1;flex-direction:column;gap:8px;color:#9fbaae;font-size:.68rem}.knowledge-create input,.upload-row input{min-height:42px;padding:8px 11px;color:#e8efeb;background:#0c1b1b;border:1px solid rgba(190,225,211,.25)}.knowledge-grid{display:grid;grid-template-columns:320px minmax(0,1fr);min-height:520px;border-top:1px solid rgba(190,225,211,.16)}.knowledge-grid aside{padding:28px 25px 28px 0;border-right:1px solid rgba(190,225,211,.16)}.document-item{display:flex;width:100%;flex-direction:column;gap:7px;margin-top:13px;padding:15px;text-align:left;color:#d8e8df;background:transparent;border:1px solid rgba(190,225,211,.14)}.document-item.active{border-color:rgba(181,226,203,.5);background:rgba(38,77,65,.22)}.document-item small{color:#78998b}.knowledge-detail{padding:30px 0 20px 36px}.detail-title{display:flex;justify-content:space-between;gap:20px}.detail-title h2{margin:7px 0 24px;font:600 2.3rem "Barlow Condensed",sans-serif}.detail-title>strong{height:max-content;padding:7px 10px;font-size:.62rem;border:1px solid rgba(190,225,211,.25)}.state-failed,.version-error{color:#e8ad9b}.state-completed{color:#b5e2cb}.upload-row{display:flex;align-items:end;gap:13px;padding:18px;background:rgba(20,43,39,.42);border:1px solid rgba(190,225,211,.15)}.boundary-note{margin:12px 0 27px}.version-card{padding:21px;border:1px solid rgba(190,225,211,.18)}.version-card>div{display:flex;flex-direction:column;gap:6px}.version-card>div span,.version-card dt{color:#79998d;font-size:.62rem}.version-card dl{display:grid;grid-template-columns:90px minmax(0,1fr);gap:10px;margin:20px 0}.version-card dd{margin:0;font-size:.72rem;overflow-wrap:anywhere}.version-card code{color:#9ac4b1}.chunk-list{margin-top:30px}.chunk-list article{margin-top:12px;padding:17px 19px;border-left:2px solid rgba(181,226,203,.45);background:rgba(13,29,28,.5)}.chunk-list article span{color:#77988a;font-size:.6rem}.chunk-list article p{white-space:pre-wrap;color:#cbdcd3;font-size:.76rem;line-height:1.8}.knowledge-empty{padding:50px}.knowledge-heading button:disabled,.knowledge-create button:disabled,.upload-row button:disabled,.version-card button:disabled,.knowledge-search button:disabled{opacity:.45}@media(max-width:760px){.knowledge-page{width:min(100% - 32px,1400px)}.knowledge-heading{align-items:flex-start;flex-direction:column}.knowledge-grid{grid-template-columns:1fr}.knowledge-grid aside{border-right:0;border-bottom:1px solid rgba(190,225,211,.16);padding-right:0}.knowledge-detail{padding-left:0}.knowledge-create,.upload-row,.knowledge-search form{align-items:stretch;flex-direction:column}.detail-title{flex-direction:column}}
.asset-create{margin:28px 0;padding:22px;border:1px solid rgba(181,226,203,.2);background:rgba(16,39,36,.28)}
.asset-create>div>span{color:#88ac9d;font-size:.62rem;letter-spacing:.13em}.asset-create h2{margin:7px 0 4px;font:600 1.8rem "Barlow Condensed",sans-serif}.asset-create p{color:#91aaa0;font-size:.7rem}.asset-fields{display:grid;grid-template-columns:repeat(3,minmax(150px,1fr));gap:12px;margin:18px 0}
.asset-fields label{display:flex;min-width:150px;flex-direction:column;gap:8px;color:#9fbaae;font-size:.68rem}.asset-fields input,.asset-fields select,.knowledge-create select{min-height:42px;padding:8px 11px;color:#e8efeb;background:#0c1b1b;border:1px solid rgba(190,225,211,.25)}
.asset-create button,.equipment-profile button{min-height:40px;padding:0 15px;color:#14241e;background:#b8e3ca;border:0}.asset-create button:disabled,.equipment-profile button:disabled{opacity:.45}.knowledge-create{flex-wrap:wrap}.knowledge-create label{min-width:150px}
.equipment-profile{display:grid;grid-template-columns:repeat(4,minmax(120px,1fr));gap:13px;margin-bottom:18px;padding:18px;border-left:2px solid #8dbca6;background:rgba(16,39,36,.38)}.equipment-profile div{display:flex;flex-direction:column;gap:6px}.equipment-profile span,.equipment-profile small{color:#78998b;font-size:.62rem}.equipment-profile strong{font-size:.7rem}.equipment-profile small{grid-column:1/-1;line-height:1.7}.equipment-profile button{grid-column:1/-1;justify-self:start}.validity-expired,.validity-retired{color:#e8ad9b}.validity-effective{color:#b5e2cb}
.tutorial-learning{margin:32px 0;padding:25px;border:1px solid rgba(181,226,203,.22);background:rgba(10,31,29,.58)}.tutorial-heading{display:flex;justify-content:space-between;gap:20px}.tutorial-heading span,.tutorial-console>span,.tutorial-step-editor>span,.tutorial-builder>div>span{color:#88ac9d;font-size:.62rem;letter-spacing:.12em}.tutorial-heading h2,.tutorial-builder h3{margin:7px 0;font:600 1.9rem "Barlow Condensed",sans-serif}.tutorial-heading p,.tutorial-builder p{color:#91aaa0;font-size:.7rem}.tutorial-cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(250px,1fr));gap:12px;margin-top:18px}.tutorial-cards article{padding:17px;background:rgba(18,45,40,.55);border-left:2px solid #8dbca6}.tutorial-cards h3{margin:8px 0}.tutorial-cards p,.tutorial-cards small{color:#9bb2a8;font-size:.68rem}.tutorial-cards article>span{color:#78998b;font-size:.6rem}.tutorial-cards article>div{display:flex;gap:8px;margin-top:14px}.tutorial-cards button,.tutorial-actions button,.tutorial-builder button{min-height:38px;padding:0 13px;border:0;color:#14241e;background:#b8e3ca}.tutorial-cards .danger-action{color:#e6b3a3;background:transparent;border:1px solid rgba(230,179,163,.35)}.tutorial-console{margin-top:18px;padding:20px;background:#081b19;border:1px solid rgba(181,226,203,.28)}.tutorial-console.blocked{border-color:rgba(232,173,155,.55)}.tutorial-console pre{white-space:pre-wrap;color:#d6e5dd;font:400 .72rem/1.8 "IBM Plex Mono",monospace}.tutorial-actions{display:flex;flex-wrap:wrap;gap:8px}.tutorial-actions .safety-confirm{background:#e5c995}.tutorial-builder{margin-top:28px;padding:20px;border:1px solid rgba(181,226,203,.25)}.tutorial-meta,.tutorial-step-editor>div{display:grid;grid-template-columns:1fr 1fr;gap:12px}.tutorial-builder label{display:flex;flex-direction:column;gap:7px;color:#9fbaae;font-size:.66rem}.tutorial-builder input,.tutorial-builder select{min-height:39px;padding:7px 9px;color:#e8efeb;background:#0c1b1b;border:1px solid rgba(190,225,211,.25)}.tutorial-step-editor{margin:14px 0;padding:15px;background:rgba(8,24,23,.65)}.tutorial-step-editor>p{max-height:120px;overflow:auto;color:#b9ccc3;font-size:.68rem;line-height:1.6}.safety-fields{margin-top:12px}.safety-fields label:has(input[type="checkbox"]){flex-direction:row;align-items:center}.safety-fields input[type="checkbox"]{min-height:auto}.tutorial-learning button:disabled,.tutorial-builder button:disabled{opacity:.45}
@media(max-width:760px){.asset-fields,.equipment-profile{grid-template-columns:1fr}}
</style>
