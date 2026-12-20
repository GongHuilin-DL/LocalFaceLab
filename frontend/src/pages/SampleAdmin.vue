<template>
  <div class="page">
    <h1 class="page-title">身份样本管理</h1>

    <section class="panel">
      <div class="panel-head">
        <h2>① 选择身份</h2>
        <div class="row">
          <input class="inp" v-model.trim="idq" placeholder="搜索身份名 / 外部ID"
                 @keyup.enter="loadIdentities" />
          <button class="btn sm" :disabled="idLoading" @click="loadIdentities">搜索</button>
          <button class="btn sm" :disabled="idLoading || !identities.length" @click="exportRoster"
                  title="导出当前筛选出的身份清单（含样本数）">导出清单 CSV</button>
        </div>
      </div>
      <div class="panel-body">
        <div class="row">
          <select class="sel" v-model="curId" @change="onPick">
            <option value="">选择身份…</option>
            <option v-for="it in identities" :key="it.id" :value="it.id">
              {{ it.display_name }}（{{ it.sample_count }} 张）
            </option>
          </select>
          <span class="muted" v-if="curId">当前：<b>{{ curName }}</b></span>
          <button class="btn sm" :disabled="!curId" @click="startMerge">合并到…</button>
        </div>
        <div class="row merge-row" v-if="merging">
          <select class="sel" v-model="mergeTarget">
            <option value="">选择目标身份（当前身份将被并入并删除）…</option>
            <option v-for="it in moveTargets" :key="it.id" :value="it.id">
              {{ it.display_name }}（{{ it.sample_count }} 张）
            </option>
          </select>
          <button class="btn primary sm" :disabled="!mergeTarget || mergeBusy" @click="doMerge">
            {{ mergeBusy ? "合并中…" : "确认合并" }}
          </button>
          <button class="btn sm" :disabled="mergeBusy" @click="merging = false">取消</button>
          <span class="muted">
            「{{ curName }}」的全部 {{ curCount }} 张样本将并入目标身份，源身份随后删除。
          </span>
        </div>
      </div>
    </section>

    <section class="panel" v-if="curId">
      <div class="panel-head">
        <h2>② 样本墙 <span class="muted">{{ samples.length }} 张</span></h2>
        <div class="row">
          <label class="small"><input type="checkbox" :checked="allChecked" @change="toggleAll" /> 全选</label>
          <span class="muted">已选 <b>{{ selected.length }}</b></span>
          <button class="btn danger sm" :disabled="!selected.length || busy" @click="bulkDelete">删除选中</button>
          <button class="btn sm" :disabled="loading" @click="loadSamples">{{ loading ? "加载中…" : "刷新" }}</button>
        </div>
      </div>
      <div class="panel-body">
        <div v-if="msg" class="msg" :class="msgErr ? 'err' : 'ok'">
          {{ msg }}
          <ul v-if="fails.length" class="fails">
            <li v-for="f in fails" :key="f.id" class="err">✕ {{ f.id }} — {{ f.error }}</li>
          </ul>
        </div>
        <div v-if="truncated" class="warn">仅显示前 {{ samples.length }} 张（上限 500），更早样本请分批处理。</div>

        <div class="wall" v-if="samples.length">
          <div v-for="s in samples" :key="s.id" class="card" :class="{ on: selected.includes(s.id) }"
               @click="toggle(s.id)">
            <img :src="api.alignedUrl(s.id)" loading="lazy" alt="" />
            <label class="pick" @click.stop><input type="checkbox" :value="s.id" v-model="selected" /></label>
            <div class="meta">
              <span class="badge">{{ s.source_type }}</span>
              <span class="mono small muted">det {{ s.det_score }}</span>
            </div>
            <div class="meta muted small">
              <span>{{ fmtTime(s.created_at) }}</span>
              <a :href="api.sampleImageUrl(s.id)" target="_blank" @click.stop>原图</a>
            </div>
            <div class="ops" @click.stop>
              <a class="mini" :href="api.alignedUrl(s.id)" target="_blank">对齐图</a>
              <button class="mini-btn" @click="sendToWorkbench(s)"
                      title="取原图送到工作台重新识别/比对">送工作台</button>
              <select class="move-sel" @change="moveOne(s, $event)">
                <option value="">移动到…</option>
                <option v-for="it in moveTargets" :key="it.id" :value="it.id">{{ it.display_name }}</option>
              </select>
            </div>
          </div>
        </div>
        <div v-else-if="!loading" class="empty-tip">该身份下没有样本</div>

        <div class="warn-box">
          删除会连同图片文件与特征一并移除，不可恢复；移动会即时改变身份模板（识别按模板取最大相似度）。
        </div>
      </div>
    </section>
  </div>
</template>

<script setup>
import { computed, onActivated, onMounted, ref } from "vue";
import * as api from "../api";
import { pendingSampleIdentity, pendingWorkbenchBlob } from "../session";

/* 身份样本管理：① 选身份 → ② 样本墙（移动/删除/送工作台/合并/清单导出）。
   与「管理中心 Admin.vue」职责不同：本页只做按身份的样本修剪与流转。 */

const identities = ref([]);
const idq = ref("");
const idLoading = ref(false);
const curId = ref("");
const samples = ref([]);
const loading = ref(false);
const busy = ref(false);
const selected = ref([]);
const msg = ref("");
const msgErr = ref(false);
const fails = ref([]);

const merging = ref(false);
const mergeTarget = ref("");
const mergeBusy = ref(false);

const curName = computed(() => identities.value.find((x) => x.id === curId.value)?.display_name || "");
const curCount = computed(() => identities.value.find((x) => x.id === curId.value)?.sample_count ?? 0);
const moveTargets = computed(() => identities.value.filter((x) => x.id !== curId.value));
const truncated = computed(() => samples.value.length >= 500);
const allChecked = computed(() => samples.value.length > 0 && samples.value.every((s) => selected.value.includes(s.id)));

async function loadIdentities() {
  idLoading.value = true;
  try {
    const p = idq.value ? `?q=${encodeURIComponent(idq.value)}&limit=500` : "?limit=500";
    const j = await api.get(`/identities/page${p}`);
    identities.value = j.items || [];
    if (curId.value && !identities.value.some((x) => x.id === curId.value)) {
      curId.value = ""; samples.value = [];
    }
  } catch (e) { msgErr.value = true; msg.value = "身份加载失败：" + e.message; }
  finally { idLoading.value = false; }
}

async function loadSamples() {
  if (!curId.value) return;
  loading.value = true; msg.value = ""; fails.value = [];
  try {
    const rows = await api.get(`/identities/${curId.value}`);
    samples.value = (rows.samples || []).slice(0, 500);
    selected.value = [];
  } catch (e) { msgErr.value = true; msg.value = "样本加载失败：" + e.message; }
  finally { loading.value = false; }
}

function onPick() { merging.value = false; mergeTarget.value = ""; selected.value = []; loadSamples(); }

function toggle(id) {
  const i = selected.value.indexOf(id);
  if (i >= 0) selected.value.splice(i, 1); else selected.value.push(id);
}
function toggleAll() { selected.value = allChecked.value ? [] : samples.value.map((s) => s.id); }

async function bulkDelete() {
  if (!selected.value.length) return;
  if (!confirm(`删除选中的 ${selected.value.length} 张样本？图片与特征一并移除，不可恢复。`)) return;
  busy.value = true; msg.value = ""; fails.value = [];
  const fs = [];
  for (const id of selected.value) {
    try { await api.del(`/samples/${id}`); }
    catch (e) { fs.push({ id, error: e.message }); }
  }
  msgErr.value = fs.length > 0;
  msg.value = `已删除 ${selected.value.length - fs.length} 张` + (fs.length ? `，失败 ${fs.length}` : "");
  fails.value = fs;
  selected.value = [];
  busy.value = false;
  await Promise.all([loadSamples(), loadIdentities()]);
}

async function moveOne(s, e) {
  const target = e.target.value;
  if (!target) return;
  const name = identities.value.find((x) => x.id === target)?.display_name || "";
  if (!confirm(`把这张样本移动到「${name}」？`)) { e.target.value = ""; return; }
  busy.value = true; msg.value = ""; fails.value = [];
  try {
    await api.postJSON(`/samples/${s.id}/assign`, { identity_id: target });
    msgErr.value = false;
    msg.value = `已移动到「${name}」`;
    await Promise.all([loadSamples(), loadIdentities()]);
  } catch (err) {
    msgErr.value = true;
    msg.value = "移动失败：" + err.message;
    fails.value = [{ id: s.id, error: err.message }];
  } finally { busy.value = false; e.target.value = ""; }
}

async function sendToWorkbench(s) {
  try {
    const res = await api.get(`/samples/${s.id}/image`);
    const blob = res instanceof Response ? await res.blob() : res;
    pendingWorkbenchBlob.value = blob;
    window.dispatchEvent(new CustomEvent("facelab:goto", { detail: "wb" }));
  } catch (e) { msgErr.value = true; msg.value = "取图失败：" + e.message; }
}

function startMerge() { merging.value = true; mergeTarget.value = ""; }

async function doMerge() {
  if (!curId.value || !mergeTarget.value) return;
  const to = identities.value.find((x) => x.id === mergeTarget.value);
  if (!confirm(`确认把「${curName.value}」（${curCount.value} 张样本）全部并入「${to?.display_name}」？源身份将被删除。`)) return;
  mergeBusy.value = true; msg.value = ""; fails.value = [];
  try {
    await api.postJSON(`/identities/${mergeTarget.value}/merge`, { source_id: curId.value });
    msgErr.value = false;
    msg.value = `已合并：「${curName.value}」→「${to?.display_name}」`;
    const target = mergeTarget.value;
    merging.value = false; mergeTarget.value = "";
    curId.value = target;
    selected.value = [];
    await Promise.all([loadIdentities(), loadSamples()]);
  } catch (e) { msgErr.value = true; msg.value = "合并失败：" + e.message; }
  finally { mergeBusy.value = false; }
}

function exportRoster() {
  const rows = [["display_name", "external_id", "sample_count", "created_at", "id"]];
  for (const it of identities.value) {
    rows.push([it.display_name, it.external_id || "", String(it.sample_count ?? ""),
               (it.created_at || "").slice(0, 19).replace("T", " "), it.id]);
  }
  const csv = "\ufeff" + rows.map((r) => r.map((v) => `"${String(v).replace(/"/g, '""')}"`).join(",")).join("\r\n");
  const blob = new Blob([csv], { type: "text/csv;charset=utf-8" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `identities-${new Date().toISOString().slice(0, 10)}.csv`;
  a.click();
  URL.revokeObjectURL(a.href);
}

const fmtTime = (s) => (s ? String(s).slice(0, 19).replace("T", " ") : "—");

onMounted(() => { loadIdentities(); });
onActivated(() => {
  // 工作台「查看样本」深链 → 自动定位身份
  if (pendingSampleIdentity.value) {
    const id = pendingSampleIdentity.value;
    pendingSampleIdentity.value = null;
    curId.value = id;
    loadIdentities();
    loadSamples();
  }
});
</script>

<style scoped>
.page { max-width: 1180px; margin: 0 auto; padding: 16px 20px 64px; }
.page-title { font-size: 20px; margin: 0 0 14px; }
.panel { background: var(--panel, #fff); border: 1px solid var(--border, #e5e7eb); border-radius: 10px; margin-bottom: 16px; overflow: hidden; }
.panel-head { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 10px; padding: 10px 14px; border-bottom: 1px solid var(--border, #e5e7eb); }
.panel-head h2 { font-size: 15px; margin: 0; }
.panel-body { padding: 12px 14px; }
.row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.merge-row { margin-top: 10px; padding-top: 10px; border-top: 1px dashed var(--border, #e5e7eb); }
.muted { color: var(--muted, #6b7280); font-size: 12px; }
.small { font-size: 12px; }
.mono { font-family: ui-monospace, Menlo, Consolas, monospace; }
.inp { border: 1px solid var(--border, #d1d5db); border-radius: 6px; padding: 5px 8px; font-size: 13px; }
.sel { border: 1px solid var(--border, #d1d5db); border-radius: 6px; padding: 4px 6px; font-size: 13px; max-width: 260px; }
.btn { border: 1px solid var(--border, #d1d5db); background: var(--panel-2, #f9fafb); color: var(--text, #1f2937); border-radius: 6px; padding: 5px 12px; font-size: 13px; cursor: pointer; }
.btn:hover:not(:disabled) { border-color: var(--accent, #2563eb); color: var(--accent, #2563eb); }
.btn:disabled { opacity: .5; cursor: not-allowed; }
.btn.primary { background: var(--accent, #2563eb); border-color: var(--accent, #2563eb); color: #fff; }
.btn.danger { color: var(--danger, #dc2626); border-color: var(--danger, #dc2626); background: transparent; }
.btn.sm { padding: 3px 10px; font-size: 12px; }
.msg { font-size: 13px; }
.msg.err, .err { color: var(--danger, #dc2626); }
.msg.ok, .ok { color: var(--ok, #16a34a); }
.warn { color: var(--warn, #d97706); font-size: 12px; margin: 6px 0; }
.warn-box { border: 1px dashed var(--warn, #d97706); border-radius: 8px; padding: 8px 10px; font-size: 12px; color: var(--warn, #d97706); margin-top: 12px; }
.empty-tip { color: var(--muted, #9ca3af); font-size: 13px; padding: 12px 0; }
.wall { display: grid; grid-template-columns: repeat(auto-fill, minmax(150px, 1fr)); gap: 12px; margin-top: 10px; }
.card { position: relative; border: 1px solid var(--border, #e5e7eb); border-radius: 8px; overflow: hidden; cursor: pointer; background: var(--panel, #fff); }
.card.on { border-color: var(--accent, #2563eb); box-shadow: 0 0 0 2px rgba(37, 99, 235, .15); }
.card img { width: 100%; aspect-ratio: 1; object-fit: cover; display: block; background: #f3f4f6; }
.card .pick { position: absolute; top: 4px; left: 4px; background: rgba(255,255,255,.85); border-radius: 4px; padding: 0 3px; }
.card .meta { display: flex; align-items: center; justify-content: space-between; gap: 4px; padding: 2px 6px; font-size: 11px; }
.badge { display: inline-block; padding: 0 6px; border-radius: 999px; font-size: 10px; border: 1px solid currentColor; color: var(--accent, #2563eb); }
.ops { display: flex; align-items: center; gap: 4px; padding: 4px 6px; border-top: 1px solid var(--border, #f0f0f1); flex-wrap: wrap; }
.mini { font-size: 11px; color: var(--accent, #2563eb); text-decoration: none; }
.mini-btn { font-size: 11px; padding: 1px 6px; border: 1px solid var(--border, #d1d5db); border-radius: 4px; background: transparent; color: var(--accent, #2563eb); cursor: pointer; }
.move-sel { font-size: 11px; padding: 1px 4px; border: 1px solid var(--border, #d1d5db); border-radius: 4px; max-width: 110px; margin-left: auto; }
.fails { margin: 4px 0 0; padding-left: 16px; font-size: 12px; }
</style>
