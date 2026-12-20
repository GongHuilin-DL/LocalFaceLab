<template>
    <div class="page">
      <h1 class="page-title">身份管理 · 全库核查</h1>
  
      <!-- ① 身份列表 -->
      <section class="panel">
        <div class="panel-head">
          <h2>① 身份列表（{{ identities.length }}）</h2>
          <div class="row">
            <input class="inp" v-model.trim="q" placeholder="搜索名称…" />
            <input class="inp" v-model.trim="newName" placeholder="新身份名称" @keyup.enter="createIdentity" />
            <button class="btn primary sm" :disabled="!newName || creating" @click="createIdentity">新建</button>
          </div>
        </div>
        <div class="panel-body">
          <div v-if="listErr" class="msg err">{{ listErr }}</div>
          <div v-if="!filteredIdentities.length" class="empty-tip">暂无身份</div>
          <table class="tbl" v-else>
            <thead><tr><th>名称</th><th>样本数</th><th style="width: 220px">操作</th></tr></thead>
            <tbody>
              <tr v-for="it in filteredIdentities" :key="it.id" :class="{ expanded: expandedId === it.id }">
                <td>
                  <template v-if="renamingId === it.id">
                    <input class="inp sm rename" v-model.trim="renameText" @keyup.enter="saveRename(it)" />
                    <button class="btn sm" @click="saveRename(it)">保存</button>
                    <button class="btn ghost sm" @click="renamingId = ''">取消</button>
                  </template>
                  <span v-else class="name" @click="toggleExpand(it)">{{ it.display_name }}</span>
                </td>
                <td class="mono">{{ it.sample_count ?? "—" }}</td>
                <td>
                  <div class="ops">
                    <button class="btn ghost sm" @click="toggleExpand(it)">{{ expandedId === it.id ? "收起" : "样本" }}</button>
                    <button class="btn ghost sm" @click="startRename(it)">重命名</button>
                    <button class="btn danger sm" @click="removeIdentity(it)">删除</button>
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
          <div v-if="expandedId" class="expand-box">
            <div v-if="expandLoading" class="muted">加载中…</div>
            <div v-else-if="expandSamples.length" class="thumbs">
              <div v-for="s in expandSamples" :key="s.id" class="thumb">
                <img :src="thumbOf(s)" loading="lazy" alt="" />
                <span class="tag">{{ s.status || "" }}</span>
              </div>
            </div>
            <div v-else class="empty-tip">该身份下没有样本</div>
          </div>
        </div>
      </section>
  
      <!-- ② 全库聚类核查 -->
      <section class="panel">
        <div class="panel-head">
          <h2>② 全库聚类核查（只产出建议，不改库）</h2>
          <div class="row">
            <span class="muted">阈值</span>
            <input class="range" type="range" min="0.30" max="0.90" step="0.01"
                   v-model.number="threshold" @change="reclusterIfDone" />
            <b class="mono">{{ threshold.toFixed(2) }}</b>
            <label class="mini">最小簇
              <input class="inp num" type="number" min="1" max="20" v-model.number="minSize" @change="reclusterIfDone" />
            </label>
            <select class="sel sm" v-model="scopeIdentityId">
              <option value="">全库</option>
              <option v-for="it in identities" :key="it.id" :value="it.id">{{ it.display_name }}</option>
            </select>
            <button class="btn primary sm" :disabled="running" @click="runCluster">
              {{ running ? "核查中…" : clustered ? "重新核查" : "开始核查" }}
            </button>
          </div>
        </div>
        <div class="panel-body">
          <div v-if="runErr" class="msg err">{{ runErr }}</div>
  
          <template v-if="clustered && result">
            <div class="stats-row">
              <span>样本 <b>{{ result.stats.n_samples }}</b></span>
              <span>簇 <b>{{ result.stats.n_clusters }}</b></span>
              <span>噪声 <b>{{ result.stats.n_noise }}</b></span>
              <span v-if="result.stats.n_missing" class="warn-text">缺特征 <b>{{ result.stats.n_missing }}</b></span>
              <button v-if="highlightLabels.length" class="btn ghost sm" @click="highlightLabels = []">清除定位</button>
            </div>
  
            <div class="sub-title">合并建议（小身份并入大身份；「应用」仅加入待执行清单）</div>
            <div v-if="!visibleSuggestions.length" class="empty-tip">无合并建议 ✓</div>
            <div v-else>
              <div v-for="sg in visibleSuggestions" :key="sgKey(sg)" class="sug-item">
                <div class="sug-main">
                  <span class="badge merge">合并</span>
                  <b>{{ nameOf(sg.src_identity_id) }}</b>
                  <span class="muted">→</span>
                  <b>{{ nameOf(sg.dst_identity_id) }}</b>
                  <span class="muted mono">score {{ sg.score }}</span>
                  <span class="flex1"></span>
                  <button class="btn primary sm" :disabled="isStaged(sg)" @click="applySuggestion(sg)">
                    {{ isStaged(sg) ? "已在清单" : "应用" }}
                  </button>
                  <button class="btn ghost sm" @click="dismissSuggestion(sg)">忽略</button>
                </div>
                <div class="muted sug-reason">{{ sg.reason }}</div>
              </div>
            </div>
  
            <div class="sub-title">散落提示（同一身份样本分布多组；拆分需人工看图判断）</div>
            <div v-if="!(result.split_hints || []).length" class="empty-tip">无散落提示 ✓</div>
            <div v-else>
              <div v-for="h in result.split_hints" :key="h.identity_id" class="sug-item">
                <div class="sug-main">
                  <span class="badge split">散落</span>
                  <b>{{ h.display_name }}</b>
                  <span class="muted">样本分布在组 {{ h.group_labels.join(" / ") }}</span>
                  <span class="flex1"></span>
                  <button class="btn ghost sm" @click="locateHint(h)">定位相关组</button>
                </div>
                <div class="hint-thumbs">
                  <span v-for="sec in hintSections(h)" :key="sec.label" class="hint-sec">
                    <span class="muted">组{{ sec.label }} × {{ sec.count }}</span>
                    <img v-for="s in sec.samples" :key="s.sample_id" class="mini-thumb"
                         :src="sampleThumb(s.sample_id)" loading="lazy" alt="" />
                  </span>
                </div>
              </div>
            </div>
  
            <div class="sub-title" id="groups-anchor">分组明细（勾选样本 → 移动 / 新建收纳 / 丢弃，均先进入待执行清单）</div>
            <div class="group-grid">
              <div v-for="g in localGroups" :key="g.uid" class="group-card"
                   :class="{ noise: g.isNoise, hl: highlightLabels.includes(g.label) }">
                <div class="gc-head">
                  <span class="gc-title">{{ g.isNoise ? "噪声 / 未分组" : `组 ${g.label}` }}</span>
                  <span class="muted">{{ g.samples.length }} 张</span>
                  <span v-if="g.cohesion !== null" class="muted mono">内聚 {{ g.cohesion }}</span>
                  <span v-if="g.conflict" class="badge conflict">混入多人</span>
                </div>
                <div class="breakdown" v-if="g.breakdown.length">
                  <span v-for="p in g.breakdown" :key="p.identity_id" class="bd-chip"
                        :class="{ dim: p.count === 1 && g.breakdown.length > 1 }">
                    {{ p.display_name }} ×{{ p.count }}
                  </span>
                </div>
                <div class="gc-toolbar">
                  <label class="mini"><input type="checkbox" :checked="allChecked(g)" @change="toggleAll(g, $event)" /> 全选</label>
                  <span class="mini">已选 {{ checkedCount(g) }}</span>
                  <select class="sel sm" v-model="g.moveTarget">
                    <option value="">移动到身份…</option>
                    <option v-for="it in identities" :key="it.id" :value="it.id">{{ it.display_name }}</option>
                  </select>
                  <button class="btn sm" :disabled="!checkedCount(g) || !g.moveTarget" @click="stageMove(g)">移动</button>
                  <input class="inp sm" v-model.trim="g.newName" placeholder="新身份名" />
                  <button class="btn sm" :disabled="!checkedCount(g)" @click="stageCreate(g)">新建收纳</button>
                  <button class="btn danger sm" :disabled="!checkedCount(g)" @click="stageDiscard(g)">丢弃</button>
                </div>
                <div class="thumbs">
                  <div v-for="s in g.samples" :key="s.sample_id" class="thumb" :class="{ staged: s.staged }">
                    <img :src="sampleThumb(s.sample_id)" loading="lazy" alt="" />
                    <label class="pick"><input type="checkbox" v-model="s.checked" :disabled="s.staged" /></label>
                    <span v-if="s.identity_id" class="tag">{{ nameOf(s.identity_id) }}</span>
                    <span v-else-if="!g.isNoise" class="tag">?</span>
                  </div>
                </div>
              </div>
            </div>
          </template>
          <div v-else class="empty-tip">点击「开始核查」对全库 active 样本聚类（使用当前激活管线的向量空间）</div>
        </div>
      </section>
  
      <!-- ③ 待执行清单（唯一改库入口） -->
      <section class="panel">
        <div class="panel-head">
          <h2>③ 待执行清单（{{ staged.length }}）</h2>
          <button class="btn primary sm" :disabled="!staged.length || committing" @click="executeStaged">
            {{ committing ? "执行中…" : `执行 ${staged.length} 个动作` }}
          </button>
        </div>
        <div class="panel-body">
          <div v-if="autoNote" class="msg okmsg">{{ autoNote }}</div>
          <div v-if="!staged.length" class="empty-tip">清单为空——在上方「应用」建议或在分组明细中编排动作</div>
          <div v-else class="staged-list">
            <div v-for="s in staged" :key="s.uid" class="staged-item">
              <span class="badge" :class="s.action">{{ actionLabel(s.action) }}</span>
              <span class="flex1">{{ s.desc }}</span>
              <button class="btn ghost sm" :disabled="committing" @click="unstage(s)">移除</button>
            </div>
          </div>
          <div v-if="execError" class="msg err">{{ execError }}</div>
          <div v-if="execResults" class="results">
            <div v-for="(r, i) in execResults" :key="i" class="cr-line" :class="r.ok ? 'ok' : 'err'">
              {{ r.ok ? "✓" : "✕" }} {{ r.desc }}
              <span v-if="r.ok && r.action === 'merge'">（迁移 {{ r.moved_samples }} 张样本）</span>
              <span v-if="r.ok && r.action !== 'merge'">（{{ r.count }} 张）</span>
              <span v-if="!r.ok">— {{ r.error }}</span>
            </div>
          </div>
        </div>
      </section>
  
      <!-- ④ 跨模型特征迁移 -->
      <section class="panel">
        <div class="panel-head">
          <h2>④ 跨模型特征迁移（reextract）</h2>
          <div class="row">
            <input class="inp" v-model.trim="rePipe" list="pipeline-list" placeholder="管线名，如 magface_r100_scrfd" />
            <datalist id="pipeline-list"><option value="magface_r100_scrfd" /></datalist>
            <label class="mini"><input type="checkbox" v-model="reOverwrite" /> 覆盖已有特征</label>
            <button class="btn sm" :disabled="reRunning" @click="runReextract">{{ reRunning ? "迁移中…" : "执行迁移" }}</button>
          </div>
        </div>
        <div class="panel-body">
          <div class="muted">切换嵌入模型后先迁移旧数据，再做全库核查；迁移成功后自动复查聚类。</div>
          <div v-if="reMsg" class="msg" :class="reErr ? 'err' : 'okmsg'">{{ reMsg }}</div>
          <div v-if="reResult && reResult.failed.length" class="results">
            <div v-for="(f, i) in reResult.failed" :key="i" class="cr-line err">✕ {{ f.sample_id }} — {{ f.error }}</div>
          </div>
        </div>
      </section>
    </div>
  </template>
  
  <script setup>
  import { ref, computed, onMounted } from "vue";
  
  /* ===== 接入点集中配置（与后端对齐处只改这里） ===== */
  const AUTH_HEADERS = {};                  // auth_guard 若需鉴权头，与既有页面一致填入
  const API = {
    identitiesList: "/api/v1/identities?limit=500",
    identitiesBase: "/api/v1/identities",
    identity: (id) => `/api/v1/identities/${id}`,
    clusterGlobal: "/api/v1/cluster/global",
    clusterGlobalCommit: "/api/v1/cluster/global/commit",
    reextract: "/api/v1/admin/reextract",   // ← 按 admin 路由实际前缀核对
  };
  const sampleThumb = (id) => `/api/v1/samples/${id}/aligned`;
  
  async function api(path, { method = "GET", body } = {}) {
    const res = await fetch(path, {
      method,
      headers: { ...AUTH_HEADERS, ...(body !== undefined ? { "Content-Type": "application/json" } : {}) },
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
    if (!res.ok) {
      let msg = `${res.status} ${res.statusText}`;
      try { const j = await res.json(); if (j?.detail) msg = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail); } catch {}
      throw new Error(msg);
    }
    return res.json();
  }
  const thumbOf = (s) => s.aligned_url || s.image_url || sampleThumb(s.id || s.sample_id);
  
  /* ---------- ① 身份列表 ---------- */
  const identities = ref([]);
  const q = ref("");
  const newName = ref("");
  const creating = ref(false);
  const listErr = ref("");
  const expandedId = ref("");
  const expandSamples = ref([]);
  const expandLoading = ref(false);
  const renamingId = ref("");
  const renameText = ref("");
  
  const filteredIdentities = computed(() => {
    const k = q.value.toLowerCase();
    return k ? identities.value.filter((it) => (it.display_name || "").toLowerCase().includes(k))
             : identities.value;
  });
  
  async function loadIdentities() {
    try {
      const j = await api(API.identitiesList);
      identities.value = Array.isArray(j) ? j : (j.items || []);
      if (expandedId.value && !identities.value.some((x) => x.id === expandedId.value)) {
        expandedId.value = ""; expandSamples.value = [];       // 身份已被合并/删除 → 收起
      }
    } catch (e) { listErr.value = e.message; }
  }
  
  async function createIdentity() {
    if (!newName.value) return;
    creating.value = true; listErr.value = "";
    try {
      await api(API.identitiesBase, { method: "POST", body: { display_name: newName.value } });
      newName.value = "";
      await loadIdentities();
    } catch (e) { listErr.value = e.message; }
    finally { creating.value = false; }
  }
  
  async function toggleExpand(it) {
    if (expandedId.value === it.id) { expandedId.value = ""; expandSamples.value = []; return; }
    expandedId.value = it.id; expandSamples.value = []; expandLoading.value = true;
    try {
      const j = await api(API.identity(it.id));               // {identity, samples}
      expandSamples.value = (j.samples || []).map((s) => ({ ...s, id: s.id || s.sample_id }));
    } catch (e) { listErr.value = e.message; }
    finally { expandLoading.value = false; }
  }
  
  function startRename(it) { renamingId.value = it.id; renameText.value = it.display_name; }
  async function saveRename(it) {
    listErr.value = "";
    try {
      await api(API.identity(it.id), { method: "PUT", body: { display_name: renameText.value } });
      renamingId.value = "";
      await loadIdentities();
    } catch (e) { listErr.value = e.message; }
  }
  async function removeIdentity(it) {
    if (!confirm(`删除身份「${it.display_name}」？其下样本将一并处理，不可恢复。`)) return;
    listErr.value = "";
    try { await api(API.identity(it.id), { method: "DELETE" }); await loadIdentities(); }
    catch (e) { listErr.value = e.message; }
  }
  
  /* ---------- ② 全库核查 ---------- */
  const threshold = ref(0.55);
  const minSize = ref(2);
  const scopeIdentityId = ref("");
  const running = ref(false);
  const clustered = ref(false);
  const runErr = ref("");
  const result = ref(null);
  const localGroups = ref([]);
  const highlightLabels = ref([]);
  let uidSeq = 0;
  
  async function runCluster() {
    running.value = true; runErr.value = "";
    try {
      const body = { similarity_threshold: threshold.value, min_cluster_size: minSize.value };
      if (scopeIdentityId.value) body.identity_ids = [scopeIdentityId.value];
      const j = await api(API.clusterGlobal, { method: "POST", body });
      result.value = j;
      buildGroups(j);
      for (const s of staged.value) if (s.payload.sample_ids) markStaged(s.payload.sample_ids);
      clustered.value = true;
      highlightLabels.value = [];
    } catch (e) { runErr.value = e.message; }
    finally { running.value = false; }
  }
  function reclusterIfDone() { if (clustered.value) runCluster(); }
  
  function buildGroups(j) {
    uidSeq = 0;
    const info = {};
    for (const g of [...(j.groups || []), ...(j.noise?.size ? [j.noise] : [])])
      for (const s of g.samples || []) info[s.sample_id] = s;
    const mk = (g, isNoise) => ({
      uid: `g${uidSeq++}`, label: g.label, isNoise,
      cohesion: typeof g.cohesion === "number" ? g.cohesion : null,
      conflict: !!g.conflict, breakdown: g.identity_breakdown || [],
      moveTarget: "", newName: "",
      samples: (g.sample_ids || []).map((id) => ({
        ...(info[id] || { sample_id: id, identity_id: null }),   // 前 8 张外无详情 → 身份角标显示 ?
        checked: false, staged: false,
      })),
    });
    localGroups.value = [
      ...(j.groups || []).map((g) => mk(g, false)),
      ...(j.noise?.size ? [mk(j.noise, true)] : []),
    ];
  }
  
  const nameMap = computed(() => {
    const m = {};
    for (const it of identities.value) m[it.id] = it.display_name;
    const r = result.value;
    if (r) {
      for (const h of r.split_hints || []) m[h.identity_id] = h.display_name;
      for (const g of r.groups || [])
        for (const p of g.identity_breakdown || []) m[p.identity_id] = p.display_name;
    }
    return m;
  });
  const nameOf = (id) => nameMap.value[id] || id;
  
  function hintSections(h) {
    const out = [];
    for (const g of result.value?.groups || []) {
      const bd = (g.identity_breakdown || []).find((p) => p.identity_id === h.identity_id);
      if (!bd) continue;
      const ss = (g.samples || []).filter((s) => s.identity_id === h.identity_id).slice(0, 4);
      out.push({ label: g.label, count: bd.count, samples: ss });
    }
    return out;
  }
  function locateHint(h) {
    highlightLabels.value = [...h.group_labels];
    document.getElementById("groups-anchor")?.scrollIntoView({ behavior: "smooth", block: "start" });
  }
  
  /* ---------- 选择与编排（纯前端内存，不落库） ---------- */
  const checkedCount = (g) => g.samples.filter((s) => s.checked).length;
  const allChecked = (g) => {
    const c = g.samples.filter((s) => !s.staged);
    return c.length > 0 && c.every((s) => s.checked);
  };
  function toggleAll(g, e) {
    const v = e.target.checked;
    g.samples.forEach((s) => { if (!s.staged) s.checked = v; });
  }
  const checkedSids = (g) => g.samples.filter((s) => s.checked && !s.staged).map((s) => s.sample_id);
  const clearChecked = (g) => g.samples.forEach((s) => { s.checked = false; });
  
  let stageSeq = 0;
  const staged = ref([]);
  function stage(action, payload, desc) {
    const key = JSON.stringify(payload);
    if (staged.value.some((x) => x.key === key)) return;      // 完全相同去重
    staged.value.push({ uid: `a${stageSeq++}`, key, action, payload, desc });
  }
  function unstage(item) {
    staged.value = staged.value.filter((x) => x.uid !== item.uid);
    if (item.payload.sample_ids) unmarkStaged(item.payload.sample_ids);
  }
  function markStaged(sids) {
    const set = new Set(sids);
    for (const g of localGroups.value)
      for (const s of g.samples) if (set.has(s.sample_id)) s.staged = true;
  }
  function unmarkStaged(sids) {
    const set = new Set(sids);
    for (const g of localGroups.value)
      for (const s of g.samples) if (set.has(s.sample_id)) s.staged = false;
  }
  
  function stageMove(g) {
    const sids = checkedSids(g);
    if (!sids.length || !g.moveTarget) return;
    stage("move", { action: "move", identity_id: g.moveTarget, sample_ids: sids },
          `移动 ${sids.length} 张 → 「${nameOf(g.moveTarget)}」（来自${g.isNoise ? "噪声" : `组 ${g.label}`}）`);
    markStaged(sids); clearChecked(g);
  }
  function stageCreate(g) {
    const sids = checkedSids(g);
    if (!sids.length) return;
    const nm = g.newName || "未命名身份";
    stage("create", { action: "create", display_name: nm, sample_ids: sids },
          `新建身份「${nm}」收纳 ${sids.length} 张`);
    markStaged(sids); clearChecked(g); g.newName = "";
  }
  function stageDiscard(g) {
    const sids = checkedSids(g);
    if (!sids.length) return;
    stage("discard", { action: "discard", sample_ids: sids },
          `丢弃 ${sids.length} 张（来自${g.isNoise ? "噪声" : `组 ${g.label}`}）`);
    markStaged(sids); clearChecked(g);
  }
  
  /* ---------- 建议 ---------- */
  const dismissed = ref([]);
  const sgKey = (sg) => `${sg.src_identity_id}->${sg.dst_identity_id}`;
  const visibleSuggestions = computed(() =>
    (result.value?.suggestions || []).filter((s) => !dismissed.value.includes(sgKey(s))));
  function isStaged(sg) {
    return staged.value.some((x) => x.action === "merge" &&
      x.payload.src_identity_id === sg.src_identity_id &&
      x.payload.dst_identity_id === sg.dst_identity_id);
  }
  function applySuggestion(sg) {
    stage("merge",
          { action: "merge", src_identity_id: sg.src_identity_id, dst_identity_id: sg.dst_identity_id },
          sg.reason);
  }
  function dismissSuggestion(sg) {
    if (!dismissed.value.includes(sgKey(sg))) dismissed.value.push(sgKey(sg));
  }
  
  /* ---------- 执行（唯一改库入口） ---------- */
  const committing = ref(false);
  const execResults = ref(null);
  const execError = ref("");
  const autoNote = ref("");
  const actionLabel = (a) => ({ merge: "合并", move: "移动", create: "新建", discard: "丢弃" }[a] || a);
  
  async function executeStaged() {
    if (!staged.value.length) return;
    committing.value = true; execError.value = ""; autoNote.value = "";
    const snapshot = [...staged.value];
    try {
      const j = await api(API.clusterGlobalCommit,
                          { method: "POST", body: { actions: snapshot.map((s) => s.payload) } });
      const results = j.results || [];
      execResults.value = results.map((r, i) => ({ ...r, desc: snapshot[i]?.desc || "" }));
      const okUids = new Set(); const okSids = [];
      results.forEach((r, i) => {
        if (!r.ok) return;
        okUids.add(snapshot[i].uid);
        if (snapshot[i].payload.sample_ids) okSids.push(...snapshot[i].payload.sample_ids);
      });
      staged.value = staged.value.filter((s) => !okUids.has(s.uid));
      unmarkStaged(okSids);
      if (okUids.size) {
        await loadIdentities();
        if (scopeIdentityId.value && !identities.value.some((x) => x.id === scopeIdentityId.value))
          scopeIdentityId.value = "";                          // 被合并的身份 → 回到全库视角
        await runCluster();                                    // 自动复查
        autoNote.value = `已执行 ${okUids.size} 个动作并自动复查；剩余清单 ${staged.value.length} 项。`;
      }
    } catch (e) { execError.value = e.message; }
    finally { committing.value = false; }
  }
  
  /* ---------- ④ reextract ---------- */
  const rePipe = ref("");
  const reOverwrite = ref(false);
  const reRunning = ref(false);
  const reMsg = ref("");
  const reErr = ref(false);
  const reResult = ref(null);
  
  async function runReextract() {
    const p = rePipe.value.trim();
    if (!p) { reErr.value = true; reMsg.value = "请填写管线名"; return; }
    reRunning.value = true; reErr.value = false; reMsg.value = ""; reResult.value = null;
    try {
      const j = await api(API.reextract, {
        method: "POST", body: { pipeline: p, overwrite: reOverwrite.value, limit: 500 },
      });
      reResult.value = j;
      let m = `迁移完成：新增/更新 ${j.processed}，已有跳过 ${j.skipped_have}，缺图跳过 ${j.skipped_nofile}，失败 ${(j.failed || []).length}`;
      if (j.processed > 0 && clustered.value) { await runCluster(); m += "；已自动复查聚类"; }
      reMsg.value = m;
    } catch (e) { reErr.value = true; reMsg.value = e.message; }
    finally { reRunning.value = false; }
  }
  
  onMounted(loadIdentities);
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
  .flex1 { flex: 1; }
  .muted { color: var(--muted, #6b7280); font-size: 12px; }
  .mini { font-size: 12px; color: var(--muted, #6b7280); display: inline-flex; align-items: center; gap: 4px; }
  .mono { font-family: ui-monospace, Menlo, Consolas, monospace; font-size: 12px; }
  .btn { border: 1px solid var(--border, #d1d5db); background: var(--panel-2, #f9fafb);
         color: var(--text, #1f2937); border-radius: 6px; padding: 5px 12px; font-size: 13px; cursor: pointer; }
  .btn:hover:not(:disabled) { border-color: var(--accent, #2563eb); color: var(--accent, #2563eb); }
  .btn:disabled { opacity: .5; cursor: not-allowed; }
  .btn.primary { background: var(--accent, #2563eb); border-color: var(--accent, #2563eb); color: #fff; }
  .btn.primary:hover:not(:disabled) { color: #fff; filter: brightness(1.08); }
  .btn.danger { color: var(--danger, #dc2626); border-color: var(--danger, #dc2626); background: transparent; }
  .btn.ghost { background: transparent; }
  .btn.sm { padding: 3px 10px; font-size: 12px; }
  .inp { border: 1px solid var(--border, #d1d5db); border-radius: 6px; padding: 5px 8px;
         font-size: 13px; background: var(--panel, #fff); color: var(--text, #1f2937); }
  .inp.sm { padding: 3px 6px; font-size: 12px; width: 110px; }
  .inp.rename { width: 160px; }
  .inp.num { width: 52px; padding: 3px 5px; }
  .sel { border: 1px solid var(--border, #d1d5db); border-radius: 6px; padding: 4px 6px;
         font-size: 13px; background: var(--panel, #fff); color: var(--text, #1f2937); max-width: 200px; }
  .sel.sm { padding: 3px 4px; font-size: 12px; max-width: 170px; }
  .range { width: 140px; accent-color: var(--accent, #2563eb); }
  .msg { font-size: 13px; }
  .msg.err { color: var(--danger, #dc2626); }
  .okmsg { color: var(--ok, #16a34a); font-size: 13px; }
  .warn-text { color: var(--warn, #d97706); font-size: 12px; }
  .empty-tip { color: var(--muted, #9ca3af); font-size: 13px; padding: 8px 0; }
  .tbl { width: 100%; border-collapse: collapse; font-size: 13px; }
  .tbl th, .tbl td { text-align: left; padding: 6px 8px; border-bottom: 1px solid var(--border, #f0f0f1); }
  .tbl th { color: var(--muted, #6b7280); font-weight: 500; font-size: 12px; }
  .tbl tr.expanded { background: var(--panel-2, #f8fafc); }
  .name { cursor: pointer; }
  .name:hover { color: var(--accent, #2563eb); }
  .ops { display: flex; gap: 6px; }
  .expand-box { padding: 10px; border: 1px dashed var(--border, #e5e7eb); border-radius: 8px; margin-top: 8px; }
  .stats-row { display: flex; gap: 16px; align-items: center; flex-wrap: wrap;
               font-size: 13px; color: var(--text, #374151); margin-bottom: 8px; }
  .sub-title { font-size: 13px; font-weight: 600; color: var(--text, #374151); margin: 14px 0 6px; }
  .sug-item { border: 1px solid var(--border, #e5e7eb); border-radius: 8px; padding: 8px 10px; margin-bottom: 8px; }
  .sug-main { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; font-size: 13px; }
  .sug-reason { margin-top: 4px; }
  .hint-thumbs { display: flex; gap: 12px; flex-wrap: wrap; margin-top: 6px; }
  .hint-sec { display: inline-flex; align-items: center; gap: 4px; }
  .mini-thumb { width: 40px; height: 40px; object-fit: cover; border-radius: 4px;
                border: 1px solid var(--border, #e5e7eb); }
  .badge { display: inline-block; padding: 1px 8px; border-radius: 999px; font-size: 11px;
           line-height: 16px; border: 1px solid currentColor; }
  .badge.merge, .badge.move { color: var(--accent, #2563eb); background: rgba(37, 99, 235, .08); }
  .badge.split { color: var(--warn, #d97706); background: rgba(217, 119, 6, .08); }
  .badge.conflict, .badge.discard { color: var(--danger, #dc2626); background: rgba(220, 38, 38, .08); }
  .badge.create { color: var(--ok, #16a34a); background: rgba(22, 163, 74, .08); }
  .group-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(330px, 1fr)); gap: 12px; }
  .group-card { border: 1px solid var(--border, #e5e7eb); border-radius: 8px; padding: 10px;
                display: flex; flex-direction: column; gap: 8px; }
  .group-card.noise { border-style: dashed; background: var(--panel-2, #fafafa); }
  .group-card.hl { border-color: var(--accent, #2563eb); box-shadow: 0 0 0 2px rgba(37, 99, 235, .15); }
  .gc-head { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
  .gc-title { font-weight: 600; font-size: 13px; }
  .breakdown { display: flex; gap: 6px; flex-wrap: wrap; }
  .bd-chip { font-size: 12px; padding: 1px 8px; border-radius: 999px;
             background: rgba(37, 99, 235, .08); color: var(--accent, #2563eb); }
  .bd-chip.dim { background: var(--panel-2, #f3f4f6); color: var(--muted, #6b7280); }
  .gc-toolbar { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
  .thumbs { display: flex; flex-wrap: wrap; gap: 8px; }
  .thumb { position: relative; width: 84px; }
  .thumb img { width: 84px; height: 84px; object-fit: cover; display: block; border-radius: 6px;
               border: 1px solid var(--border, #e5e7eb); background: #f3f4f6; }
  .thumb .pick { position: absolute; top: 4px; left: 4px; background: rgba(255, 255, 255, .85);
                 border-radius: 4px; padding: 0 3px; line-height: 1; }
  .thumb .tag { position: absolute; left: 4px; bottom: 4px; max-width: 76px; overflow: hidden;
                text-overflow: ellipsis; white-space: nowrap; background: rgba(17, 24, 39, .72);
                color: #fff; font-size: 10px; padding: 1px 5px; border-radius: 4px; }
  .thumb.staged img { opacity: .4; }
  .staged-list { display: flex; flex-direction: column; gap: 6px; }
  .staged-item { display: flex; align-items: center; gap: 8px; border: 1px solid var(--border, #e5e7eb);
                 border-radius: 6px; padding: 6px 10px; font-size: 13px; }
  .results { margin-top: 10px; border-top: 1px dashed var(--border, #e5e7eb); padding-top: 8px; }
  .cr-line { font-size: 13px; padding: 2px 0; }
  .cr-line.ok { color: var(--ok, #16a34a); }
  .cr-line.err { color: var(--danger, #dc2626); }
  </style>
  