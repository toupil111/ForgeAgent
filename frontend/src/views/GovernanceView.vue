<script setup lang="ts">
import { onMounted, ref } from "vue";
import { getAudit, getBudget, getRetention, putBudget, putRetention, type AuditEvent, type Budget, type Retention } from "../api/governance";

const budget = ref<Budget | null>(null); const retention = ref<Retention | null>(null);
const audit = ref<AuditEvent[]>([]); const chainValid = ref(false); const error = ref(""); const saving = ref(false);
const tokenLimit = ref(""); const costLimit = ref("");
async function load(): Promise<void> {
  error.value = "";
  try {
    [budget.value, retention.value] = await Promise.all([getBudget(), getRetention()]);
    const page = await getAudit(); audit.value = page.items; chainValid.value = page.chain_valid;
    tokenLimit.value = budget.value.monthly_token_limit?.toString() ?? "";
    costLimit.value = budget.value.monthly_cost_microusd_limit?.toString() ?? "";
  } catch { error.value = "无法读取治理数据。"; }
}
function optionalPositive(value: string): number | null { return value.trim() ? Number(value) : null; }
async function saveBudget(): Promise<void> {
  saving.value = true; error.value = "";
  try { budget.value = await putBudget({ monthly_token_limit: optionalPositive(tokenLimit.value), monthly_cost_microusd_limit: optionalPositive(costLimit.value) }); await load(); }
  catch { error.value = "预算保存失败，请检查正整数范围。"; } finally { saving.value = false; }
}
async function saveRetention(): Promise<void> {
  if (!retention.value) return; saving.value = true; error.value = "";
  try { retention.value = await putRetention(retention.value); await load(); }
  catch { error.value = "保留策略保存失败。"; } finally { saving.value = false; }
}
onMounted(() => void load());
</script>

<template><main class="governance-page">
  <header><span>06 / ENTERPRISE GOVERNANCE</span><h1>治理证据<span>.</span></h1><p>本地用量账本、签发留存和不可变审计链。规则模型不产生伪 Token，未配置价格时成本不做推算。</p></header>
  <p v-if="error" role="alert" class="gov-error">{{ error }}</p>
  <section class="gov-grid" v-if="budget && retention">
    <article><span>MODEL BUDGET</span><h2>{{ budget.used_tokens.toLocaleString() }} tokens</h2><p>{{ budget.calls }} 次真实外部模型调用 · 成本 {{ budget.used_cost_microusd ? `${budget.used_cost_microusd} μUSD` : "未配置价格" }}</p><label>月 Token 上限<input v-model="tokenLimit" type="number" min="1" placeholder="不限" /></label><label>月成本上限（μUSD）<input v-model="costLimit" type="number" min="1" placeholder="不限" /></label><button :disabled="saving" @click="saveBudget">保存预算</button></article>
    <article><span>RETENTION</span><h2>{{ retention.legal_hold ? "Legal hold" : "标准保留" }}</h2><label>审计最少天数<input v-model.number="retention.audit_min_days" type="number" min="30" max="3650" /></label><label>报告保留天数<input v-model.number="retention.report_retention_days" type="number" min="30" max="3650" /></label><label class="check"><input v-model="retention.legal_hold" type="checkbox" /> 法律保全（禁止后续清理器删除）</label><button :disabled="saving" @click="saveRetention">保存策略</button></article>
  </section>
  <section class="audit"><div><span>AUDIT CHAIN</span><h2>{{ chainValid ? "链校验通过" : "链校验失败或尚未加载" }}</h2></div><a href="/api/governance/audit/export">导出 CSV</a><ol><li v-for="item in audit" :key="item.id"><b>#{{ item.id }} {{ item.action }}</b><span>{{ item.resource_type }} / {{ item.resource_id }}</span><time>{{ new Date(item.created_at).toLocaleString("zh-CN") }}</time><code>{{ item.event_hash.slice(0, 18) }}…</code></li></ol></section>
  <p class="boundary">预算在调用前按当前累计值检查，因此单个在途请求可能越过上限。Langfuse 是可选镜像，PostgreSQL 才是权威账本。</p>
</main></template>

<style scoped>
.governance-page{width:min(100% - 72px,1400px);margin:0 auto;padding:58px 0 80px;color:#e8efeb}.governance-page>header{padding-bottom:32px;border-bottom:1px solid rgba(190,225,211,.16)}header>span,article>span,.audit>div>span{color:#88ac9d;font-size:.62rem;letter-spacing:.13em}h1{margin:11px 0 14px;font:600 3.8rem/1 "Barlow Condensed",sans-serif}h1 span{color:#b5e2cb}header p,.boundary,article p{color:#91aaa0;font-size:.72rem;line-height:1.8}.gov-grid{display:grid;grid-template-columns:1fr 1fr;gap:16px;margin-top:28px}.gov-grid article,.audit{padding:24px;border:1px solid rgba(190,225,211,.17);background:rgba(16,39,36,.3)}h2{margin:10px 0 16px;font:600 1.8rem "Barlow Condensed",sans-serif}label{display:flex;flex-direction:column;gap:7px;margin:14px 0;color:#9fbaae;font-size:.65rem}input{min-height:38px;padding:0 10px;color:#e8efeb;background:#0c1b1b;border:1px solid rgba(190,225,211,.25)}.check{flex-direction:row;align-items:center}.check input{min-height:auto}button,.audit a{display:inline-block;padding:11px 15px;color:#14241e;background:#b8e3ca;border:0;text-decoration:none}.audit{margin-top:16px}.audit ol{padding:0;list-style:none}.audit li{display:grid;grid-template-columns:1.3fr 1fr 1fr 1fr;gap:12px;padding:12px 0;border-top:1px solid rgba(190,225,211,.12);font-size:.65rem}.audit li span,.audit time,.audit code{color:#88ac9d}.gov-error{color:#efb9aa}.boundary{margin-top:22px}@media(max-width:760px){.governance-page{width:min(100% - 32px,1400px)}.gov-grid{grid-template-columns:1fr}.audit li{grid-template-columns:1fr}}
</style>
