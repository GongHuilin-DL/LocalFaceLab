<template>
  <div class="page">
    <h1 class="page-title">待分配池</h1>

    <section class="panel">
      <div class="panel-head">
        <h2>未指派样本 <span class="muted">{{ filtered.length }}{{ pool.length !== filtered.length ? ` / 共 ${pool.length}` : "" }}</span></h2>
        <div class="row">
          <select class="sel sm" v-model="srcFilter">
            <option value="">全部来源</option>
            <option v-for="s in srcTypes" :key="s" :value="s">{{ s }}</option>
          </select>
          <button class="btn sm" :disabled="loading" @click="load">{{ loading ? "加载中…" : "刷新" }}</button>
        </div>
      </div>

      <div class="panel-body">
        <!-- URL 导入（SSRF 防护在后端 urlguard；写操作 = operator+） -->
        <details class="url-import">
          <summary>从 URL 导入图片</summary>
          <div class="row">
            <input class="inp url-inp" v-model.trim="urlInput"
                   placeholder="https://…/photo.jpg（回车或点导入）" @keyup.enter="importUrl" />
            <select class="sel" v-model="urlIdentity">
              <option value="">→ 待分配池（稍后指派）</option>
              <option v-for="it in identities" :key="it.id" :value="it.id">直接入库：{{ it.display_name }}</option>
            </select>
            <button class="btn primary sm" :disabled="!urlInput || urlBusy || !writable"
                    :title="writable ? '' : 'viewer 只读'" @click="importUrl">
              {{ urlBusy ? "导入中…" : "导入" }}
            </button>
          </div>
          <div v-if="urlMsg" class="msg" :class="urlErr ? 'err' : 'ok'">{{ urlMsg }}</div>
          <p class="muted small">
            支持 jpg/png/webp 等常见格式；超过 max_upload_mb 拒收；内网 / 回环地址会被 SSRF 防护拦截。
          </p>
        </details>

        <!-- 批量操作条：viewer 整体隐藏 -->
        <div class="bulk-bar" v-if="writable">
          <label class="small"><input type="checkbox" :checked="allChecked" @change="toggleAll"/> 全选本页</label>
          <span class="muted small">已选 <b>{{ selected.length }}</b></span>
          <select class="sel" v-model="assignTarget">
            <option value="">指派到身份…</option>
            <option v-for="it in identities" :key="it.id" :value="it.id">{{ it.display_name }}</option>
          </select>
          <button class="btn sm" :disabled="!selected.length || !assignTarget || busy" @click="bulkAssign">指派</button>
          <input class="inp" v-model.trim="bulkName" placeholder="新身份名称" @keyup.enter="bulkCreate" />
          <button class="btn sm" :disabled="!selected.length || busy || !bulkName" @click="bulkCreate">新建并收纳</button>
          <button class="btn danger sm" :disabled="!selected.length || busy" @click="bulkDiscard">丢弃选中</button>
          <!-- 按期清理：/admin/* 被 auth_guard 强制 admin，仅对 admin 显示 -->
          <button v-if="isAdmin" class="btn sm" :disabled="purging" @click="purgeOld"
                  title="清理 pending 保存期之外的样本">按期清理</button>
          <span v-if="busy" class="muted small">处理中…</span>
        </div>

        <div v-if="opMsg" class="msg" :class="opErr ? 'err' : 'ok'">
          {{ opMsg }}
          <ul v-if="opFails.length" class="fails">
            <li v-for="f in opFails" :key="f.id" class="err">✕ {{ f.id }} — {{ f.error }}</li>
          </ul>
        </div>
        <div v-if="truncated" class="warn">仅显示最近 {{ pool.length }} 条（上游上限），更早样本请用来源筛选或先清理。</div>

        <div class="wall" v-if="filtered.length">
          <div v-for="s in filtered" :key="s.id" class="card"
               :class="{ on: selected.includes(s.id) }" @click="toggle(s.id)">
            <img :src="api.alignedUrl(s.id)" loading="lazy" alt="" />
            <label class="pick" @click.stop><input type="checkbox" :value="s.id" v-model="selected"/></label>
            <div class="meta">
              <span class="badge">{{ s.source_type }}</span>
              <span class="mono small muted">det {{ s.det_score }}</span>
            </div>
            <div class="meta muted small">
              <span>{{ fmtTime(s.created_at) }}</span>
              <a :href="api.sampleImageUrl(s.id)" target="_blank" @click.stop>原图</a>
            </div>
          </div>
        </div>
        <div v-else-if="!loading" class="empty-tip">池子是空的 —— 视频/摄像头/工作台/URL 导入的样本都会先到这里。</div>
      </div>
    </section>
  </div>
</template>

<script setup>
import * as api from "../api";
import { computed, onActivated, onMounted, ref } from "vue";
import { canWrite, me } from "../session";

const writable = computed(() => canWrite());
const isAdmin = computed(() => me.value.role === "admin");   // /admin/* 仅 admin（auth_guard）

const pool = ref([]);
const identities = ref([]);
const loading = ref(false);
const busy = ref(false);
const purging = ref(false);
const selected = ref([]);
const srcFilter = ref("");
const bulkName = ref("");
const assignTarget = ref("");
const opMsg = ref("");
const opErr = ref(false);
const opFails = ref([]);
const now = ref(Date.now());

const urlInput = ref("");
const urlIdentity = ref("");
const urlBusy = ref(false);
const urlMsg = ref("");
const urlErr = ref(false);

const srcTypes = computed(() => Array.from(new Set(pool.value.map((s) => s.source_type))).sort());
const filtered = computed(() => (srcFilter.value ? pool.value.filter((s) => s.source_type === srcFilter.value) : pool.value));
const truncated = computed(() => pool.value.length >= 1000);
const allChecked = computed(() => filtered.value.length > 0 && filtered.value.every((s) => selected.value.includes(s.id)));

async function load() {
  loading.value = true;
  try {
    const rows = await api.get("/samples?pending=true&limit=1000");
    pool.value = Array.isArray(rows) ? rows : (rows.items || []);
    selected.value = selected.value.filter((id) => pool.value.some((s) => s.id === id));
    now.value = Date.now();
  } catch (e) { opErr.value = true; opMsg.value = "加载失败：" + e.message; }
  finally { loading.value = false; }
}
async function loadIdentities() {
  try { identities.value = await api.get("/identities?limit=500"); } catch {}
}
function toggle(id) {
  const i = selected.value.indexOf(id);
  if (i >= 0) selected.value.splice(i, 1);
  else selected.value.push(id);
}
function toggleAll() {
  if (allChecked.value) selected.value = [];
  else selected.value = filtered.value.map((s) => s.id);
}
async function bulkAssign() {
  if (!selected.value.length || !assignTarget.value) return;
  busy.value = true; opMsg.value = ""; opFails.value = [];
  const target = identities.value.find((x) => x.id === assignTarget.value);
  const fails = [];
  for (const id of selected.value) {
    try { await api.postJSON(`/samples/${id}/assign`, { identity_id: assignTarget.value }); }
    catch (e) { fails.push({ id, error: e.message }); }
  }
  opErr.value = fails.length > 0;
  opMsg.value = `已指派 ${selected.value.length - fails.length} 张 → 「${target?.display_name}」`
    + (fails.length ? `，失败 ${fails.length}` : "");
  opFails.value = fails;
  selected.value = [];
  busy.value = false;
  await Promise.all([load(), loadIdentities()]);
}
async function bulkCreate() {
  if (!selected.value.length || !bulkName.value) return;
  busy.value = true; opMsg.value = ""; opFails.value = [];
  try {
    const c = await api.postJSON("/identities", { display_name: bulkName.value });
    const fails = [];
    for (const id of selected.value) {
      try { await api.postJSON(`/samples/${id}/assign`, { identity_id: c.id }); }
      catch (e) { fails.push({ id, error: e.message }); }
    }
    opErr.value = fails.length > 0;
    opMsg.value = `已新建「${c.display_name}」并收纳 ${selected.value.length - fails.length} 张`
      + (fails.length ? `，失败 ${fails.length}` : "");
    opFails.value = fails;
    bulkName.value = "";
    selected.value = [];
    await Promise.all([load(), loadIdentities()]);
  } catch (e) { opErr.value = true; opMsg.value = "新建失败：" + e.message; }
  finally { busy.value = false; }
}
async function bulkDiscard() {
  if (!selected.value.length) return;
  if (!confirm(`丢弃选中的 ${selected.value.length} 张待分配样本？图片与特征将一并删除，不可恢复。`)) return;
  busy.value = true; opMsg.value = ""; opFails.value = [];
  const fails = [];
  for (const id of selected.value) {
    try { await api.del(`/samples/${id}`); }
    catch (e) { fails.push({ id, error: e.message }); }
  }
  opErr.value = fails.length > 0;
  opMsg.value = `已丢弃 ${selected.value.length - fails.length} 张` + (fails.length ? `，失败 ${fails.length}` : "");
  opFails.value = fails;
  selected.value = [];
  busy.value = false;
  await load();
}
async function purgeOld() {
  if (!confirm("清理超过保存期（pending_retention_days）的待分配样本？不可恢复。")) return;
  purging.value = true;
  try {
    const j = await api.postJSON("/admin/purge-pending", {});
    opErr.value = false;
    opMsg.value = `按期清理完成：删除 ${j.purged ?? "?"} 条`;
    await load();
  } catch (e) { opErr.value = true; opMsg.value = "清理失败：" + e.message; }
  finally { purging.value = false; }
}
async function importUrl() {
  if (!urlInput.value || urlBusy.value) return;
  urlBusy.value = true; urlErr.value = false; urlMsg.value = "下载解析中…";
  try {
    const body = { url: urlInput.value };
    if (urlIdentity.value) body.identity_id = urlIdentity.value;
    const j = await api.postJSON("/import/url", body);
    const enrolled = j.enrolled || [];
    const rejected = j.rejected || [];
    if (j.message === "no_face" || j.faces_detected === 0) {
      urlErr.value = true;
      urlMsg.value = "导入成功但未检测到人脸";
    } else {
      urlMsg.value = `导入完成：入库 ${enrolled.length} 张`
        + (rejected.length ? `，拒绝 ${rejected.length} 张（${rejected.map((r) => r.reasons.join("/")).join("; ")}）` : "");
    }
    urlInput.value = "";
    await load();
    if (urlIdentity.value) await loadIdentities();
  } catch (e) { urlErr.value = true; urlMsg.value = "导入失败：" + e.message; }
  finally { urlBusy.value = false; }
}
const fmtTime = (s) => {
  if (!s) return "—";
  const d = new Date(s);
  const dt = Number.isNaN(d.getTime()) ? 0 : d.getTime();
  const days = Math.max(0, Math.floor((now.value - dt) / 86400000));
  return days > 0 ? `${days} 天前` : String(s).slice(11, 16) + "（今天）";
};

onMounted(() => { load(); loadIdentities(); });
onActivated(() => { load(); });   // KeepAlive 回页自动刷新
</script>

<style scoped>
.page { max-width: 1180px; margin: 0 auto; padding: 16px 20px 64px; }
.page-title { font-size: 20px; margin: 0 0 14px; }
.panel { background: var(--panel, #fff); border: 1px solid var(--border, #e5e7eb);
         border-radius: 10px; margin-bottom: 16px; overflow: hidden; }
.panel-head { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap;
              gap: 10px; padding: 10px 14px; border-bottom: 1px solid var(--border, #e5e7eb); }
.panel-head h2 { font-size: 15px; margin: 0; }
.panel-body { padding: 12px 14px; }
.row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.muted { color: var(--muted, #6b7280); font-size: 12px; }
.small { font-size: 12px; }
.mono { font-family: ui-monospace, Menlo, Consolas, monospace; font-size: 12px; }
.btn { border: 1px solid var(--border, #d1d5db); background: var(--panel-2, #f9fafb);
       color: var(--text, #1f2937); border-radius: 6px; padding: 5px 12px; font-size: 13px; cursor: pointer; }
.btn:hover:not(:disabled) { border-color: var(--accent, #2563eb); color: var(--accent, #2563eb); }
.btn:disabled { opacity: .5; cursor: not-allowed; }
.btn.primary { background: var(--accent, #2563eb); border-color: var(--accent, #2563eb); color: #fff; }
.btn.primary:hover:not(:disabled) { color: #fff; filter: brightness(1.08); }
.btn.danger { color: var(--danger, #dc2626); border-color: var(--danger, #dc2626); background: transparent; }
.btn.sm { padding: 3px 10px; font-size: 12px; }
.inp { border: 1px solid var(--border, #d1d5db); border-radius: 6px; padding: 5px 8px; font-size: 13px; }
.url-inp { flex: 1; min-width: 260px; }
.url-import { border: 1px dashed var(--border, #d1d5db); border-radius: 8px; padding: 8px 10px; margin-bottom: 10px; }
.url-import summary { cursor: pointer; font-size: 13px; color: var(--accent, #2563eb); }
.bulk-bar { display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
            border: 1px solid var(--border, #e5e7eb); border-radius: 8px; padding: 8px 10px; margin-bottom: 10px; }
.msg { font-size: 13px; }
.msg.err, .err { color: var(--danger, #dc2626); }
.msg.ok, .ok { color: var(--ok, #16a34a); }
.warn { color: var(--warn, #d97706); font-size: 12px; }
.fails { margin: 6px 0 0; padding-left: 18px; }
.wall { display: grid; grid-template-columns: repeat(auto-fill, minmax(140px, 1fr)); gap: 10px; }
.card { position: relative; border: 1px solid var(--border, #e5e7eb); border-radius: 8px; padding: 6px;
        cursor: pointer; display: flex; flex-direction: column; gap: 4px; }
.card:hover { border-color: var(--accent, #2563eb); }
.card.on { border-color: var(--accent, #2563eb); box-shadow: 0 0 0 2px rgba(37, 99, 235, .25); }
.card img { width: 100%; aspect-ratio: 1; object-fit: cover; border-radius: 6px;
            background: var(--bg, #f3f4f6); display: block; }
.pick { position: absolute; top: 10px; left: 10px; background: rgba(0, 0, 0, .45);
        border-radius: 4px; padding: 0 4px; line-height: 1; }
.meta { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.badge { font-size: 10px; padding: 1px 6px; border-radius: 999px;
         border: 1px solid var(--accent, #2563eb); color: var(--accent, #2563eb); }
.empty-tip { color: var(--muted, #9ca3af); text-align: center; padding: 32px 0; }
</style>
