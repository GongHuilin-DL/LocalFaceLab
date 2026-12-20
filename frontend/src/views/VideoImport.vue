<template>
    <div class="page">
      <h1 class="page-title">视频导入</h1>
  
      <!-- ① 导入视频（异步任务） -->
      <section class="panel">
        <div class="panel-head"><h2>① 导入视频并抽帧</h2></div>
        <div class="panel-body">
          <div class="row">
            <label class="file-btn">
              <input type="file" accept="video/*" @change="onPickVideo" />
              <span>{{ file ? file.name : "选择视频文件" }}</span>
            </label>
            <button class="btn primary" :disabled="!file || importing" @click="importVideo">
              {{ importing ? "处理中…" : "导入并抽帧" }}
            </button>
            <span v-if="importMsg" class="msg">{{ importMsg }}</span>
            <span v-if="importErr" class="msg err">{{ importErr }}</span>
          </div>
          <div class="row params">
            <label class="mini">抽帧间隔(s)<input class="inp num" type="number" min="0.1" step="0.1" v-model.number="intervalS" /></label>
            <label class="mini">最多帧数<input class="inp num" type="number" min="1" max="2000" v-model.number="maxFrames" /></label>
            <label class="mini">每帧人脸<input class="inp num" type="number" min="1" max="20" v-model.number="maxFaces" /></label>
            <label class="mini">起(s)<input class="inp num" type="number" min="0" v-model.number="startS" /></label>
            <label class="mini">止(s)<input class="inp num" type="number" min="0" v-model.number="endS" /></label>
            <label class="mini"><input type="checkbox" v-model="keepVideo" /> 保留视频文件</label>
          </div>
          <div v-if="importing && taskStatus" class="muted task-line">
            任务 <code>{{ taskId }}</code> · status={{ taskStatus.status }} · progress={{ taskStatus.progress ?? "…" }}
            <span v-if="taskStatus.message">· {{ taskStatus.message }}</span>
          </div>
  
          <div class="pool-bar">
            <span class="muted">库内 pending：<b>{{ poolIds.length }}</b> 张</span>
            <button class="btn sm" :disabled="!poolIds.length || clustering" @click="loadPool">
              全部载入为聚类批次
            </button>
            <span class="muted">（不重新导入视频，直接聚类历史 pending）</span>
          </div>
  
          <details class="manual">
            <summary>手动指定样本（粘贴 sample_ids，逗号/空格分隔）</summary>
            <textarea v-model="manualIds" rows="2" class="ta"></textarea>
            <button class="btn sm" @click="applyManualIds">载入批次</button>
          </details>
  
          <div v-if="batchIds.length" class="batch-bar">
            <span>本批待聚类：<b>{{ batchIds.length }}</b> 张</span>
            <button class="btn primary sm" :disabled="clustering" @click="runCluster">
              {{ clustering ? "聚类中…" : clustered ? "重新聚类" : "开始聚类" }}
            </button>
            <button class="btn ghost sm" @click="clearBatch">清空面板（不动库）</button>
          </div>
          <div v-if="clusterErr" class="msg err">{{ clusterErr }}</div>
        </div>
      </section>
  
      <!-- ② 聚类面板（只产出建议；确认入库才改库） -->
      <section class="panel" v-if="clustered">
        <div class="panel-head">
          <h2>② 聚类分组</h2>
          <div class="slider-box">
            <span class="muted" title="两两余弦相似度 ≥ 阈值 归为同簇">阈值</span>
            <input class="range" type="range" min="0.30" max="0.90" step="0.01"
                   v-model.number="threshold" @change="recluster" />
            <b class="mono">{{ threshold.toFixed(2) }}</b>
            <label class="mini">最小簇
              <input class="inp num" type="number" min="1" max="20"
                     v-model.number="minSize" @change="recluster" />
            </label>
          </div>
        </div>
        <div class="panel-body">
          <div class="stats-row" v-if="result">
            <span>样本 <b>{{ result.stats.n_samples }}</b></span>
            <span>簇 <b>{{ result.stats.n_clusters }}</b></span>
            <span>噪声 <b>{{ result.stats.n_noise }}</b></span>
            <span v-if="result.stats.n_missing" class="warn-text">
              缺特征 <b>{{ result.stats.n_missing }}</b>（请先在「身份管理」页执行跨模型迁移）
            </span>
          </div>
          <div v-if="result && result.missing.length" class="missing">
            缺特征样本：<code>{{ result.missing.join("、") }}</code>
          </div>
  
          <div class="group-grid" v-if="localGroups.length">
            <div v-for="g in localGroups" :key="g.uid" class="group-card"
                 :class="{ noise: g.isNoise }">
              <div class="gc-head">
                <span class="gc-title">{{ g.isNoise ? "噪声 / 未分组" : `组 ${g.originLabel}` }}</span>
                <span class="muted">{{ g.samples.length }} 张</span>
                <span v-if="!g.isNoise" class="muted mono">内聚 {{ g.cohesion }}</span>
              </div>
              <div v-if="g.isNoise" class="gc-hint">噪声多为误检：默认丢弃；也可保持待处理，或把样本移入其他组。</div>
              <div class="gc-action">
                <select class="sel" v-model="g.action">
                  <option value="create">新建身份入库</option>
                  <option value="assign">归入已有身份</option>
                  <option value="keep">保持待处理</option>
                  <option value="discard">丢弃</option>
                </select>
                <input v-if="g.action === 'create'" class="inp" v-model.trim="g.displayName"
                       placeholder="身份名称（留空自动编号）" />
                <select v-if="g.action === 'assign'" class="sel" v-model="g.identityId">
                  <option value="">选择身份…</option>
                  <option v-for="it in identities" :key="it.id" :value="it.id">{{ it.display_name }}</option>
                </select>
              </div>
              <div class="thumbs">
                <div v-for="s in g.samples" :key="s.sample_id" class="thumb">
                  <img :src="sampleThumb(s.sample_id)" loading="lazy" alt="" />
                  <select class="move-sel" @change="moveSample(g, s, $event)">
                    <option value="">移动到…</option>
                    <option v-for="t in moveTargets(g)" :key="t.uid" :value="t.uid">{{ t.name }}</option>
                  </select>
                  <span v-if="s.det_score" class="det mono">det {{ s.det_score }}</span>
                </div>
                <span v-if="!g.samples.length" class="empty-tip">已移空</span>
              </div>
            </div>
          </div>
          <div v-else class="empty-tip">
            {{ commitResults ? "本批全部处理完成。" : "没有形成任何分组——可调低阈值后重新聚类" }}
          </div>
  
          <div class="commit-bar">
            <button class="btn primary" :disabled="!actionableCount || committing" @click="commitVideo">
              {{ committing ? "提交中…" : `确认入库（${actionableCount} 组动作）` }}
            </button>
            <span class="muted">仅提交「新建 / 归入 / 丢弃」的组；「保持待处理」不改库</span>
          </div>
          <div v-if="commitErr" class="msg err">{{ commitErr }}</div>
          <div v-if="commitResults" class="results">
            <div v-for="(r, i) in commitResults" :key="i" class="cr-line" :class="r.ok ? 'ok' : 'err'">
              {{ r.ok ? "✓" : "✕" }} {{ r.gname }} · {{ resultText(r) }}
              <span v-if="!r.ok">— {{ r.error }}</span>
            </div>
          </div>
        </div>
      </section>
    </div>
  </template>
  
  <script setup>
  import { ref, computed, onMounted, onBeforeUnmount } from "vue";
  
  /* ===== 接入点集中配置（与后端对齐处只改这里） ===== */
  const AUTH_HEADERS = {};                  // auth_guard 若需鉴权头，与既有页面一致填入
  const API = {
    importVideo: "/api/v1/import/video",
    task: (id) => `/api/v1/tasks/${id}`,
    pendingSamples: "/api/v1/samples?pending=true&limit=1000",
    clusterVideo: "/api/v1/cluster/video",
    clusterVideoCommit: "/api/v1/cluster/video/commit",
  };
  const sampleThumb = (id) => `/api/v1/samples/${id}/aligned`;
  const TERMINAL = new Set(["done", "success", "completed", "complete",
                            "failed", "error", "cancelled", "canceled"]);
  
  async function api(path, { method = "GET", body } = {}) {
    const res = await fetch(path, {
      method,
      headers: { ...AUTH_HEADERS, ...(body !== undefined ? { "Content-Type": "application/json" } : {}) },
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
    if (!res.ok) throw new Error(await errText(res));
    return res.json();
  }
  async function upload(path, fd) {
    const res = await fetch(path, { method: "POST", headers: { ...AUTH_HEADERS }, body: fd });
    if (!res.ok) throw new Error(await errText(res));
    return res.json();
  }
  async function errText(res) {
    let msg = `${res.status} ${res.statusText}`;
    try { const j = await res.json(); if (j?.detail) msg = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail); } catch {}
    return msg;
  }
  
  /* ---------- ① 导入视频 ---------- */
  const file = ref(null);
  const importing = ref(false);
  const importMsg = ref("");
  const importErr = ref("");
  const intervalS = ref(1.0);
  const maxFrames = ref(100);
  const maxFaces = ref(3);
  const startS = ref(0);
  const endS = ref(0);          // 0 = 到片尾（与后端 Form(0.0) 语义一致）
  const keepVideo = ref(false);
  const taskId = ref("");
  const taskStatus = ref(null);
  const manualIds = ref("");
  const batchIds = ref([]);
  const pendingRows = ref([]);
  let pollTimer = null;
  
  function onPickVideo(e) { file.value = e.target.files?.[0] || null; }
  function stopPoll() { if (pollTimer) { clearTimeout(pollTimer); pollTimer = null; } }
  onBeforeUnmount(stopPoll);
  
  async function importVideo() {
    if (!file.value) return;
    importing.value = true; importErr.value = ""; importMsg.value = "上传中…";
    try {
      const fd = new FormData();
      fd.append("video", file.value);
      fd.append("interval_s", String(intervalS.value));
      fd.append("max_frames", String(maxFrames.value));
      fd.append("max_faces_per_frame", String(maxFaces.value));
      fd.append("start_s", String(startS.value));
      fd.append("end_s", String(endS.value));
      fd.append("keep_video", String(keepVideo.value));
      const j = await upload(API.importVideo, fd);
      taskId.value = j.task_id || "";
      const t = await pollTask(j.task_id);
      const st = String(t.status || "").toLowerCase();
      if (st.includes("fail") || st.includes("error") || st.includes("cancel"))
        throw new Error(`抽帧任务失败：${t.message || st}`);
      await loadBatchFrom(t.result);
      if (!batchIds.value.length) {
        importMsg.value = "抽帧完成，但没有取到 pending 样本（检查抽帧参数，或 task.result 字段命名）。";
        return;
      }
      importMsg.value = `抽帧完成：本批 ${batchIds.value.length} 张，正在聚类…`;
      runCluster();
    } catch (e) { importErr.value = e.message; }
    finally { importing.value = false; stopPoll(); }
  }
  
  async function pollTask(id) {
    const deadline = Date.now() + 15 * 60 * 1000;
    while (Date.now() < deadline) {
      const t = await api(API.task(id));
      taskStatus.value = t;
      if (TERMINAL.has(String(t.status || "").toLowerCase())) return t;
      await new Promise((r) => { pollTimer = setTimeout(r, 1500); });
    }
    throw new Error("任务超时（15 分钟），请稍后手动载入 pending 批次");
  }
  
  function extractResult(res) {
    if (!res) return { ids: [] };
    if (typeof res === "string") { try { res = JSON.parse(res); } catch { return { ids: [] }; } }
    const ids = res.sample_ids
      || (Array.isArray(res.samples) ? res.samples.map((s) => s.sample_id || s.id) : [])
      || [];
    return { ids: ids.filter(Boolean) };
  }
  
  async function loadBatchFrom(taskResult) {
    const { ids } = extractResult(taskResult);
    if (ids.length) { setBatch(ids); return; }
    const rows = await api(API.pendingSamples);           // 回退：全量 pending 作为本批
    const arr = Array.isArray(rows) ? rows : (rows.items || []);
    setBatch(arr.map((s) => s.id || s.sample_id).filter(Boolean));
  }
  
  function applyManualIds() {
    const ids = manualIds.value.split(/[\s,，;；]+/).filter(Boolean);
    if (!ids.length) return;
    setBatch(ids);
    importMsg.value = `已载入 ${ids.length} 个样本，正在聚类…`;
    runCluster();
  }
  
  const poolIds = computed(() => pendingRows.value.map((s) => s.id).filter(Boolean));
  async function refreshPendingCount() {
    try {
      const rows = await api(API.pendingSamples);
      pendingRows.value = Array.isArray(rows) ? rows : (rows.items || []);
    } catch (e) { console.warn("pending 列表获取失败：", e); }
  }
  function loadPool() {
    setBatch(poolIds.value);
    importMsg.value = `已载入库内全部 ${batchIds.value.length} 张 pending，正在聚类…`;
    runCluster();
  }
  
  function setBatch(ids) { batchIds.value = [...new Set(ids)].slice(0, 2000); resetCluster(); }
  function clearBatch() { batchIds.value = []; resetCluster(); importMsg.value = ""; }
  function resetCluster() {
    clustered.value = false; result.value = null; localGroups.value = [];
    commitResults.value = null; commitErr.value = ""; clusterErr.value = "";
  }
  
  /* ---------- ② 聚类 ---------- */
  const identities = ref([]);
  const threshold = ref(0.55);
  const minSize = ref(2);
  const clustering = ref(false);
  const clustered = ref(false);
  const clusterErr = ref("");
  const result = ref(null);
  const localGroups = ref([]);
  const committing = ref(false);
  const commitResults = ref(null);
  const commitErr = ref("");
  let uidSeq = 0;
  
  async function loadIdentities() {
    try {
      const j = await api("/api/v1/identities?limit=500");
      identities.value = Array.isArray(j) ? j : (j.items || []);
    } catch (e) { console.warn("身份列表加载失败：", e); }
  }
  
  async function runCluster() {
    if (!batchIds.value.length) return;
    clustering.value = true; clusterErr.value = "";
    try {
      const j = await api(API.clusterVideo, {
        method: "POST",
        body: { sample_ids: batchIds.value,
                similarity_threshold: threshold.value,
                min_cluster_size: minSize.value },
      });
      result.value = j;
      buildGroups(j);
      clustered.value = true;
      commitResults.value = null;
    } catch (e) { clusterErr.value = e.message; }
    finally { clustering.value = false; }
  }
  function recluster() { if (clustered.value) runCluster(); }
  
  function buildGroups(j) {
    uidSeq = 0;
    const info = {};
    for (const g of [...(j.groups || []), ...(j.noise?.size ? [j.noise] : [])])
      for (const s of g.samples || []) info[s.sample_id] = s;
    const mk = (g, isNoise) => ({
      uid: `g${uidSeq++}`, isNoise, originLabel: g.label, cohesion: g.cohesion,
      action: isNoise ? "discard" : "create", displayName: "", identityId: "",
      // 后端每组仅回传前 8 张详情；其余以 sample_id 渲染缩略图（可移动、可入库）
      samples: (g.sample_ids || []).map((id) => info[id] || { sample_id: id, det_score: null }),
    });
    localGroups.value = [
      ...(j.groups || []).map((g) => mk(g, false)),
      ...(j.noise?.size ? [mk(j.noise, true)] : []),
    ];
  }
  
  const moveTargets = (from) =>
    localGroups.value.filter((t) => t.uid !== from.uid)
      .map((t) => ({ uid: t.uid, name: t.isNoise ? "噪声 / 未分组" : `组 ${t.originLabel}` }));
  
  function moveSample(from, s, ev) {
    const uid = ev.target.value;
    ev.target.selectedIndex = 0;
    if (!uid) return;
    const to = localGroups.value.find((t) => t.uid === uid);
    if (!to) return;
    from.samples = from.samples.filter((x) => x.sample_id !== s.sample_id);
    to.samples.push(s);
  }
  
  const actionableCount = computed(() =>
    localGroups.value.filter((g) => g.samples.length &&
      ["create", "assign", "discard"].includes(g.action)).length);
  
  function resultText(r) {
    if (r.action === "create") return `已新建身份，入库 ${r.count} 张`;
    if (r.action === "assign") return `已归入身份，入库 ${r.count} 张`;
    if (r.action === "discard") return `已丢弃 ${r.count} 张`;
    if (r.action === "keep") return "保持待处理";
    return "完成";
  }
  
  async function commitVideo() {
    commitErr.value = "";
    const actable = localGroups.value.filter((g) =>
      g.samples.length && ["create", "assign", "discard"].includes(g.action));
    const groups = actable.map((g) => ({
      action: g.action,
      sample_ids: g.samples.map((s) => s.sample_id),
      display_name: g.action === "create" ? g.displayName || "" : undefined,
      identity_id: g.action === "assign" ? g.identityId : undefined,
    }));
    if (groups.some((g) => g.action === "assign" && !g.identity_id)) {
      commitErr.value = "有「归入已有身份」的组未选择目标身份";
      return;
    }
    if (!groups.length) return;
    committing.value = true;
    try {
      const j = await api(API.clusterVideoCommit, { method: "POST", body: { groups } });
      const results = j.results || [];
      commitResults.value = results.map((r, i) => ({
        ...r,
        gname: actable[i] ? (actable[i].isNoise ? "噪声" : `组 ${actable[i].originLabel}`) : "",
      }));
      const doneSids = [];
      results.forEach((r, i) => { if (r.ok) doneSids.push(...groups[i].sample_ids); });
      const doneSet = new Set(doneSids);
      for (const g of localGroups.value)
        g.samples = g.samples.filter((s) => !doneSet.has(s.sample_id));
      localGroups.value = localGroups.value.filter((g) => g.samples.length);
      batchIds.value = batchIds.value.filter((id) => !doneSet.has(id));
      if (results.some((r) => r.ok)) { loadIdentities(); refreshPendingCount(); }
    } catch (e) { commitErr.value = e.message; }
    finally { committing.value = false; }
  }
  
  onMounted(() => { loadIdentities(); refreshPendingCount(); });
  </script>
  
  <style scoped>
  .page { max-width: 1180px; margin: 0 auto; padding: 16px 20px 64px; }
  .page-title { font-size: 20px; margin: 0 0 14px; color: var(--text, #1f2937); }
  .panel { background: var(--panel, #fff); border: 1px solid var(--border, #e5e7eb);
           border-radius: 10px; margin-bottom: 16px; overflow: hidden; }
  .panel-head { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap;
                gap: 10px; padding: 10px 14px; border-bottom: 1px solid var(--border, #e5e7eb); }
  .panel-head h2 { font-size: 15px; margin: 0; color: var(--text, #1f2937); }
  .panel-body { padding: 12px 14px; }
  .row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  .row.params { margin-top: 8px; }
  .muted { color: var(--muted, #6b7280); font-size: 12px; }
  .mini { font-size: 12px; color: var(--muted, #6b7280); display: inline-flex; align-items: center; gap: 4px; }
  .mono { font-family: ui-monospace, Menlo, Consolas, monospace; font-size: 12px; }
  .btn { border: 1px solid var(--border, #d1d5db); background: var(--panel-2, #f9fafb);
         color: var(--text, #1f2937); border-radius: 6px; padding: 5px 12px; font-size: 13px; cursor: pointer; }
  .btn:hover:not(:disabled) { border-color: var(--accent, #2563eb); color: var(--accent, #2563eb); }
  .btn:disabled { opacity: .5; cursor: not-allowed; }
  .btn.primary { background: var(--accent, #2563eb); border-color: var(--accent, #2563eb); color: #fff; }
  .btn.primary:hover:not(:disabled) { color: #fff; filter: brightness(1.08); }
  .btn.ghost { background: transparent; }
  .btn.sm { padding: 3px 10px; font-size: 12px; }
  .inp { border: 1px solid var(--border, #d1d5db); border-radius: 6px; padding: 5px 8px;
         font-size: 13px; background: var(--panel, #fff); color: var(--text, #1f2937); }
  .inp.num { width: 62px; padding: 3px 5px; }
  .sel { border: 1px solid var(--border, #d1d5db); border-radius: 6px; padding: 4px 6px;
         font-size: 13px; background: var(--panel, #fff); color: var(--text, #1f2937); max-width: 200px; }
  .range { width: 140px; accent-color: var(--accent, #2563eb); }
  .ta { width: 100%; box-sizing: border-box; margin: 6px 0; }
  .msg { font-size: 13px; }
  .msg.err { color: var(--danger, #dc2626); }
  .warn-text { color: var(--warn, #d97706); font-size: 12px; }
  .empty-tip { color: var(--muted, #9ca3af); font-size: 13px; padding: 8px 0; }
  .file-btn { position: relative; display: inline-flex; align-items: center; gap: 8px;
              border: 1px dashed var(--border, #d1d5db); border-radius: 6px; padding: 6px 12px;
              font-size: 13px; cursor: pointer; overflow: hidden; max-width: 320px; }
  .file-btn span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .file-btn input[type="file"] { position: absolute; inset: 0; opacity: 0; cursor: pointer; }
  .task-line { margin-top: 6px; }
  .pool-bar { display: flex; align-items: center; gap: 10px; margin-top: 10px; flex-wrap: wrap; }
  .manual { margin-top: 8px; font-size: 13px; color: var(--muted, #6b7280); }
  .batch-bar { display: flex; align-items: center; gap: 10px; margin-top: 10px; font-size: 13px; }
  .slider-box { display: flex; align-items: center; gap: 8px; }
  .stats-row { display: flex; gap: 16px; align-items: center; flex-wrap: wrap;
               font-size: 13px; color: var(--text, #374151); margin-bottom: 8px; }
  .missing { font-size: 12px; color: var(--warn, #d97706); margin-bottom: 8px; word-break: break-all; }
  .group-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(330px, 1fr)); gap: 12px; }
  .group-card { border: 1px solid var(--border, #e5e7eb); border-radius: 8px; padding: 10px;
                display: flex; flex-direction: column; gap: 8px; }
  .group-card.noise { border-style: dashed; background: var(--panel-2, #fafafa); }
  .gc-head { display: flex; align-items: center; gap: 10px; }
  .gc-title { font-weight: 600; font-size: 13px; }
  .gc-hint { font-size: 12px; color: var(--muted, #6b7280); }
  .gc-action { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
  .thumbs { display: flex; flex-wrap: wrap; gap: 8px; }
  .thumb { width: 84px; }
  .thumb img { width: 84px; height: 84px; object-fit: cover; display: block; border-radius: 6px;
               border: 1px solid var(--border, #e5e7eb); background: #f3f4f6; }
  .move-sel { width: 84px; font-size: 11px; margin-top: 4px; padding: 2px; }
  .det { display: block; font-size: 11px; color: var(--muted, #6b7280); margin-top: 2px; }
  .commit-bar { display: flex; align-items: center; gap: 12px; margin-top: 12px; flex-wrap: wrap; }
  .results { margin-top: 10px; border-top: 1px dashed var(--border, #e5e7eb); padding-top: 8px; }
  .cr-line { font-size: 13px; padding: 2px 0; }
  .cr-line.ok { color: var(--ok, #16a34a); }
  .cr-line.err { color: var(--danger, #dc2626); }
  </style>
  