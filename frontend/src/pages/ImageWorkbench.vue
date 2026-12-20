<template>
  <section>
    <h2>图像工作台</h2>
    <div class="row">
      <input type="file" accept="image/*" @change="onFile" />
      <div class="drop" @dragover.prevent @drop.prevent="onDrop">或拖拽图片到此处</div>
    </div>
    <FacePanel ref="panel" />
    <p class="muted small">多人脸图：点检测框选中目标人脸，再识别/入库；识别候选可「并入此身份」或「查看样本」。</p>

    <h3>批量入库（多张照片 → 指定身份）</h3>
    <div class="row">
      <input type="file" accept="image/*" multiple @change="onBatchPick" />
      <select v-model="batchIdentity">
        <option value="">— 新建身份 —</option>
        <option v-for="i in batchIdentities" :key="i.id" :value="i.id">{{ i.display_name }} ({{ i.sample_count }})</option>
      </select>
      <input v-if="!batchIdentity" v-model.trim="batchName" placeholder="新身份名称" class="inp" />
      <button :disabled="!batchFiles.length || batchEnrolling || (!batchIdentity && !batchName) || !writable"
              :title="writable ? '' : 'viewer 只读，入库需要 operator 角色'"
              @click="doBatchEnroll">
        {{ batchEnrolling ? "入库中…" : "批量入库" }}
      </button>
      <button v-if="batchFiles.length" @click="clearBatchFiles">清空</button>
    </div>
    <div v-if="batchSummary" class="muted small">{{ batchSummary }}</div>
    <div v-if="batchResults.length" class="result">
      <div v-for="(r, i) in batchResults" :key="i" :class="r.error ? 'err' : 'ok'">
        {{ r.error ? "✕" : "✓" }} {{ r.file }} —
        {{ r.error ? r.error : (r.enrolled ? `入库 ${r.enrolled} 张` + (r.rejected ? `，拒绝 ${r.rejected}` : "") : "未检测到人脸") }}
      </div>
    </div>

    <h3>1:1 人脸比对（verify）</h3>
    <div class="row">
      <label class="small">图 A <input type="file" accept="image/*" @change="pickA" /></label>
      <label class="small">图 B <input type="file" accept="image/*" @change="pickB" /></label>
      <button :disabled="!blobA || !blobB || vBusy" @click="doVerify">{{ vBusy ? "比对中…" : "比对" }}</button>
    </div>
    <div v-if="vError" class="err">{{ vError }}</div>
    <div v-if="vResult" class="result">
      <span v-if="vResult.error === 'no_face'" class="warn">至少一张图未检测到人脸</span>
      <span v-else :class="vResult.matched ? 'ok' : 'warn'">
        {{ vResult.matched ? "✅ 同一人" : "❌ 非同一人" }} · 相似度 {{ fmtSim(vResult.similarity) }} · 阈值 {{ vResult.threshold }}
      </span>
    </div>
  </section>
</template>

<script setup>
import { computed, onActivated, ref } from "vue";
import FacePanel from "../components/FacePanel.vue";
import * as api from "../api";
import { canWrite, pendingWorkbenchBlob } from "../session";

const writable = computed(() => canWrite());
const panel = ref();
const onFile = (e) => { const f = e.target.files?.[0]; if (f) panel.value?.setImage(f); };
const onDrop = (e) => { const f = e.dataTransfer.files?.[0]; if (f) panel.value?.setImage(f); };

/* 批次 15：样本管理「送工作台」→ 深链领取（KeepAlive 回页触发） */
onActivated(() => {
  if (pendingWorkbenchBlob.value) {
    const b = pendingWorkbenchBlob.value;
    pendingWorkbenchBlob.value = null;
    panel.value?.setImage(b);
  }
});

/* ---------- 批量入库 ---------- */
const batchFiles = ref([]);
const batchIdentity = ref("");
const batchName = ref("");
const batchEnrolling = ref(false);
const batchResults = ref([]);
const batchIdentities = ref([]);
const batchSummary = ref("");

async function loadBatchIdentities() {
  try { batchIdentities.value = await api.get("/identities?limit=200"); } catch {}
}
function onBatchPick(e) {
  batchFiles.value = Array.from(e.target.files || []);
  batchResults.value = []; batchSummary.value = "";
  loadBatchIdentities();
}
function clearBatchFiles() {
  batchFiles.value = []; batchResults.value = []; batchSummary.value = "";
}
async function doBatchEnroll() {
  if (!batchFiles.value.length || batchEnrolling.value) return;
  if (!batchIdentity.value && !batchName.value) return;
  batchEnrolling.value = true; batchResults.value = []; batchSummary.value = "";
  try {
    let id = batchIdentity.value;
    if (!id) {
      const c = await api.postJSON("/identities", { display_name: batchName.value });
      id = c.id; batchIdentity.value = id;
    }
    const fd = new FormData();
    for (const f of batchFiles.value) fd.append("files", f, f.name);
    const j = await api.postForm(`/identities/${id}/samples/batch`, fd);
    batchResults.value = j.results || [];
    const ok = batchResults.value.filter((r) => !r.error);
    const enrolled = ok.reduce((s, r) => s + (r.enrolled || 0), 0);
    const rejected = ok.reduce((s, r) => s + (r.rejected || 0), 0);
    const noface = ok.filter((r) => !r.enrolled && !r.rejected).length;
    batchSummary.value = `完成：${ok.length}/${batchFiles.value.length} 张处理成功，共入库 ${enrolled} 张人脸`
      + (rejected ? `，拒绝 ${rejected}` : "") + (noface ? `，${noface} 张未检出人脸` : "");
    await loadBatchIdentities();
  } catch (e) {
    batchResults.value = [{ file: "—", error: e.message }];
  } finally { batchEnrolling.value = false; }
}

/* ---------- 1:1 ---------- */
const blobA = ref(null), blobB = ref(null);
const vBusy = ref(false), vError = ref(""), vResult = ref(null);
async function pick(which, e) {
  const f = e.target.files?.[0]; if (!f) return;
  const blob = await api.downscale(f);
  if (which === "a") blobA.value = blob; else blobB.value = blob;
  vResult.value = null; vError.value = "";
}
const pickA = (e) => pick("a", e);
const pickB = (e) => pick("b", e);
const fmtSim = (v) => (typeof v === "number" ? v.toFixed(4) : "—");
async function doVerify() {
  vBusy.value = true; vError.value = ""; vResult.value = null;
  try {
    const fd = new FormData();
    fd.append("image_a", blobA.value, "a.jpg");
    fd.append("image_b", blobB.value, "b.jpg");
    vResult.value = await api.postForm("/verify", fd);
  } catch (e) { vError.value = e.message; } finally { vBusy.value = false; }
}
</script>
