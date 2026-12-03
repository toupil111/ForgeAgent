<script setup lang="ts">
import { onMounted, onUnmounted, ref } from "vue";
import { AuthApiError, authPrincipal, getAuthCapabilities, login, logout, restoreAuth, type AuthCapabilities } from "./api/auth";
import WorkspaceShell from "./WorkspaceShell.vue";

const checking = ref(true);
const signingIn = ref(false);
const signingOut = ref(false);
const email = ref("");
const password = ref("");
const authError = ref("");
const capabilities = ref<AuthCapabilities>({ mode: "local", local_login: true, oidc_login: false });
let recheckInFlight = false;

function explainAuthError(cause: unknown): string {
  if (cause instanceof AuthApiError) {
    if (cause.status === 401) return "邮箱或密码不正确。";
    if (cause.status === 429) return "尝试次数过多，请稍后再试。";
    return `身份服务暂不可用（HTTP ${cause.status}）。`;
  }
  return "无法连接身份服务，请检查本地 API 后重试。";
}

async function checkAuth(): Promise<void> {
  checking.value = true;
  authError.value = "";
  try {
    try { capabilities.value = await getAuthCapabilities(); }
    catch { capabilities.value = { mode: "local", local_login: true, oidc_login: false }; }
    await restoreAuth();
  } catch (cause) {
    authError.value = explainAuthError(cause);
  } finally {
    checking.value = false;
  }
}

/** 浏览器标签共享 Cookie；返回旧标签时重新确认当前账号和租户。 */
async function recheckAuth(): Promise<void> {
  if (checking.value || signingIn.value || signingOut.value || !authPrincipal.value || recheckInFlight) return;
  recheckInFlight = true;
  try {
    await restoreAuth();
    authError.value = "";
  } catch (cause) {
    authError.value = explainAuthError(cause);
  } finally {
    recheckInFlight = false;
  }
}

function onVisibilityChange(): void {
  if (document.visibilityState === "visible") void recheckAuth();
}

async function signIn(): Promise<void> {
  if (signingIn.value) return;
  signingIn.value = true;
  authError.value = "";
  try {
    await login(email.value.trim(), password.value);
    password.value = "";
  } catch (cause) {
    authError.value = explainAuthError(cause);
  } finally {
    signingIn.value = false;
  }
}

async function signOut(): Promise<void> {
  if (signingOut.value) return;
  signingOut.value = true;
  authError.value = "";
  try {
    await logout();
    email.value = "";
    password.value = "";
  } catch (cause) {
    authError.value = explainAuthError(cause);
  } finally {
    signingOut.value = false;
  }
}

onMounted(() => {
  window.addEventListener("focus", recheckAuth);
  document.addEventListener("visibilitychange", onVisibilityChange);
  void checkAuth();
});
onUnmounted(() => {
  window.removeEventListener("focus", recheckAuth);
  document.removeEventListener("visibilitychange", onVisibilityChange);
});
</script>

<template>
  <WorkspaceShell
    v-if="!checking && authPrincipal"
    :key="`${authPrincipal.tenant_id}:${authPrincipal.user_id}`"
    :principal="authPrincipal"
    :signing-out="signingOut"
    :auth-error="authError"
    @logout="signOut"
  />
  <div v-else class="auth-screen">
    <header class="auth-topbar" aria-label="ForgeAgent">
      <div class="auth-brand"><span class="auth-brand-mark" aria-hidden="true">F</span><span>ForgeAgent</span></div>
      <span class="auth-stage">IDENTITY GATE / M8.1</span>
    </header>
    <main class="auth-layout">
      <section class="auth-intro" aria-labelledby="auth-heading">
        <p class="auth-eyebrow">PRODUCTION INTELLIGENCE / LOCAL WORKSPACE</p>
        <h1 id="auth-heading">带着身份进入，<br /><em>让每一步有归属。</em></h1>
        <p>会话、运行、审批和报告按租户隔离。这里使用本地账号验证访问范围，制造数据与模型仍是演示内容。</p>
        <div class="auth-path" aria-hidden="true"><span>IDENTITY</span><i /><span>RUN</span><i /><span>AUDIT</span></div>
      </section>
      <section class="auth-panel" aria-labelledby="login-heading">
        <span class="auth-panel-index">01 / ACCESS</span>
        <h2 id="login-heading">{{ checking ? "正在检查身份" : "登录工作台" }}</h2>
        <p v-if="checking" role="status">正在确认本地会话…</p>
        <template v-else>
          <p>{{ capabilities.oidc_login ? "使用企业身份或部署允许的本地账号。" : "使用项目初始化时创建的本地账号。" }}</p>
          <a v-if="capabilities.oidc_login" class="oidc-login" href="/api/auth/oidc/login">使用企业账号登录 <span>↗</span></a>
          <div v-if="capabilities.oidc_login && capabilities.local_login" class="auth-divider"><span>或使用本地账号</span></div>
          <form v-if="capabilities.local_login" class="auth-form" @submit.prevent="signIn">
            <label for="auth-email">邮箱</label>
            <input id="auth-email" v-model="email" type="email" autocomplete="username" required :disabled="signingIn" />
            <label for="auth-password">密码</label>
            <input id="auth-password" v-model="password" type="password" autocomplete="current-password" required :disabled="signingIn" />
            <p v-if="authError" class="auth-error" role="alert">{{ authError }}</p>
            <button type="submit" :disabled="signingIn">{{ signingIn ? "正在登录…" : "进入工作台" }}<span aria-hidden="true">↗</span></button>
          </form>
          <p class="auth-boundary">{{ capabilities.oidc_login ? "OIDC 企业身份 · 权限仍由 ForgeAgent 服务端执行" : "本地账号开发模式" }}</p>
        </template>
      </section>
    </main>
    <footer class="auth-footer"><span>ForgeAgent / ACCESS GATE</span><span>模拟制造数据 · 本地开发环境</span></footer>
  </div>
</template>

<style>
@import url("https://fonts.googleapis.com/css2?family=Barlow+Condensed:wght@500;600;700&family=IBM+Plex+Mono:wght@400;500;600&display=swap");
.auth-screen { --mint:#b5e2cb; min-height:100vh; display:flex; flex-direction:column; color:#e8efeb; background:linear-gradient(90deg,rgba(128,184,160,.035) 1px,transparent 1px) 0 0/96px 96px,radial-gradient(circle at 20% 24%,rgba(59,106,92,.24),transparent 42%),linear-gradient(142deg,#0b1416,#111e20 55%,#0d181b); font-family:"IBM Plex Mono","PingFang SC",sans-serif; }
.auth-screen * { box-sizing:border-box; }
.auth-topbar,.auth-layout,.auth-footer { width:min(100% - 72px,1400px); margin-inline:auto; }
.auth-topbar { min-height:86px; display:flex; justify-content:space-between; align-items:center; border-bottom:1px solid rgba(190,225,211,.14); }
.auth-brand { display:flex; align-items:center; gap:12px; font:700 1.55rem "Barlow Condensed",sans-serif; }
.auth-brand-mark { display:grid; place-items:center; width:36px; height:36px; color:#10221d; background:#bce4d0; clip-path:polygon(0 0,100% 0,100% 78%,78% 100%,0 100%); }
.auth-stage,.auth-eyebrow,.auth-panel-index,.auth-path,.auth-footer { color:#91b5a5; font-size:.68rem; letter-spacing:.13em; }
.auth-layout { flex:1; display:grid; grid-template-columns:minmax(0,1fr) minmax(300px,380px); align-items:center; gap:clamp(48px,8vw,140px); padding-block:72px 100px; }
.auth-intro h1 { margin:23px 0 30px; font:600 clamp(3.4rem,6vw,6.7rem)/1.08 "Barlow Condensed","PingFang SC",sans-serif; letter-spacing:-.025em; }
.auth-intro h1 em { color:var(--mint); font-style:normal; }
.auth-intro > p:not(.auth-eyebrow) { max-width:540px; color:#a0b7aa; font-size:.84rem; line-height:1.9; }
.auth-path { display:flex; align-items:center; gap:18px; margin-top:72px; }
.auth-path i { width:54px; height:1px; background:linear-gradient(90deg,#9bcead,rgba(155,206,173,.12)); }
.auth-panel { padding:36px 36px 30px; border:1px solid rgba(185,232,209,.27); background:rgba(17,37,34,.56); box-shadow:0 25px 70px rgba(0,0,0,.14); }
.auth-panel h2 { margin:18px 0 11px; font:600 2.25rem/1 "Barlow Condensed","PingFang SC",sans-serif; }
.auth-panel > p { color:#91ab9d; font-size:.73rem; line-height:1.75; }
.auth-form { display:flex; flex-direction:column; margin-top:32px; }
.auth-form label { color:#b8d9c4; font-size:.7rem; margin:0 0 9px; }
.auth-form input { min-height:43px; margin-bottom:22px; padding:10px 12px; color:#e9f4ea; background:#0d201d; border:1px solid rgba(185,232,209,.28); font:inherit; font-size:.8rem; }
.auth-form input:focus-visible,.auth-form button:focus-visible { outline:2px solid #b9e8d1; outline-offset:3px; }
.auth-form input:disabled { opacity:.55; }
.auth-form button { display:flex; justify-content:space-between; align-items:center; min-height:44px; padding:0 15px; color:#14241e; background:#b8e3ca; border:0; font:600 .75rem "IBM Plex Mono","PingFang SC",sans-serif; cursor:pointer; }
.auth-form button:hover:not(:disabled) { background:#d3f4df; }
.oidc-login { display:flex; justify-content:space-between; align-items:center; min-height:46px; margin-top:26px; padding:0 15px; color:#14241e; background:#b8e3ca; text-decoration:none; font-size:.74rem; font-weight:600; }
.auth-divider { display:flex; align-items:center; gap:12px; margin:24px 0 0; color:#779889; font-size:.62rem; }
.auth-divider::before,.auth-divider::after { content:""; flex:1; height:1px; background:rgba(190,225,211,.14); }
.auth-form button:disabled { opacity:.5; cursor:not-allowed; }
.auth-form .auth-error { margin:-4px 0 18px; color:#e8b1a1; font-size:.7rem; line-height:1.6; }
.auth-panel .auth-boundary { margin:26px 0 0; padding-top:18px; border-top:1px solid rgba(190,225,211,.14); color:#779889; font-size:.63rem; }
.auth-footer { display:flex; justify-content:space-between; gap:18px; padding:23px 0; border-top:1px solid rgba(190,225,211,.14); }
@media(max-width:800px){.auth-layout { grid-template-columns:1fr; gap:48px; padding-block:64px; }.auth-intro h1 { max-width:620px; }.auth-path { margin-top:40px; }.auth-panel { max-width:520px; width:100%; }}
@media(max-width:600px){.auth-topbar,.auth-layout,.auth-footer { width:min(100% - 32px,1400px); }.auth-topbar { min-height:70px; }.auth-stage { font-size:.57rem; }.auth-layout { padding-block:52px; gap:38px; }.auth-intro h1 { font-size:clamp(2rem,9vw,3rem); }.auth-path { gap:10px; font-size:.55rem; }.auth-path i { width:25px; }.auth-panel { padding:26px 22px; }.auth-footer { font-size:.55rem; line-height:1.5; }}
</style>
