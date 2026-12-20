<template>
  <div class="page">
    <h1 class="page-title">视频导入</h1>

    <section class="panel">
      <div class="panel-head"><h2>① 选择视频与区间</h2></div>
      <div class="panel-body">
        <div class="row">
          <input type="file" accept="video/*" @change="onFile" />
          <span class="muted small" v-if="file">{{ file.name }} · {{ (file.size / 1048576).toFixed(1) }} MB</span>
        </div>
        <div class="row" style="margin-top: 8px">
          <label class="small">抽帧间隔(秒) <input class="inp-num" type="number" v-model.number="form.interval_s" min="0.1" step="0.1" /></label>
          <label class="small">最大帧数 <input class="inp-num" type="number" v-model.number="form.max_frames" min="1" /></label>
          <label class="small">每帧最多人脸 <input class="inp-num" type="number" v-model.number="form.max_faces_per_frame" min="1" /></label>
          <label class="small"><input type="checkbox" v-model="form.keep_video" /> 保留视频缓存</label>
          <label class="small">起点(秒) <input class="inp-num" type="number" v-model.number="form.start_s" min="0" step="0.1" /></label>
          <label class="small">终点(秒，0=到结尾) <input class="inp-num" type="number" v-model.number="form.end_s" min="0" step="0.1" /></label>
        </div>

        <div class="preview" v-if="videoUrl">
          <video :src="videoUrl" controls preload="metadata" ref="videoEl"
                 @loadedmetadata="onMeta" @timeupdate="onTime"></video>
          <div class="row" style="margin-top: 6px">
            <span class="muted small">播放头 {{ curTime.toFixed(2) }}s / 时长 {{ duration.toFixed(2) }}s</span>
            <button @click="mark('start')">设起点为当前</button>
            <button @click="mark('end')">设终点为当前</button>
            <button @click="form.start_s = 0; form.end_s = 0">清空区间</button>
            <span class="muted small">区间：{{ form.start_s > 0 ? form.start_s + "s" : "开头" }} ~ {{ form.end_s > 0 ? form.end_s + "s" : "结尾" }}</span>
          </div>
        </div>

        <div class="row" style="margin-top: 10px">
          <button class="primary" :disabled="!file || importing || !writable"
                  :title="writable ? '' : 'viewer 只读，导入需要 operator 角色'"
                  @click="startImport">{{ importing ? "已提交，抽帧中…" : "导入并抽帧" }}</button>
          <span class="muted small">样本进「待分配池」（来源 video）；池内待分配：{{ pendingCount }}</span>
        </div>
      </div>
    </section>

    <section class="panel" v-if="taskId">
      <div class="panel-head"><h2>② 任务状态</h2></div>
      <div class="panel-body">
        <div class="task-line">
          <span class="mono small">{{ taskId }}</span>
          <b :class="statusClass(taskLine.status)">{{ taskLine.status }}</b>
          <div class="bar"><div class="fill" :style="{ width: Math.round((taskLine.progress || 0) * 100) + '%' }"></div></div>
          <span class="muted small">{{ taskLine.message }}</span>
          <button class="danger sm" :disabled="canceling || !writable" @click="cancelTask">
            {{ canceling ? "取消中…" : "取消任务" }}
          </button>
        </div>
      </div>
    </section>

    <section class="panel" v-if="importMsg">
      <div class="panel-body">
        <div class="msg" :class="importErr ? 'err' : 'ok'">{{ importMsg }}</div>
      </div>
    </section>

    <section class="panel" v-if="batchIds.length || groups.length">
      <div class="panel-head">
        <h2>③ 批次聚类核查 <span class="muted">本批 {{ batchIds.length }} 张</span></h2>
        <div class="row">
          <button :disabled="clusterBusy || !batchIds.length || !writable"
                  :title="writable ? '' : 'viewer 只读'" @click="runCluster">
            {{ clusterBusy ? "聚类中…" : "开始聚类" }}
          </button>
          <button :disabled="clusterBusy || !groups.length || !writable" @click="commitGroups">
            提交核查（{{ stagedCount }} 组有动作）
          </button>
          <button @click="clearBatch">清空批次</button>
          <button @click="refreshPending">刷新池</button>
        </div>
      </div>
      <div class="panel-body">
        <div class="row">
          <label class="small">相似度阈值 <input class="inp-num" type="number" v-model.number="clusterParams.similarity_threshold" min="0.3" max="0.9" step="0.01" /></label>
          <label class="small">最小组大小 <input class="inp-num" type="number" v-model.number="clusterParams.min_cluster_size" min="2" /></label>
          <span class="muted small">建议制：先逐组确认动作，「提交核查」才真正改库。</span>
        </div>
        <div v-if="clusterMsg" class="msg" :class="clusterErr ? 'err' : 'ok'">{{ clusterMsg }}</div>
        <div v-if="missing.length" class="missing">
          缺特征样本：<code>{{ missing.join("、") }}</code>
          <button class="sm" @click="gotoMigrate">去设置页迁移 →</button>
        </div>

        <div v-for="(g, gi) in groups" :key="gi" class="group">
          <div class="g-head">
            <b>组 {{ gi + 1 }}</b>
            <span class="muted small">{{ g.sample_ids.length }} 张</span>
            <select v-model="g.action" class="sel">
              <option v-if="g.identity_id" value="assign">并入建议身份：{{ g.identity_name || g.identity_id.slice(0, 8) }}</option>
              <option value="assign-pick">并入其它身份…</option>
              <option value="new">新建身份</option>
              <option value="discard">丢弃（不入库）</option>
              <option value="keep">保留待分配（暂不处理）</option>
            </select>
            <select v-if="g.action === 'assign-pick'" v-model="g.target" class="sel">
              <option value="">选择目标身份…</option>
              <option v-for="it in identities" :key="it.id" :value="it.id">{{ it.display_name }}</option>
            </select>
            <input v-if="g.action === 'new'" v-model.trim="g.new_name" placeholder="新身份名称" class="inp" />
          </div>
          <div class="chips">
            <img v-for="sid in g.sample_ids" :key="sid" :src="api.alignedUrl(sid)" loading="lazy" alt="" />
          </div>
        </div>

        <div v-if="singletons.length" class="muted small" style="margin-top: 10px">
          未成组 {{ singletons.length }} 张（保留待分配，稍后可在「待分配池」人工指派）。
        </div>
        <div v-if="!groups.length && !clusterBusy && batchIds.length" class="muted small">
          尚未聚类 —— 点「开始聚类」生成建议组。
        </div>
      </div>
    </section>

    <section class="panel">
      <div class="panel-head">
        <h2>④ 任务历史 <span class="muted">最近 {{ tasks.length }} 条</span></h2>
        <div class="row">
          <button :disabled="tasksLoading" @click="loadTasks">{{ tasksLoading ? "加载中…" : "刷新" }}</button>
        </div>
      </div>
      <div class="panel-body">
        <table class="tbl" v-if="tasks.length">
          <thead><tr><th>任务</th><th>状态</th><th>进度</th><th>信息</th><th>操作</th></tr></thead>
          <tbody>
            <tr v-for="t in tasks" :key="t.id">
              <td class="mono small">{{ t.id.slice(0, 8) }}…<div class="muted">{{ fmtTime(t.created_at) }}</div></td>
              <td><b :class="statusClass(t.status)">{{ t.status }}</b></td>
              <td class="muted small">{{ Math.round((t.progress || 0) * 100) + "%" }}</td>
              <td class="muted small">{{ shortMsg(t) }}</td>
              <td class="ops">
                <button v-if="isLive(t.status)" class="sm" @click="reattach(t)">接入轮询</button>
                <button v-if="isLive(t.status) && writable" class="danger sm" :disabled="canceling"
                        @click="cancelFromHistory(t)">取消</button>
                <button v-if="t.type === 'video_import' && (t.status === 'done' || t.status === 'cancelled')"
                        class="sm" @click="reattachDone(t)">
                  {{ t.status === 'done' ? "载入批次" : "载入已入库部分" }}
                </button>
              </td>
            </tr>
          </tbody>
        </table>
        <div v-else class="muted small">暂无 video_import 任务记录。刷新页面后可用这里找回进行中的任务。</div>
      </div>
    </section>
  </div>
</template>

<script setup>
import { computed, onActivated, onBeforeUnmount, onMounted, ref } from "vue";
import * as api from "../api";
import { canWrite } from "../session";

/* 视频导入：预览/区间抽帧 → 任务轮询（可取消/重连） → 批次聚类核查（建议制提交）。
   批次 15：任务结果自带精确 sample_ids（对账），不再按来源并批；旧任务自动回退。
   批次 18：写操作按角色门禁（后端 auth_guard 兜底 403）。 */
const writable = computed(() => canWrite());

const file = ref(null);
const videoUrl = ref("");
const videoEl = ref(null);
const duration = ref(0);
const curTime = ref(0);
const form = ref({ interval_s: 1.0, max_frames: 100, max_faces_per_frame: 3, start_s: 0, end_s: 0, keep_video: false });

const importing = ref(false);
const taskId = ref("");
const taskLine = ref({ status: "", progress: 0, message: "" });
const canceling = ref(false);
let pollTimer = null;
const importMsg = ref("");
const importErr = ref(false);

const pendingCount = ref(0);
const batchIds = ref([]);
const identities = ref([]);
const clusterBusy = ref(false);
const clusterParams = ref({ similarity_threshold: 0.55, min_cluster_size: 2 });
const groups = ref([]);
const singletons = ref([]);
const missing = ref([]);
const clusterMsg = ref("");
const clusterErr = ref(false);
const tasks = ref([]);
const tasksLoading = ref(false);

const stagedCount = computed(() => groups.value.filter((g) => g.action && g.action !== "keep").length);

function isLive(s) { return ["queued", "running", "cancelling"].includes(String(s)); }
function statusClass(s) {
  if (s === "error") return "err";
  if (s === "cancelled" || s === "cancelling") return "warn";
  return "ok";
}
function fmtTime(s) { return s ? String(s).slice(0, 19).replace("T", " ") : "—"; }
function shortMsg(t) {
  const r = t.result && typeof t.result === "object" ? t.result : {};
  if (t.status === "done") return `帧 ${r.frames_processed ?? "?"} · pending ${r.pending_faces ?? "?"}`;
  if (t.status === "cancelled") return `取消于 ${r.frames_processed ?? "?"} 帧 · 已入库 ${r.pending_faces ?? 0}`;
  return t.message || "";
}

/* ---------- ① 文件与区间 ---------- */
function onFile(e) {
  const f = e.target.files?.[0];
  if (!f) return;
  file.value = f;
  videoUrl.value = URL.createObjectURL(f);
  importMsg.value = ""; importErr.value = false;
}
function onMeta(e) { duration.value = e.target.duration || 0; }
function onTime(e) { curTime.value = e.target.currentTime || 0; }
function mark(kind) {
  const v = Number(curTime.value.toFixed(2));
  if (kind === "start") form.value.start_s = v;
  else form.value.end_s = v;
}

/* ---------- 提交与轮询 ---------- */
async function startImport() {
  if (!file.value || importing.value) return;
  if (form.value.end_s > 0 && form.value.end_s <= form.value.start_s) {
    importErr.value = true; importMsg.value = "终点必须大于起点"; return;
  }
  importing.value = true; importErr.value = false; importMsg.value = "";
  try {
    const fd = new FormData();
    fd.append("video", file.value, file.value.name);
    fd.append("interval_s", String(form.value.interval_s || 1));
    fd.append("max_frames", String(form.value.max_frames || 100));
    fd.append("max_faces_per_frame", String(form.value.max_faces_per_frame || 3));
    fd.append("start_s", String(form.value.start_s || 0));
    fd.append("end_s", String(form.value.end_s || 0));
    fd.append("keep_video", String(!!form.value.keep_video));
    const j = await api.postForm("/import/video", fd);
    taskId.value = j.task_id;
    taskLine.value = { status: "queued", progress: 0, message: "已提交" };
    importMsg.value = "任务已提交，抽帧进行中…（可关页，任务继续；历史里可重连）";
    startPolling();
    loadTasks();
  } catch (e) { importErr.value = true; importMsg.value = "提交失败：" + e.message; }
  finally { importing.value = false; }
}
function startPolling() {
  if (pollTimer) clearInterval(pollTimer);
  pollTimer = setInterval(pollTask, 1500);
}
async function pollTask() {
  if (!taskId.value) return;
  try {
    const t = await api.get(`/tasks/${taskId.value}`);
    taskLine.value = { status: t.status, progress: t.progress, message: t.message };
    if (["done", "error", "cancelled"].includes(t.status)) {
      clearInterval(pollTimer); pollTimer = null;
      const id = taskId.value;
      await finishImport(t);
      if (taskId.value === id) taskId.value = "";
      loadTasks();
    }
  } catch { /* 轮询失败静默重试 */ }
}
async function cancelTask() {
  if (!taskId.value || canceling.value) return;
  canceling.value = true;
  try {
    const j = await api.postJSON(`/tasks/${taskId.value}/cancel`, {});
    importMsg.value = j.message || "已请求取消";
  } catch (e) { importErr.value = true; importMsg.value = "取消失败：" + e.message; }
  finally { canceling.value = false; }
}

/* ---------- 结果与批次 ---------- */
async function fetchPendingIds(taskResult) {
  // 任务结果自带精确 sample_ids → 直接对账；旧任务/空结果回退为 video 来源并批
  const ids = Array.isArray(taskResult?.sample_ids) ? taskResult.sample_ids.filter(Boolean) : [];
  if (ids.length) return ids;
  const rows = await api.get("/samples?pending=true&limit=1000");
  const arr = Array.isArray(rows) ? rows : (rows.items || []);
  const vids = arr.filter((s) => s.source_type === "video");
  return (vids.length ? vids : arr).map((s) => s.id || s.sample_id).filter(Boolean);
}

async function finishImport(t) {
  let r = t.result || {};
  if (typeof r === "string") { try { r = JSON.parse(r); } catch { r = {}; } }
  if (t.status === "error") {
    importErr.value = true;
    importMsg.value = `抽帧任务失败：${t.message || "未知错误"}`;
    refreshPending();
    return;
  }
  if (t.status === "cancelled" || r.cancelled) {
    const ids = Array.isArray(r.sample_ids) ? r.sample_ids.filter(Boolean) : [];
    if (!ids.length && !r.frames_processed) {
      importMsg.value = "该任务取消于开始前，没有已入库样本";   // 排队期取消（task_service 已补齐空对账）
      refreshPending();
      return;
    }
    importMsg.value = `已取消：保留已入库部分（帧 ${r.frames_processed ?? "?"} · pending ${r.pending_faces ?? "?"}）`;
    await setBatch(ids.length ? ids : await fetchPendingIds(r));
    refreshPending();
    if (batchIds.value.length) importMsg.value += ` — 已载入 ${batchIds.value.length} 张，可点「开始聚类」`;
    return;
  }
  importMsg.value = `导入完成：帧 ${r.frames_processed ?? "?"} · pending ${r.pending_faces ?? "?"} · 质量拒绝 ${r.rejected ?? 0} · 去重 ${r.duplicates ?? 0}`;
  await setBatch(await fetchPendingIds(r));
  refreshPending();
  if (missing.value.length) importMsg.value += "；有缺特征样本，请先到设置页迁移";
}
async function setBatch(ids) {
  batchIds.value = ids;
  groups.value = []; singletons.value = []; missing.value = []; clusterMsg.value = "";
  if (ids.length) loadIdentities();
}
function clearBatch() {
  batchIds.value = []; groups.value = []; singletons.value = []; missing.value = [];
  clusterMsg.value = ""; importMsg.value = "";
}
async function refreshPending() {
  try {
    const rows = await api.get("/samples?pending=true&limit=1000");
    const arr = Array.isArray(rows) ? rows : (rows.items || []);
    pendingCount.value = arr.length;
  } catch {}
}

/* ---------- 聚类核查 ---------- */
function normGroup(g) {
  const ids = Array.isArray(g.sample_ids) ? g.sample_ids
    : Array.isArray(g.samples) ? g.samples.map((s) => (typeof s === "string" ? s : s.sample_id || s.id)) : [];
  return {
    sample_ids: ids.filter(Boolean),
    identity_id: g.identity_id || "",
    identity_name: g.identity_name || "",
    action: g.identity_id ? "assign" : "new",
    target: "",
    new_name: g.identity_name || "",
  };
}
async function runCluster() {
  if (!batchIds.value.length || clusterBusy.value) return;
  clusterBusy.value = true; clusterMsg.value = ""; clusterErr.value = false;
  try {
    const res = await api.postJSON("/cluster/video", {
      sample_ids: batchIds.value,
      similarity_threshold: clusterParams.value.similarity_threshold,
      min_cluster_size: clusterParams.value.min_cluster_size,
    });
    groups.value = (res.groups || []).map(normGroup);
    const single = (res.singletons || []).map((s) => (typeof s === "string" ? s : s.sample_id || s.id)).filter(Boolean);
    singletons.value = single;
    missing.value = (res.missing || []).map((s) => (typeof s === "string" ? s : s.sample_id || s.id)).filter(Boolean);
    clusterMsg.value = groups.value.length
      ? `聚类完成：${groups.value.length} 组 · 未成组 ${singletons.value.length} 张 —— 逐组确认动作后提交`
      : "没有聚出组（样本彼此相似度不足），可保留待分配后人工指派";
    if (missing.value.length) clusterMsg.value += `；缺特征 ${missing.value.length} 张`;
  } catch (e) { clusterErr.value = true; clusterMsg.value = "聚类失败：" + e.message; }
  finally { clusterBusy.value = false; }
}
async function commitGroups() {
  const payload = [];
  for (const g of groups.value) {
    if (!g.action || g.action === "keep") continue;
    if (g.action === "assign-pick" && !g.target) { clusterErr.value = true; clusterMsg.value = "有组选了「并入其它身份」但未选目标"; return; }
    if (g.action === "new" && !g.new_name) { clusterErr.value = true; clusterMsg.value = "有组选了「新建身份」但未填名称"; return; }
    payload.push({
      action: g.action === "assign-pick" ? "assign" : g.action,
      sample_ids: g.sample_ids,
      target_identity_id: g.action === "assign" ? g.identity_id : (g.action === "assign-pick" ? g.target : undefined),
      new_name: g.action === "new" ? g.new_name : undefined,
    });
  }
  if (!payload.length) { clusterMsg.value = "没有要提交的动作"; return; }
  if (!confirm(`提交 ${payload.length} 组核查动作？提交后即改库（身份库/待分配池可见）。`)) return;
  clusterBusy.value = true; clusterErr.value = false;
  try {
    const res = await api.postJSON("/cluster/video/commit", { groups: payload });
    const fails = (res.results || []).filter((x) => x && x.error);
    clusterMsg.value = `提交完成：${payload.length} 组` + (fails.length ? `，失败 ${fails.length}（${fails[0].error}）` : "");
    clearBatch();
    refreshPending();
  } catch (e) { clusterErr.value = true; clusterMsg.value = "提交失败：" + e.message; }
  finally { clusterBusy.value = false; }
}
function gotoMigrate() { window.dispatchEvent(new CustomEvent("facelab:goto", { detail: "set" })); }

/* ---------- 任务历史 ---------- */
async function loadTasks() {
  tasksLoading.value = true;
  try {
    const rows = await api.get("/tasks?limit=20");
    tasks.value = (Array.isArray(rows) ? rows : []).filter((t) => t.type === "video_import");
  } catch {} finally { tasksLoading.value = false; }
}
function reattach(t) {
  taskId.value = t.id;
  taskLine.value = { status: t.status, progress: t.progress, message: t.message };
  importMsg.value = "已接入该任务的轮询（进度见「任务状态」）";
  startPolling();
}
async function reattachDone(t) {
  try { await finishImport(t); }
  catch (e) { importErr.value = true; importMsg.value = "载入批次失败：" + e.message; }
}
async function cancelFromHistory(t) {
  if (canceling.value) return;
  canceling.value = true;
  try { await api.postJSON(`/tasks/${t.id}/cancel`, {}); await loadTasks(); }
  catch (e) { alert("取消失败：" + e.message); }
  finally { canceling.value = false; }
}
async function loadIdentities() {
  try { identities.value = await api.get("/identities?limit=200"); } catch {}
}

onMounted(() => { loadTasks(); refreshPending(); });
onActivated(() => { loadTasks(); });
onBeforeUnmount(() => { if (pollTimer) clearInterval(pollTimer); });
</script>

<style scoped>
.page { max-width: 1080px; margin: 0 auto; padding: 16px 20px 64px; }
.page-title { font-size: 20px; margin: 0 0 14px; }
.panel { background: var(--panel, #fff); border: 1px solid var(--border, #e5e7eb); border-radius: 10px; margin-bottom: 16px; overflow: hidden; }
.panel-head { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 10px; padding: 10px 14px; border-bottom: 1px solid var(--border, #e5e7eb); }
.panel-head h2 { font-size: 15px; margin: 0; }
.panel-body { padding: 12px 14px; }
.row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.muted { color: var(--muted, #6b7280); font-size: 12px; }
.small { font-size: 12px; }
.mono { font-family: ui-monospace, Menlo, Consolas, monospace; }
.inp { border: 1px solid var(--border, #d1d5db); border-radius: 6px; padding: 5px 8px; font-size: 13px; }
.inp-num { width: 84px; border: 1px solid var(--border, #d1d5db); border-radius: 6px; padding: 3px 6px; font-size: 12px; }
.sel { border: 1px solid var(--border, #d1d5db); border-radius: 6px; padding: 4px 6px; font-size: 13px; }
button { border: 1px solid var(--border, #d1d5db); background: var(--panel-2, #f9fafb); color: var(--text, #1f2937); border-radius: 6px; padding: 5px 12px; font-size: 13px; cursor: pointer; }
button:hover:not(:disabled) { border-color: var(--accent, #2563eb); color: var(--accent, #2563eb); }
button:disabled { opacity: .5; cursor: not-allowed; }
button.primary { background: var(--accent, #2563eb); border-color: var(--accent, #2563eb); color: #fff; }
button.primary:hover:not(:disabled) { filter: brightness(1.08); color: #fff; }
button.danger { color: var(--danger, #dc2626); border-color: var(--danger, #dc2626); background: transparent; }
button.sm { padding: 2px 8px; font-size: 12px; }
.preview video { width: 100%; max-height: 420px; border-radius: 8px; background: #000; }
.task-line { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.bar { flex: 1; min-width: 160px; height: 8px; border-radius: 999px; background: var(--panel-2, #f3f4f6); overflow: hidden; }
.fill { height: 100%; background: var(--accent, #2563eb); transition: width .4s; }
.msg { font-size: 13px; }
.msg.err, .err { color: var(--danger, #dc2626); }
.msg.ok, .ok { color: var(--ok, #16a34a); }
.missing { border: 1px dashed var(--warn, #d97706); border-radius: 8px; padding: 8px 10px; font-size: 12px; color: var(--warn, #d97706); margin: 8px 0; }
.group { border: 1px solid var(--border, #e5e7eb); border-radius: 8px; padding: 8px 10px; margin-top: 10px; }
.g-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-bottom: 6px; }
.chips { display: flex; flex-wrap: wrap; gap: 6px; }
.chips img { width: 72px; height: 72px; object-fit: cover; border-radius: 6px; border: 1px solid var(--border, #e5e7eb); }
.tbl { width: 100%; border-collapse: collapse; font-size: 13px; }
.tbl th, .tbl td { border-bottom: 1px solid var(--border, #e5e7eb); padding: 6px 8px; text-align: left; vertical-align: top; }
.ops { white-space: nowrap; }
.ops button { margin-right: 4px; }
</style>
