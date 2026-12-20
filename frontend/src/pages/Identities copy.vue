<template>
  <div class="page">
    <h1 class="page-title">身份管理 · 全库核查</h1>

    <!-- ① 身份列表：服务端分页 + 全局排序 + 身份图片列 -->
    <section class="panel">
      <div class="panel-head">
        <h2>① 身份列表</h2>
        <div class="row">
          <input class="inp" v-model.trim="q" placeholder="搜索名称/外部ID…" />
          <template v-if="writable">
            <input class="inp" v-model.trim="newName" placeholder="新身份名称"
                   @keyup.enter="createIdentity" />
            <button class="btn primary sm" :disabled="!newName || creating" @click="createIdentity">新建</button>
          </template>
        </div>
      </div>
      <div class="panel-body">
        <div v-if="listErr" class="msg err">{{ listErr }}</div>
        <div v-if="rowsErr" class="msg err">{{ rowsErr }}</div>
        <div v-if="rowsLoading && !rows.length" class="empty-tip">加载中…</div>
        <div v-else-if="!rows.length" class="empty-tip">没有符合条件的身份</div>
        <table class="tbl" v-else>
          <thead>
            <tr>
              <th class="sortable" @click="toggleSort('name')">名称 <span class="arrow">{{ sortArrow("name") }}</span></th>
              <th class="sortable" @click="toggleSort('samples')">样本数 <span class="arrow">{{ sortArrow("samples") }}</span></th>
              <th>身份图片（单击看大图）</th>
              <th class="sortable" @click="toggleSort('created_at')">创建时间 <span class="arrow">{{ sortArrow("created_at") }}</span></th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="it in rows" :key="it.id">
              <td>
                <template v-if="renamingId === it.id">
                  <input class="inp sm" v-model.trim="renameText" @keyup.enter="saveRename(it)" />
                  <button class="btn sm" @click="saveRename(it)">保存</button>
                  <button class="btn ghost sm" @click="renamingId = ''">取消</button>
                </template>
                <span v-else class="name" @click="openViewerRow(it)">{{ it.display_name }}</span>
              </td>
              <td class="mono">{{ it.sample_count }}</td>
              <td>
                <div class="thumb-row" v-if="it.preview && it.preview.length">
                  <img v-for="sid in it.preview" :key="sid" class="row-thumb" :src="thumbUrl(sid)"
                       loading="lazy" alt="" @click="openViewerAt(it, sid)" />
                </div>
                <span v-else class="muted">—</span>
              </td>
              <td class="mono muted">{{ fmtTime(it.created_at) }}</td>
              <td>
                <div class="ops">
                  <button class="btn ghost sm" @click="openViewerRow(it)">看图</button>
                  <button v-if="writable" class="btn ghost sm" @click="startRename(it)">重命名</button>
                  <button v-if="writable" class="btn danger sm" @click="removeIdentity(it)">删除</button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>

        <div class="page-foot" v-if="total">
          <span class="muted">共 <b>{{ total }}</b> 人</span>
          <label class="mini">每页
            <select class="sel sm" v-model.number="pageSize">
              <option :value="10">10</option><option :value="20">20</option>
              <option :value="50">50</option><option :value="100">100</option>
            </select>
          </label>
          <button class="btn sm" :disabled="page <= 1" @click="goPage(page - 1)">上一页</button>
          <span class="mono">第 {{ page }} / {{ totalPages }} 页</span>
          <button class="btn sm" :disabled="page >= totalPages" @click="goPage(page + 1)">下一页</button>
          <label class="mini">跳至
            <input class="inp num" type="number" min="1" :max="totalPages" v-model.number="jumpPage" @keyup.enter="jumpTo" />
          </label>
          <button class="btn sm" @click="jumpTo">跳转</button>
        </div>
      </div>
    </section>

    <!-- ② 全库聚类核查（operator+；viewer 只读列表与看图器） -->
    <section class="panel" v-if="writable">
      <div class="panel-head">
        <h2>② 全库聚类核查</h2>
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
            <option v-for="it in idOptions" :key="it.id" :value="it.id">{{ it.display_name }}</option>
          </select>
          <button class="btn primary sm" :disabled="running" @click="runCluster">
            {{ running ? "核查中…" : clustered ? "重新核查" : "开始核查" }}
          </button>
          <span v-if="activeModel" class="muted mono">向量空间 {{ activeModel }}</span>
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

          <div class="sub-title">合并建议（小身份并入大身份；应用后进入待执行清单）</div>
          <div v-if="!visibleSuggestions.length" class="empty-tip">无合并建议 ✓</div>
          <div v-else>
            <div v-for="sg in visibleSuggestions" :key="sgKey(sg)" class="sug-item">
              <div class="sug-main">
                <span class="badge merge">合并</span>
                <b>{{ nameOf(sg.src_identity_id) }}</b><span class="arrow">→</span><b>{{ nameOf(sg.dst_identity_id) }}</b>
                <span class="muted mono">score {{ sg.score }}</span>
                <span class="flex1"></span>
                <button class="btn primary sm" :disabled="isStaged(sg)" @click="applySuggestion(sg)">
                  {{ isStaged(sg) ? "已在清单" : "应用" }}
                </button>
                <button class="btn ghost sm" @click="dismissSuggestion(sg)">忽略</button>
              </div>
              <div class="sug-reason muted">{{ sg.reason }}</div>
            </div>
          </div>

          <div class="sub-title">散落提示（同一身份样本分布多组；需人工判断拆分）</div>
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
                       :src="thumbUrl(s.sample_id)" loading="lazy" alt="" />
                </span>
              </div>
            </div>
          </div>

          <div class="sub-title" id="groups-anchor">分组明细（勾选样本后可移动 / 新建收纳 / 丢弃）</div>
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
                      :class="{ dim: g.breakdown.length > 1 && p.count === 1 }">
                  {{ p.display_name }} ×{{ p.count }}
                </span>
              </div>
              <div class="gc-toolbar">
                <label class="mini"><input type="checkbox" :checked="allChecked(g)" @change="toggleAll(g, $event)" /> 全选</label>
                <span class="muted">已选 {{ checkedCount(g) }}</span>
                <select class="sel sm" v-model="g.moveTarget">
                  <option value="">移动到身份…</option>
                  <option v-for="it in idOptions" :key="it.id" :value="it.id">{{ it.display_name }}</option>
                </select>
                <button class="btn sm" :disabled="!checkedCount(g) || !g.moveTarget" @click="stageMove(g)">移动</button>
                <input class="inp sm" v-model.trim="g.newName" placeholder="新身份名" />
                <button class="btn sm" :disabled="!checkedCount(g)" @click="stageCreate(g)">新建收纳</button>
                <button class="btn danger sm" :disabled="!checkedCount(g)" @click="stageDiscard(g)">丢弃</button>
              </div>
              <div class="thumbs">
                <div v-for="s in g.samples" :key="s.sample_id" class="thumb" :class="{ staged: s.staged }">
                  <img :src="thumbUrl(s.sample_id)" loading="lazy" alt="" />
                  <label class="pick"><input type="checkbox" v-model="s.checked" :disabled="s.staged" /></label>
                  <span v-if="s.identity_id" class="tag">{{ nameOf(s.identity_id) }}</span>
                </div>
              </div>
            </div>
          </div>
        </template>
        <div v-else class="empty-tip">点击「开始核查」对全库 active 样本聚类（只产出建议，不改库）</div>
      </div>
    </section>

    <!-- ③ 待执行清单（operator+） -->
    <section class="panel" v-if="writable">
      <div class="panel-head">
        <h2>③ 待执行清单（{{ staged.length }}）</h2>
        <button class="btn primary sm" :disabled="!staged.length || committing" @click="executeStaged">
          {{ committing ? "执行中…" : `执行 ${staged.length} 个动作` }}
        </button>
      </div>
      <div class="panel-body">
        <div v-if="autoNote" class="msg okmsg">{{ autoNote }}</div>
        <div v-if="!staged.length" class="empty-tip">清单为空——在上方应用建议或手动编排动作</div>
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
            <span v-if="r.ok && r.count !== undefined">（{{ r.count }} 张）</span>
            <span v-if="!r.ok">— {{ r.error }}</span>
          </div>
        </div>
      </div>
    </section>

    <!-- ④ 跨模型特征迁移（admin：auth_guard 对 /admin/* 强制 admin） -->
    <section class="panel" v-if="isAdmin">
      <div class="panel-head">
        <h2>④ 跨模型特征迁移（reextract）</h2>
        <div class="row">
          <input class="inp" v-model.trim="rePipe" list="pipeline-list"
                 placeholder="管线名（候选来自 /models）" />
          <datalist id="pipeline-list">
            <option v-for="p in rePipeOptions" :key="p" :value="p" />
          </datalist>
          <label class="mini"><input type="checkbox" v-model="reOverwrite" /> 覆盖已有特征</label>
          <button class="btn sm" :disabled="reRunning" @click="runReextract">
            {{ reRunning ? "迁移中…" : "执行迁移" }}
          </button>
        </div>
      </div>
      <div class="panel-body">
        <div class="muted">切换嵌入模型后先迁移旧数据，再做全库核查（聚类始终使用当前激活管线的向量空间）。</div>
        <div v-if="reMsg" class="msg" :class="reErr ? 'err' : 'okmsg'">{{ reMsg }}</div>
        <div v-if="reResult && reResult.failed.length" class="results">
          <div v-for="(f, i) in reResult.failed" :key="i" class="cr-line err">✕ {{ f.sample_id }} — {{ f.error }}</div>
        </div>
      </div>
    </section>

    <!-- 看图器（lightbox） -->
    <div v-if="viewer" class="lb-mask" @click.self="closeViewer">
      <div class="lb" ref="stageWrap">
        <div class="lb-head">
          <b>{{ viewer.displayName }}</b>
          <span class="mono muted">{{ viewer.list.length ? `${viewer.idx + 1} / ${viewer.list.length}` : "0 张" }}</span>
          <span class="muted">{{ viewer.kind === "aligned" ? "对齐图" : "原图" }}</span>
          <span class="flex1"></span>
          <button class="btn ghost sm" @click="setKind(viewer.kind === 'aligned' ? 'image' : 'aligned')">
            切换{{ viewer.kind === "aligned" ? "原图" : "对齐图" }}
          </button>
          <button class="btn ghost sm" @click="rotate">旋转</button>
          <button class="btn ghost sm" @click="zoomOut">−</button>
          <button class="btn ghost sm mono" @click="fitOne">{{ vFit ? "适应" : Math.round(vScale * 100) + "%" }}</button>
          <button class="btn ghost sm" @click="zoomIn">＋</button>
          <button class="btn ghost sm" @click="actualSize">1:1</button>
          <button class="btn ghost sm" @click="toggleFullscreen">全屏</button>
          <button class="btn ghost sm" @click="downloadCur">下载</button>
          <button class="btn ghost sm" @click="closeViewer">✕</button>
        </div>
        <div class="lb-stage" @wheel.prevent="onWheel">
          <img v-if="viewSrc" class="lb-img" :class="{ grab: !vFit }" :src="viewSrc" :style="vStyle"
               draggable="false" @pointerdown="onDown" @pointermove="onMove"
               @pointerup="onUp" @pointercancel="onUp" alt="" />
          <span v-else-if="viewer.list.length" class="lb-tip">加载中…</span>
          <span v-else class="lb-tip">该身份下没有样本</span>
        </div>
        <div class="lb-foot muted mono">
          {{ vCur?.sample_id || "—" }}<span v-if="vCur?.det_score"> · det {{ vCur.det_score }}</span>
          · 滚轮缩放 · 拖拽平移 · ←/→ 翻页 · Esc 关闭
          <span class="flex1"></span>
          <button class="btn ghost sm" :disabled="viewer.idx <= 0" @click="nav(-1)">‹ 上一张</button>
          <button class="btn ghost sm" :disabled="viewer.idx >= viewer.list.length - 1" @click="nav(1)">下一张 ›</button>
        </div>
      </div>
    </div>
  </div>
</template>

<script>
/* ===== 模块级：样本图取流 =====
   /samples/{id}/aligned|image 位于 auth_guard 之后，<img src> 直连在任何鉴权配置下都不可靠
   （与 auth.js 的 downloadFile 同理：二进制端点必须带头请求）。
   统一走 authed() → blob → objectURL；模块级缓存，tab 切换/翻页不重复下载，页面刷新自然释放。 */
import { reactive } from "vue";
import { authed, downloadFile } from "../auth";

const blobUrls = reactive({});        // `${kind}:${sample_id}` -> objectURL
const blobLoading = new Set();        // 在途请求去重
async function _loadBlob(key, path) {
  try {
    const res = await authed(path);
    const blob = res instanceof Response ? await res.blob() : res;
    blobUrls[key] = URL.createObjectURL(blob);
  } catch { /* 404 等：留空 */ }
}
</script>

<script setup>
import * as api from "../api";
import { ref, computed, watch, onMounted, onBeforeUnmount, onActivated } from "vue";
import { canWrite, me } from "../session";

/* 批次 18：RBAC 前端对齐 —— viewer 只读（① 列表 + 看图器）；
   ②③ 核查编排 = operator+；④ 迁移 = admin（auth_guard 对 /admin/* 强制 admin）。 */
const writable = computed(() => canWrite());
const isAdmin = computed(() => me.value.role === "admin");

/* ---------- 请求：GET/POST 用项目 api 模块；PUT/DELETE 用 authed 直调。path 不带 /api/v1 ---------- */
async function send(path, method, body) {
  const opts = { method };
  if (body !== undefined) {
    opts.headers = { "Content-Type": "application/json" };
    opts.body = JSON.stringify(body);
  }
  const res = await authed(path, opts);
  if (res instanceof Response) {
    const ct = res.headers.get("content-type") || "";
    return ct.includes("json") ? res.json() : res;
  }
  return res;
}

function blobUrl(id, kind = "aligned") {
  if (!id) return "";
  const key = `${kind}:${id}`;
  if (!blobUrls[key] && !blobLoading.has(key)) {
    blobLoading.add(key);
    _loadBlob(key, `/samples/${id}/${kind}`);
  }
  return blobUrls[key] || "";
}
const thumbUrl = (id) => blobUrl(id, "aligned");

/* ---------- ① 身份列表：分页 / 排序 / 搜索 ---------- */
const rows = ref([]);
const total = ref(0);
const page = ref(1);
const pageSize = ref(20);
const sortKey = ref("created_at");
const sortOrder = ref("desc");
const q = ref("");
const rowsLoading = ref(false);
const rowsErr = ref("");
const jumpPage = ref(1);
const totalPages = computed(() => Math.max(1, Math.ceil(total.value / pageSize.value)));

async function loadRows() {
  rowsLoading.value = true; rowsErr.value = "";
  try {
    const p = new URLSearchParams({
      page: String(page.value), page_size: String(pageSize.value),
      sort_by: sortKey.value, order: sortOrder.value,
    });
    if (q.value.trim()) p.set("q", q.value.trim());
    const j = await api.get(`/identities/page?${p.toString()}`);
    total.value = j.total || 0;
    rows.value = j.items || [];
    jumpPage.value = page.value;
  } catch (e) { rowsErr.value = e.message; }
  finally { rowsLoading.value = false; }
}

let qTimer = null;
watch(q, () => { clearTimeout(qTimer); qTimer = setTimeout(() => { page.value = 1; loadRows(); }, 300); });
watch(pageSize, () => { page.value = 1; loadRows(); });

function goPage(p) { page.value = p; loadRows(); }
function jumpTo() {
  page.value = Math.min(totalPages.value, Math.max(1, Number(jumpPage.value) || 1));
  loadRows();
}
function toggleSort(k) {
  if (sortKey.value === k) sortOrder.value = sortOrder.value === "asc" ? "desc" : "asc";
  else { sortKey.value = k; sortOrder.value = k === "name" ? "asc" : "desc"; }
  page.value = 1; loadRows();
}
const sortArrow = (k) => (sortKey.value === k ? (sortOrder.value === "asc" ? "↑" : "↓") : "↕");
const fmtTime = (s) => (s ? String(s).slice(0, 16).replace("T", " ") : "—");

/* ---------- ① 身份 CRUD ---------- */
const newName = ref("");
const creating = ref(false);
const listErr = ref("");
const renamingId = ref("");
const renameText = ref("");

async function createIdentity() {
  if (!newName.value) return;
  creating.value = true; listErr.value = "";
  try {
    await api.postJSON("/identities", { display_name: newName.value });
    newName.value = "";
    await Promise.all([loadRows(), loadIdOptions()]);
  } catch (e) { listErr.value = e.message; }
  finally { creating.value = false; }
}
function startRename(it) { renamingId.value = it.id; renameText.value = it.display_name; }
async function saveRename(it) {
  listErr.value = "";
  try {
    await send(`/identities/${it.id}`, "PUT", { display_name: renameText.value });
    renamingId.value = "";
    await Promise.all([loadRows(), loadIdOptions()]);
  } catch (e) { listErr.value = e.message; }
}
async function removeIdentity(it) {
  if (!confirm(`删除身份「${it.display_name}」？其样本将一并删除，不可恢复。`)) return;
  listErr.value = "";
  try {
    await send(`/identities/${it.id}`, "DELETE");
    await Promise.all([loadRows(), loadIdOptions()]);
  } catch (e) { listErr.value = e.message; }
}

/* ---------- ② 全库核查 ---------- */
const idOptions = ref([]);
const threshold = ref(0.55);
const minSize = ref(2);
const scopeIdentityId = ref("");
const running = ref(false);
const clustered = ref(false);
const runErr = ref("");
const result = ref(null);
const localGroups = ref([]);
const highlightLabels = ref([]);
const activeModel = ref("");
let uidSeq = 0;

async function loadIdOptions() {
  try {
    const j = await api.get("/identities?limit=500");
    idOptions.value = Array.isArray(j) ? j : (j.items || []);
    if (scopeIdentityId.value && !idOptions.value.some((x) => x.id === scopeIdentityId.value)) {
      scopeIdentityId.value = "";     // 被合并掉的身份 → 范围自动回到全库
    }
  } catch (e) { console.warn("身份下拉加载失败：", e); }
}
async function loadHealth() {
  try { const j = await api.get("/health"); activeModel.value = j?.model || ""; } catch { /* 忽略 */ }
}

async function runCluster() {
  running.value = true; runErr.value = "";
  try {
    const body = { similarity_threshold: threshold.value, min_cluster_size: minSize.value };
    if (scopeIdentityId.value) body.identity_ids = [scopeIdentityId.value];
    const j = await api.postJSON("/cluster/global", body);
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
    conflict: !!g.conflict,
    breakdown: g.identity_breakdown || [],
    samples: (g.sample_ids || []).map((id) => ({
      ...(info[id] || { sample_id: id, identity_id: null }),
      checked: false, staged: false,
    })),
    moveTarget: "", newName: "",
  });
  localGroups.value = [
    ...(j.groups || []).map((g) => mk(g, false)),
    ...(j.noise?.size ? [mk(j.noise, true)] : []),
  ];
}

const nameMap = computed(() => {
  const m = {};
  for (const it of idOptions.value) m[it.id] = it.display_name;
  const r = result.value;
  if (r) {
    for (const h of r.split_hints || []) m[h.identity_id] = h.display_name;
    for (const g of r.groups || [])
      for (const p of g.identity_breakdown || []) m[p.identity_id] = p.display_name;
  }
  return m;
});
const nameOf = (id) => nameMap.value[id] || id;

/* --- 合并建议 --- */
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

/* --- 散落提示 --- */
function hintSections(h) {
  const out = [];
  for (const g of result.value?.groups || []) {
    const bd = (g.identity_breakdown || []).find((p) => p.identity_id === h.identity_id);
    if (!bd) continue;
    const ss = (g.samples || []).filter((s) => s.identity_id === h.identity_id);
    out.push({ label: g.label, count: bd.count, samples: ss.slice(0, 4) });
  }
  return out;
}
function locateHint(h) {
  highlightLabels.value = [...h.group_labels];
  document.getElementById("groups-anchor")?.scrollIntoView({ behavior: "smooth", block: "start" });
}

/* --- 组内勾选与编排 --- */
const checkedCount = (g) => g.samples.filter((s) => s.checked).length;
const allChecked = (g) => {
  const free = g.samples.filter((s) => !s.staged);
  return free.length > 0 && free.every((s) => s.checked);
};
function toggleAll(g, e) {
  const v = e.target.checked;
  g.samples.forEach((s) => { if (!s.staged) s.checked = v; });
}
const checkedSids = (g) => g.samples.filter((s) => s.checked && !s.staged).map((s) => s.sample_id);

/* --- 待执行清单 --- */
let stageSeq = 0;
const staged = ref([]);
const committing = ref(false);
const execResults = ref(null);
const execError = ref("");
const autoNote = ref("");

function stage(action, payload, desc) {
  const key = JSON.stringify(payload);
  if (staged.value.some((x) => x.key === key)) return;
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
function clearChecked(g) { g.samples.forEach((s) => { s.checked = false; }); }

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

const actionLabel = (a) => ({ merge: "合并", move: "移动", create: "新建", discard: "丢弃" }[a] || a);

async function executeStaged() {
  if (!staged.value.length) return;
  committing.value = true; execError.value = ""; autoNote.value = "";
  const snapshot = [...staged.value];
  try {
    const j = await api.postJSON("/cluster/global/commit",
      { actions: snapshot.map((s) => s.payload) });
    const results = j.results || [];
    execResults.value = results.map((r, i) => ({ ...r, desc: snapshot[i]?.desc || "" }));
    const okUids = new Set();
    const okSids = [];
    results.forEach((r, i) => {
      if (!r.ok) return;
      okUids.add(snapshot[i].uid);
      if (snapshot[i].payload.sample_ids) okSids.push(...snapshot[i].payload.sample_ids);
    });
    staged.value = staged.value.filter((s) => !okUids.has(s.uid));
    unmarkStaged(okSids);
    if (okUids.size) {
      await Promise.all([loadIdOptions(), loadRows()]);
      await runCluster();          // 自动复查
      autoNote.value = `已执行 ${okUids.size} 个动作并自动复查；剩余清单 ${staged.value.length} 项。`;
    }
  } catch (e) { execError.value = e.message; }
  finally { committing.value = false; }
}

/* ---------- ④ reextract ---------- */
const rePipe = ref("");
const rePipeOptions = ref(["buffalo_l", "antelopev2", "magface_r100_scrfd"]);
const reOverwrite = ref(false);
const reRunning = ref(false);
const reMsg = ref("");
const reErr = ref(false);
const reResult = ref(null);

async function loadPipeOptions() {
  try {
    const list = await api.get("/models");
    const names = (Array.isArray(list) ? list : [])
      .map((m) => m?.name || m?.pipeline || m?.id).filter(Boolean);
    if (names.length) rePipeOptions.value = names;
  } catch { /* 保持静态候选 */ }
}
async function runReextract() {
  const p = rePipe.value.trim();
  if (!p) { reErr.value = true; reMsg.value = "请填写管线名"; return; }
  reRunning.value = true; reErr.value = false; reMsg.value = "";
  try {
    const j = await api.postJSON("/admin/reextract",
      { pipeline: p, overwrite: reOverwrite.value, limit: 500 });
    reResult.value = j;
    let m = `迁移完成：新增/更新 ${j.processed}，已有跳过 ${j.skipped_have}，缺图跳过 ${j.skipped_nofile}，失败 ${(j.failed || []).length}`;
    if (j.processed > 0 && clustered.value) { await runCluster(); m += "；已自动复查聚类"; }
    reMsg.value = m;
  } catch (e) { reErr.value = true; reMsg.value = e.message; }
  finally { reRunning.value = false; }
}

/* ---------- 看图器（lightbox） ---------- */
const viewer = ref(null);     // { identityId, displayName, list:[{sample_id,det_score}], idx, kind }
const stageWrap = ref(null);
const vFit = ref(true);
const vScale = ref(1);
const vRot = ref(0);
const vDx = ref(0);
const vDy = ref(0);
const vCur = computed(() => (viewer.value ? viewer.value.list[viewer.value.idx] || null : null));
const viewSrc = computed(() => (vCur.value ? blobUrl(vCur.value.sample_id, viewer.value.kind) : ""));
const vStyle = computed(() => (vFit.value
  ? { transform: `rotate(${vRot.value}deg)` }
  : { transform: `translate(${vDx.value}px, ${vDy.value}px) rotate(${vRot.value}deg) scale(${vScale.value})` }));

function resetView() { vFit.value = true; vScale.value = 1; vRot.value = 0; vDx.value = 0; vDy.value = 0; }

function openViewerAt(it, sid) {
  const list = (it.preview || []).map((id) => ({ sample_id: id }));
  const idx = Math.max(0, list.findIndex((x) => x.sample_id === sid));
  viewer.value = { identityId: it.id, displayName: it.display_name, list, idx, kind: "aligned" };
  resetView();
  fetchFullSamples(it.id);
}
function openViewerRow(it) {
  if (it.preview && it.preview.length) { openViewerAt(it, it.preview[0]); return; }
  viewer.value = { identityId: it.id, displayName: it.display_name, list: [], idx: 0, kind: "aligned" };
  resetView();
  fetchFullSamples(it.id);
}
async function fetchFullSamples(identityId) {
  // 补拉该身份全量样本（最多 500，后端 list_samples 上限），支持完整前后翻页
  try {
    const j = await api.get(`/identities/${identityId}`);
    if (!viewer.value || viewer.value.identityId !== identityId) return;
    const full = (j.samples || []).map((s) => ({ sample_id: s.id, det_score: s.det_score }));
    if (!full.length) return;
    const curId = vCur.value?.sample_id;
    viewer.value.list = full;
    const ni = full.findIndex((x) => x.sample_id === curId);
    viewer.value.idx = ni >= 0 ? ni : 0;
  } catch { /* 保持 preview 列表 */ }
}
function closeViewer() { viewer.value = null; }
function nav(d) {
  const v = viewer.value; if (!v || !v.list.length) return;
  v.idx = (v.idx + d + v.list.length) % v.list.length;
}
function setKind(k) { viewer.value.kind = k; resetView(); }
function zoomIn() { vFit.value = false; vScale.value = Math.min(12, vScale.value * 1.25); }
function zoomOut() { vFit.value = false; vScale.value = Math.max(0.1, vScale.value / 1.25); }
function fitOne() { vFit.value = true; vDx.value = 0; vDy.value = 0; }
function actualSize() { vFit.value = false; vScale.value = 1; vDx.value = 0; vDy.value = 0; }
function rotate() { vRot.value = (vRot.value + 90) % 360; }
function onWheel(e) {
  vFit.value = false;
  vScale.value = Math.min(12, Math.max(0.1, vScale.value * (e.deltaY < 0 ? 1.2 : 1 / 1.2)));
}
let dragState = null;
function onDown(e) {
  if (vFit.value) return;
  dragState = { x: e.clientX, y: e.clientY, dx: vDx.value, dy: vDy.value };
  e.target.setPointerCapture?.(e.pointerId);
}
function onMove(e) {
  if (!dragState) return;
  vDx.value = dragState.dx + (e.clientX - dragState.x);
  vDy.value = dragState.dy + (e.clientY - dragState.y);
}
function onUp() { dragState = null; }
function toggleFullscreen() {
  if (!document.fullscreenElement) stageWrap.value?.requestFullscreen?.();
  else document.exitFullscreen?.();
}
function downloadCur() {
  const c = vCur.value; if (!c) return;
  downloadFile(`/samples/${c.sample_id}/image`, `${c.sample_id}.jpg`);
}
function onKey(e) {
  if (!viewer.value) return;
  if (e.key === "Escape") closeViewer();
  else if (e.key === "ArrowLeft") nav(-1);
  else if (e.key === "ArrowRight") nav(1);
}

onMounted(() => {
  window.addEventListener("keydown", onKey);
  loadRows(); loadIdOptions(); loadHealth(); loadPipeOptions();
});
onActivated(() => {
  // KeepAlive 回页：刷新列表与下拉（核查结果保留，不重跑）
  loadRows(); loadIdOptions();
});
onBeforeUnmount(() => window.removeEventListener("keydown", onKey));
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
.mini { font-size: 12px; color: var(--muted, #6b7280); }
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
.inp.sm { padding: 3px 6px; font-size: 12px; width: 120px; }
.inp.num { width: 52px; padding: 2px 4px; }
.sel { border: 1px solid var(--border, #d1d5db); border-radius: 6px; padding: 4px 6px;
       font-size: 13px; background: var(--panel, #fff); color: var(--text, #1f2937); max-width: 200px; }
.sel.sm { padding: 3px 4px; font-size: 12px; max-width: 170px; }
.range { width: 140px; accent-color: var(--accent, #2563eb); }
.msg { font-size: 13px; }
.msg.err { color: var(--danger, #dc2626); }
.okmsg { color: var(--ok, #16a34a); }
.warn-text { color: var(--warn, #d97706); font-size: 12px; }
.empty-tip { color: var(--muted, #9ca3af); font-size: 13px; padding: 8px 0; }

.tbl { width: 100%; border-collapse: collapse; font-size: 13px; }
.tbl th, .tbl td { text-align: left; padding: 6px 8px; border-bottom: 1px solid var(--border, #f0f0f1); }
.tbl th { color: var(--muted, #6b7280); font-weight: 500; font-size: 12px; }
.sortable { cursor: pointer; user-select: none; white-space: nowrap; }
.sortable:hover { color: var(--accent, #2563eb); }
.arrow { font-size: 11px; opacity: .7; }
.name { cursor: zoom-in; color: var(--text, #1f2937); }
.name:hover { color: var(--accent, #2563eb); }
.ops { display: flex; gap: 6px; flex-wrap: wrap; }
.thumb-row { display: flex; gap: 6px; overflow-x: auto; max-width: 460px; padding-bottom: 2px; }
.row-thumb { width: 56px; height: 56px; object-fit: cover; border-radius: 6px; cursor: zoom-in;
             border: 1px solid var(--border, #e5e7eb); background: #f3f4f6; flex: 0 0 auto; }
.page-foot { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin-top: 10px; font-size: 13px; }

.stats-row { display: flex; gap: 16px; align-items: center; flex-wrap: wrap;
             font-size: 13px; color: var(--text, #374151); margin-bottom: 8px; }
.sub-title { font-size: 13px; font-weight: 600; color: var(--text, #374151); margin: 14px 0 6px; }
.sug-item { border: 1px solid var(--border, #e5e7eb); border-radius: 8px; padding: 8px 10px; margin-bottom: 8px; }
.sug-main { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; font-size: 13px; }
.sug-reason { margin-top: 4px; }
.arrow { color: var(--muted, #6b7280); }
.hint-thumbs { display: flex; gap: 12px; flex-wrap: wrap; margin-top: 6px; }
.hint-sec { display: inline-flex; align-items: center; gap: 4px; }
.mini-thumb { width: 40px; height: 40px; object-fit: cover; border-radius: 4px;
              border: 1px solid var(--border, #e5e7eb); }
.badge { display: inline-block; padding: 1px 8px; border-radius: 999px; font-size: 11px;
         line-height: 16px; border: 1px solid currentColor; }
.badge.merge, .badge.move { color: var(--accent, #2563eb); background: rgba(37, 99, 235, .08); }
.badge.split { color: var(--warn, #d97706); background: rgba(217, 119, 6, .08); }
.badge.conflict { color: var(--danger, #dc2626); background: rgba(220, 38, 38, .08); }
.badge.create { color: var(--ok, #16a34a); background: rgba(22, 163, 74, .08); }
.badge.discard { color: var(--danger, #dc2626); background: rgba(220, 38, 38, .08); }
.group-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(330px, 1fr)); gap: 12px; }
.group-card { border: 1px solid var(--border, #e5e7eb); border-radius: 8px; padding: 10px;
              display: flex; flex-direction: column; gap: 8px; }
.group-card.noise { border-style: dashed; background: var(--panel-2, #fafafa); }
.group-card.hl { border-color: var(--accent, #2563eb); box-shadow: 0 0 0 2px rgba(37, 99, 235, .15); }
.gc-head { display: flex; align-items: center; gap: 10px; }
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

/* 看图器 */
.lb-mask { position: fixed; inset: 0; background: rgba(0, 0, 0, .78); z-index: 1000;
           display: flex; align-items: center; justify-content: center; padding: 20px; }
.lb { background: #111827; color: #e5e7eb; border-radius: 10px;
      width: min(1100px, 94vw); height: min(780px, 92vh);
      display: flex; flex-direction: column; overflow: hidden; }
.lb-head, .lb-foot { display: flex; align-items: center; gap: 8px; padding: 8px 12px;
                     flex-wrap: wrap; font-size: 13px; }
.lb-head { border-bottom: 1px solid rgba(255, 255, 255, .14); }
.lb-foot { border-top: 1px solid rgba(255, 255, 255, .14); }
.lb .btn { background: transparent; color: #e5e7eb; border-color: rgba(255, 255, 255, .25); }
.lb .btn:hover:not(:disabled) { color: #93c5fd; border-color: #93c5fd; }
.lb-stage { flex: 1; overflow: hidden; display: flex; align-items: center; justify-content: center;
            background: #0b0f19; }
.lb-img { max-width: 96%; max-height: 96%; user-select: none; }
.lb-img.grab { max-width: none; max-height: none; cursor: grab; }
.lb-img.grab:active { cursor: grabbing; }
.lb-tip { color: #9ca3af; font-size: 13px; }
</style>
