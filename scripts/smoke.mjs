#!/usr/bin/env node
/**
 * LocalFaceLab API 冒烟巡检（对"正在运行"的后端做合同验证，不影响数据）。
 *
 * 用法：
 *   node scripts/smoke.mjs [base] [admin用户 admin密码] [viewer用户 viewer密码] [operator用户 operator密码]
 *   例：node scripts/smoke.mjs http://localhost:8000 admin 12345678 viewer 12345678 operator 12345678
 *   或：node scripts/smoke.mjs http://localhost:8000 --token <access_token>
 *
 * 覆盖：健康/配置/模型/身份分页/样本/任务/系统体检/审计(表达式/分组/CSV)/聚类空跑/
 *      身份建删自清理 / RBAC 三级（admin 可用、operator 管理面 403、viewer 写 403）。
 * 需要 Node >= 18（内置 fetch）。退出码：0 全过 / 1 有失败。
 */
const base = (process.argv[2] || "http://localhost:8000").replace(/\/$/, "");
const args = process.argv.slice(3);
let token = "", viewerToken = "", operatorToken = "";

async function api(path, { method = "GET", body, token: tk = token } = {}) {
  const headers = {};
  if (tk) headers.Authorization = `Bearer ${tk}`;
  let payload;
  if (body !== undefined) { headers["Content-Type"] = "application/json"; payload = JSON.stringify(body); }
  const res = await fetch(base + "/api/v1" + path, { method, headers, body: payload });
  const ct = res.headers.get("content-type") || "";
  const data = ct.includes("json") ? await res.json().catch(() => null) : await res.text();
  return { status: res.status, data };
}

let pass = 0, fail = 0;
function check(name, cond, extra = "") {
  if (cond) { pass++; console.log(`  ✓ ${name}${extra ? " — " + extra : ""}`); }
  else { fail++; console.log(`  ✕ ${name}${extra ? " — " + extra : ""}`); }
}

async function tryLogin(u, p) {
  let r = await fetch(base + "/api/v1/auth/login", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username: u, password: p }),
  });
  if (r.status === 200) {
    const j = await r.json().catch(() => null);
    if (j && (j.access_token || j.token)) return j.access_token || j.token;
  }
  const fd = new URLSearchParams({ username: u, password: p });
  r = await fetch(base + "/api/v1/auth/login", {
    method: "POST", headers: { "Content-Type": "application/x-www-form-urlencoded" }, body: fd.toString(),
  });
  if (r.status === 200) {
    const j = await r.json().catch(() => null);
    if (j && (j.access_token || j.token)) return j.access_token || j.token;
  }
  return "";
}

const ti = args.indexOf("--token");
if (ti >= 0 && args[ti + 1]) token = args[ti + 1];
else if (args.length >= 2) {
  token = await tryLogin(args[0], args[1]);
  if (!token) console.log("!! admin 登录失败（JSON/表单两种形态都不行）——请从 /docs 登录后用 --token 传入");
  if (args.length >= 4) viewerToken = await tryLogin(args[2], args[3]);
  if (args.length >= 6) operatorToken = await tryLogin(args[4], args[5]);
}

console.log(`\n== LocalFaceLab 冒烟 → ${base} ==\n`);

{ const r = await api("/health");
  check("GET /health", r.status === 200, `status=${r.data?.status} model=${r.data?.model}`); }
{ const r = await api("/config");
  check("GET /config", r.status === 200 && r.data?.verify_threshold !== undefined); }
{ const r = await api("/models");
  check("GET /models", r.status === 200 && Array.isArray(r.data), `${(r.data || []).length} 个管线`); }
{ const r = await api("/identities/page?page=1&page_size=5");
  check("GET /identities/page", r.status === 200 && typeof r.data?.total === "number", `total=${r.data?.total}`); }
{ const r = await api("/samples?pending=true&limit=1");
  check("GET /samples?pending", r.status === 200 && Array.isArray(r.data)); }
{ const r = await api("/tasks?limit=5");
  check("GET /tasks", r.status === 200 && Array.isArray(r.data)); }

if (token) {
  { const r = await api("/admin/system");
    check("GET /admin/system（体检）", r.status === 200 && !!r.data?.integrity,
      `缺失原图 ${r.data?.integrity?.missing_original ?? "?"} / 缺对齐 ${r.data?.integrity?.missing_aligned ?? "?"}`); }
  { const r = await api("/admin/audit?limit=5&expr=action~=identity&sort_by=ts&order=desc");
    check("GET /admin/audit（表达式）", r.status === 200 && typeof r.data?.total === "number", `total=${r.data?.total}`); }
  { const r = await api("/admin/audit/groups?group_by=action");
    check("GET /admin/audit/groups", r.status === 200 && Array.isArray(r.data?.groups)); }
  { const r = await api("/admin/audit/export?limit=10");
    check("GET /admin/audit/export（CSV）", r.status === 200 && String(r.data).includes("ts,actor,action")); }
  { const r = await api("/cluster/video", { method: "POST",
      body: { sample_ids: [], similarity_threshold: 0.5, min_cluster_size: 2 } });
    check("POST /cluster/video（空批）", r.status === 200 && Array.isArray(r.data?.groups)); }
  { const r = await api("/admin/reextract", { method: "POST",
      body: { pipeline: "__smoke_no_such_pipeline__", limit: 1 } });
    check("POST /admin/reextract（非法管线→400）", r.status === 400, "合同：ValueError/LookupError→400"); }

  // 身份建删自清理（验证写链路 + 级联删除）
  let cid = "";
  try {
    const c = await api("/identities", { method: "POST", body: { display_name: "__smoke_test__" } });
    check("POST /identities（建）", c.status === 200 && !!c.data?.id);
    cid = c.data?.id || "";
    if (cid) {
      const g = await api(`/identities/${cid}`);
      check("GET /identities/{id}", g.status === 200 && Array.isArray(g.data?.samples));
      const d = await api(`/identities/${cid}`, { method: "DELETE" });
      check("DELETE /identities/{id}（自清理）", d.status === 200);
      cid = "";
    }
  } finally {
    if (cid) await api(`/identities/${cid}`, { method: "DELETE" });
  }
} else {
  console.log("  - 未提供 admin 凭据，跳过管理面/写链路用例");
}

if (operatorToken) {
  { const r = await api("/admin/audit?limit=1", { token: operatorToken });
    check("RBAC：operator 访问 /admin/audit → 403", r.status === 403, `实际 ${r.status}`); }
  { const r = await api("/admin/backups", { token: operatorToken });
    check("RBAC：operator 访问备份列表 → 403", r.status === 403, `实际 ${r.status}`); }
  { const r = await api("/cluster/video", { token: operatorToken, method: "POST",
      body: { sample_ids: [], similarity_threshold: 0.5, min_cluster_size: 2 } });
    check("RBAC：operator 聚类空跑 → 200", r.status === 200, `实际 ${r.status}`); }
}

if (viewerToken) {
  { const r = await api("/admin/audit?limit=1", { token: viewerToken });
    check("RBAC：viewer 访问 /admin/audit → 403", r.status === 403, `实际 ${r.status}`); }
  { const r = await api("/identities", { token: viewerToken, method: "POST",
      body: { display_name: "__smoke_should_fail__" } });
    check("RBAC：viewer 建身份 → 403", r.status === 403, `实际 ${r.status}`); }
  { const r = await api("/samples?pending=true&limit=1", { token: viewerToken });
    check("RBAC：viewer 读接口不受限", r.status === 200, `实际 ${r.status}`); }
}

console.log(`\n== 结果：${pass} 通过 / ${fail} 失败 ==`);
process.exit(fail ? 1 : 0);
