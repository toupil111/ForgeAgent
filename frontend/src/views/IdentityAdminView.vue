<script setup lang="ts">
import { onMounted, ref } from "vue";
import { listManagedUsers, updateManagedUser, type ManagedUser } from "../api/identity";
import type { Role } from "../api/auth";

const users = ref<ManagedUser[]>([]);
const loading = ref(false);
const error = ref("");
const busyId = ref<string | null>(null);
const roles: Role[] = ["viewer", "operator", "approver", "admin"];

async function load(): Promise<void> {
  loading.value = true; error.value = "";
  try { users.value = await listManagedUsers(); }
  catch { error.value = "无法读取账号生命周期。"; }
  finally { loading.value = false; }
}

async function apply(user: ManagedUser, role: Role, active: boolean): Promise<void> {
  busyId.value = user.id; error.value = "";
  try {
    const updated = await updateManagedUser(user.id, role, active);
    users.value = users.value.map((item) => item.id === updated.id ? updated : item);
  } catch { error.value = "账号更新被拒绝；租户必须保留至少一名活跃管理员。"; }
  finally { busyId.value = null; }
}

onMounted(() => void load());
</script>

<template>
  <main class="identity-page">
    <header><span>05 / IDENTITY GOVERNANCE</span><h1>账号生命周期<span>.</span></h1><p>企业身份只证明主体；角色、停用和会话撤销由 ForgeAgent 服务端执行。</p></header>
    <p v-if="error" class="identity-error" role="alert">{{ error }}</p>
    <p v-if="loading">正在读取账号…</p>
    <section v-else class="identity-list">
      <article v-for="user in users" :key="user.id">
        <div><span>{{ user.auth_source.toUpperCase() }} / {{ user.active ? "ACTIVE" : "DISABLED" }}</span><h2>{{ user.email }}</h2><small>上次企业同步：{{ user.last_identity_sync_at || "—" }}</small></div>
        <label>角色<select :value="user.role" :disabled="busyId === user.id" @change="apply(user, ($event.target as HTMLSelectElement).value as Role, user.active)"><option v-for="role in roles" :key="role" :value="role">{{ role }}</option></select></label>
        <button type="button" :disabled="busyId === user.id" @click="apply(user, user.role, !user.active)">{{ user.active ? "停用并撤销会话" : "重新启用" }}</button>
      </article>
    </section>
    <p class="boundary">OIDC 停用不会自动实时推送；当前依靠短期企业会话和本地停用。SCIM/目录同步尚未实现。</p>
  </main>
</template>

<style scoped>
.identity-page{width:min(100% - 72px,1400px);margin:0 auto;padding:58px 0 80px;color:#e8efeb}.identity-page header{padding-bottom:32px;border-bottom:1px solid rgba(190,225,211,.16)}header>span,.identity-list article span{color:#88ac9d;font-size:.62rem;letter-spacing:.13em}h1{margin:11px 0 14px;font:600 3.8rem/1 "Barlow Condensed",sans-serif}h1 span{color:#b5e2cb}header p,.boundary{color:#91aaa0;font-size:.73rem;line-height:1.8}.identity-list{display:grid;gap:12px;margin-top:28px}.identity-list article{display:grid;grid-template-columns:minmax(0,1fr) 170px 190px;gap:20px;align-items:center;padding:20px;border:1px solid rgba(190,225,211,.17);background:rgba(16,39,36,.3)}h2{margin:7px 0;font-size:1rem}.identity-list small{color:#78998b;font-size:.62rem}.identity-list label{display:flex;flex-direction:column;gap:7px;color:#9fbaae;font-size:.65rem}select{min-height:38px;color:#e8efeb;background:#0c1b1b;border:1px solid rgba(190,225,211,.25)}button{min-height:40px;color:#14241e;background:#b8e3ca;border:0}.identity-error{padding:12px;color:#efb9aa;border:1px solid rgba(229,181,164,.35)}.boundary{margin-top:24px}@media(max-width:760px){.identity-page{width:min(100% - 32px,1400px)}.identity-list article{grid-template-columns:1fr}}
</style>
