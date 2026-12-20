<template>
    <section class="help">
      <h2>使用帮助</h2>
      <div class="row chips">
        <a v-for="s in nav" :key="s.id" :href="'#' + s.id">{{ s.label }}</a>
      </div>
  
      <h3 id="concept">〇 基本概念与原理</h3>
      <ul>
        <li><b>身份 / 样本 / 特征</b>：身份 = 一个人；样本 = 一张人脸（原图 + 对齐图 + 质量分）；特征 = 样本在某模型下的向量。1 身份 : N 样本 : N 特征——特征按 model_id 隔离，同一张脸可在多个模型下各有一套。</li>
        <li><b>向量空间</b>：识别、比对、聚类等一切"按向量"的操作，只发生在<b>当前激活管线</b>的空间里；一张脸的特征归属在<b>入库那一刻</b>由当时的激活模型决定。切换管线后需「跨模型迁移」把旧样本特征补到新空间（设置页）。</li>
        <li><b>pending / active</b>：样本没有状态列——identity_id 为空 = 待分配（pending），已指派身份 = active。</li>
        <li><b>FAISS 索引</b>：加速 1:N 检索，可随时由数据库重建（设置页「重建索引」）；模型表「一致」列 = 库中特征数 == 索引条数。</li>
        <li><b>聚类铁律</b>：核查只产出建议，绝不直接改库；点「执行 / 确认入库」才提交，逐动作事务、逐条返回成败。</li>
        <li><b>状态保持</b>：分页卡切换不会重置页面（KeepAlive）；摄像头在切走时会自动关闭以保护隐私。</li>
      </ul>
  
      <h3 id="wb">① 图像工作台</h3>
      <ul>
        <li><b>流程</b>：选图/拖拽 → 自动检测 → 点击检测框选中人脸 → 识别(1:N) 或 入库。</li>
        <li><b>识别状态</b>：matched 命中 / ambiguous 有候选但低于匹配阈值（需人工确认）/ no_match 无匹配 / index_empty 当前模型索引为空（通常刚切换管线，先去设置页迁移）/ quality_rejected 质量不足。</li>
        <li><b>并入此身份</b>：候选行按钮，把当前选中人脸以 policy=index 入库到该身份（只 enroll 选中的那张脸）。</li>
        <li><b>批量识别全部</b>：对图内每张人脸依次识别，输出每脸最优候选——适合"这张合影里都有谁"。</li>
        <li><b>1:1 比对</b>：两张图各检测一张脸算余弦相似度，与阈值（默认 0.35，configs/models.yaml 的 api.verify_threshold）比较。</li>
        <li><b>入库 policy=index</b>：只取点选的检测框；policy=best/all 用于整图多脸（接口能力，页面默认 index）。</li>
      </ul>
  
      <h3 id="cam">② 摄像头</h3>
      <ul>
        <li><b>安全上下文</b>：getUserMedia 要求 localhost 或 HTTPS；局域网 IP 直接访问会被浏览器拒绝。</li>
        <li><b>抓拍队列</b>：当前帧存入"最近抓拍"（保留 12 张），点击缩略图载入工作台详查；镜像仅影响预览，不影响抓拍。</li>
        <li><b>自动识别</b>：按选定间隔（2/3/5/10 秒）抓帧送 1:N 识别，显示最优候选摘要；串行执行避免 GPU 抢占。</li>
        <li><b>隐私</b>：切换分页卡自动关闭摄像头与定时器；回页需重新开启。</li>
      </ul>
  
      <h3 id="id">③ 身份库</h3>
      <ul>
        <li><b>列表</b>：服务端分页（每页数量可调/跳页）+ 服务端全局排序（名称/样本数/创建时间）+ 搜索（名称、外部ID）。</li>
        <li><b>图片列与看图器</b>：单击缩略图弹出；滚轮缩放、拖拽平移、旋转、适应/1:1、全屏、原图/对齐图切换、下载；←/→ 翻页，Esc 关闭。</li>
        <li><b>全库核查</b>：对全库 active 样本按余弦相似度层次聚类。阈值 = 两两相似度归同簇的门槛；最小簇 = 小于该人数的簇视为噪声。</li>
        <li><b>合并建议</b>：同簇出现 ≥2 个身份 → 小身份并入大身份（样本多者为主），附理由与组内相似度；<b>散落提示</b>：同一身份样本散在多簇 → 需人工看图判断拆到哪，系统不自动给动作。</li>
        <li><b>待执行清单</b>：merge 合并身份 / move 移动样本 / create 新建身份收纳 / discard 丢弃；执行按清单顺序逐条提交，失败项保留可重试；成功后自动复查聚类。</li>
      </ul>
  
      <h3 id="pool">④ 待分配池</h3>
      <ul>
        <li>视频导入"保持待处理"的样本、未指派的导入结果都在这里；来源筛选 + 多选批量：指派到已有身份 / 新建身份收纳 / 丢弃（不可恢复）。</li>
        <li>按期清理调用 /admin/purge-pending，删除 N 天前全部 pending（含图片与特征）。</li>
      </ul>
  
      <h3 id="vid">⑤ 视频导入</h3>
      <ul>
        <li><b>抽帧参数</b>：interval_s 抽帧间隔（秒）；max_frames 最多处理帧数；max_faces_per_frame 每帧最多入库人脸；start_s/end_s 抽取区间（0 = 全片）；keep_video 保留视频文件。近重复人脸按 dedup_threshold 抑制。</li>
        <li><b>异步任务</b>：导入返回 task_id，页面轮询进度；完成后自动拉取 pending 批次并聚类。</li>
        <li><b>聚类面板</b>：阈值滑块实时重聚；组内可把样本"移动到…"其它组；每组四动作——新建身份入库 / 归入已有身份 / 保持待处理 / 丢弃；仅提交前三类，逐组返回成败。</li>
        <li><b>缺特征</b>：提示 N 张缺特征 → 到设置页对该管线执行迁移后重新聚类。</li>
        <li><b>取消任务</b>：处理中可点「取消任务」，已入库的部分样本保留并自动载入批次继续聚类；状态 cancelling = 取消中。</li>
      </ul>
  
      <h3 id="set">⑥ 设置</h3>
      <ul>
        <li><b>模型表</b>：radio 切换激活管线（预构建权重，缺权重即失败）；embeddings / index / 一致 三列判断可用性；「重建索引」以数据库为准重建 FAISS。</li>
        <li><b>切换确认与缺口估算</b>：预计待迁移 ≈ active 样本数 − 该管线已有特征数（估算口径）。</li>
        <li><b>跨模型迁移（reextract）</b>：对全部 active 样本用目标管线重新提特征；单次上限 500，重复执行直到"新增/更新 = 0"即迁完；已有特征默认跳过，勾选覆盖则重算；索引随迁移同步写入。目标管线可选非当前管线（提前备好新空间，切换零空窗）。</li>
        <li><b>数据治理 / 体检</b>：按天清理待分配样本；ok / degraded（模型未就绪）。</li>
      </ul>
  
      <h3 id="admin">⑦ 管理（admin 角色）</h3>
      <ul>
        <li><b>用户与角色</b>：viewer 查看 / operator 日常操作 / admin 系统管理；停用立即失效。</li>
        <li><b>备份与恢复</b>：zip 全量（可选含图片）；恢复前自动 pre_restore 快照；恢复覆盖当前库，务必先停任务。</li>
        <li><b>审计日志</b>：分页（每页 20/50/100/200，上下页/跳页）+ 表头点击排序（时间/操作者/动作/对象）。</li>
        <li><b>表达式搜索</b>：字段 运算符 值，AND / OR / NOT / 括号组合，相邻条件可省略 AND，值含空格用引号。字段：action actor entity_type entity_id detail ts；运算符：= != ~=（包含）> >= < <=（ts 比较，格式 2025-01-31 或 2025-01-31 10:00）。示例：action~=identity · actor=admin and ts>=2025-01-01 · (entity_type=sample or action~=purge) and not detail~="测试"。</li>
        <li><b>分组统计</b>：按 action/actor/entity_type/entity_id 分组计数（与表达式叠加），条数/名称排序。</li>
        <!-- <div><b>导出 CSV</b>：按当前表达式与排序导出全部匹配记录（非当前页；含 BOM，Excel 直接打开）。</div> -->
        <li><b>导出 CSV</b>：按当前表达式与排序导出全部匹配记录（非当前页；含 BOM，Excel 直接打开）。</li>
        <li><b>身份包导入 / 导出</b>：单身份 zip = 样本图片 + 可选特征。含特征跨机可直接检索；不含则导入时按当前激活管线自动重提。</li>
      </ul>
  
      <h3 id="faq">⑧ 常见问题</h3>
      <ul>
        <li><b>"样本在模型 X 下均无特征"</b>：特征空间错位——数据入库时的模型 ≠ 当前激活模型。自检：设置页模型表或 GET /admin/index-status；处理：对激活管线执行迁移（重复至新增=0），或临时切回旧管线。</li>
        <li><b>识别总是无命中 / index_empty</b>：同上，激活模型索引为空 → 先迁移。</li>
        <li><b>控制台 /api/ext/* 404</b>：浏览器插件请求被代理转发，无害；可将 vite 代理收窄到 /api/v1。</li>
        <li><b>局域网打不开摄像头</b>：需 HTTPS（见摄像头章节）。</li>
        <li><b>切页后列表数据不是最新</b>：状态保持的设计结果——管理/待分配池自动刷新，其余页面点「刷新」。</li>
      </ul>
    </section>
  </template>
  <script setup>
  const nav = [
    { id: 'concept', label: '概念' }, { id: 'wb', label: '工作台' }, { id: 'cam', label: '摄像头' },
    { id: 'id', label: '身份库' }, { id: 'pool', label: '待分配池' }, { id: 'vid', label: '视频导入' },
    { id: 'set', label: '设置' }, { id: 'admin', label: '管理' }, { id: 'faq', label: 'FAQ' },
  ]
  </script>
  <style scoped>
  .help { max-width: 980px; }
  .chips a { display: inline-block; padding: 3px 12px; margin: 0 6px 6px 0; border: 1px solid var(--line2);
             border-radius: 999px; color: var(--accent); text-decoration: none; font-size: 13px; }
  .help h3 { border-top: 1px dashed var(--line); padding-top: 14px; }
  .help li { margin: 6px 0; line-height: 1.7; }
  </style>
  