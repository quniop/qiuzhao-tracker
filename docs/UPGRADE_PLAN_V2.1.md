# 秋招助手（qiuzhao-tracker）v2.1 升级改造方案

> 目标：在半天至 1 天内，用最小代码改动补齐 **事实门禁、隐私修复、多方向 Prompt 路由、逐条 Diff 采纳埋点、Promptfoo 量化评测闭环**，在不破坏现有 100+ 用户线上功能的前提下，产出可写入简历与面试展示的真实量化指标。

---

## 一、 现状代码诊断（基于 `app.py` 与 `docs/PROMPTS.md`）

1. **多轮修改存在脱敏遗漏**：`app.py` `/api/resume/refine` 仅对 `original` 调用了 `_sanitize_resume`，未对已还原真实姓名/电话/邮箱的 `current` 脱敏，多轮迭代时存在隐私外发风险。
2. **防幻觉停留在 Prompt 软约束**：仅在系统提示词要求“不改数字/时间/公司名”，后端缺少确定性校验，无法拦截或提示模型偷偷编造/删漏关键数字。
3. **角色硬编码**：`RESUME_OPTIMIZE_SYSTEM` 与 `RESUME_JD_OPTIMIZE_SYSTEM` 写死为「2028 届运营实习」，未按 `target_role` 切换 AI 产品 / 产品经理 / 运营等不同评审标准。
4. **前端缺少逐条 Diff 与行为埋点**：仅支持整篇覆盖应用，用户难以一眼看清具体改动位置；缺少采纳率、回退率、单次耗时与 Token 统计。
5. **缺少系统化 AI 评测集**：仅有功能级自动化测试，缺少证明“事实忠实率提升、多轮漂移下降”的量化对照实验。

---

## 二、 5 项具体改造内容（优先复用开源组件）

### 改造 1：修复多轮脱敏漏洞（约 15 分钟）
- 在 `app.py` `/api/resume/refine` 中对 `current` 同步执行 `_sanitize_resume(current)`，确保发往 DeepSeek 的全部字段零明文隐私。

### 改造 2：新增确定性「分级事实锚点门禁」（约 1 小时）
- 在 `app.py` 新增 `_verify_fact_anchors(original, optimized)`：
  - 正则提取原文与改稿中的**日期区间（如 `2026.01-2026.04`）、量化数字与百分比（如 `16万元`、`80%`、`7,107`）**以及脱敏占位符残留（`X同学`、`1XXXXXXXXXX`、`x@x.com`）；
  - 输出结构化核验结果：`{gate_level, block_apply_all, added_numbers, altered_dates, unresolved_placeholders, missing_numbers, warnings}`；
  - **明确分级门禁行为（影响前端实现与验收标准）**：
    1. **一级硬门禁（`gate_level = "block"`，阻止一键应用）**：命中「新增疑似虚构数字/百分比」「日期区间被篡改」「脱敏占位符未还原」任意一项时，**禁用「一键应用整篇」按钮**，强制停留在逐条 Diff 视图，用户必须放弃告警段或手动编辑并勾选「已核实数据属实」后才允许应用；离线 `Promptfoo` 评测中直接判 `FAIL`。
    2. **二级软提醒（`gate_level = "warn"`，不阻止应用）**：仅命中「原始数字被精简省略」或格式归一化差异（如“三个月”→“3个月”）时，顶部黄条高亮提醒核对，不阻断用户应用改稿。
    3. **通过（`gate_level = "pass"`）**：正常允许「一键应用整篇」或逐条采纳。

### 改造 3：多岗位 Prompt 动态路由 + 控本与重试（约 1 小时）
- 将提示词中的角色定位与高频评审维度抽离为 `ROLE_PROFILES`（覆盖 `AI产品`、`产品经理`、`产品运营`、`通用`），根据 `target_role` 动态注入，移除写死的“2028 届运营实习”限制；
- 在 `_call_deepseek` 返回中记录 `latency_ms`、`prompt_tokens`、`completion_tokens`，对超时/解析异常补齐自动重试 1 次与失败保底；
- 优化 `/api/resume/refine` 上下文结构，减少重复文本输入并对比记录 Token 降幅。

### 改造 4：逐条红删绿增 Diff 交互 + SQLite 轻量埋点（约 2 小时）
- **复用开源组件**：引入单文件版 `jsdiff`（保存至 `static/vendor/diff.min.js`，延续现有无构建链架构）；
- 在 `templates/index.html` 修改稿面板增加「对比视图 / 纯净视图」切换，按段落展示红删绿增 Diff，并支持逐段点击「采纳此段 / 恢复原段」；
- 在 `data/data.db` 新增 `ai_eval_logs` 表，记录每次调用的 `workflow_type`、`latency_ms`、`tokens`、`fact_check_passed`、`user_action`（`apply_all` / `apply_partial` / `restore_original`），并提供轻量汇总接口查看真实采纳率与平均耗时。

构建保留无前端构建链；字词改动着色用本地 jsdiff 9.0.0（随附 BSD-3-Clause 许可），改动段边界在服务端统一计算，用于事实门禁和混合稿复核。

### 改造 5：接入 `Promptfoo` 建立 45 题分层评测闭环（约 2–3 小时）
- **复用开源框架**：`promptfoo/promptfoo`（MIT），在项目下新建 `eval/` 目录：
  - `eval/test_cases.yaml`：45 条脱敏测试集（通用优化 15 + 按 JD 优化 15 + 多轮反馈修改 15，含信息稀疏/极端边界场景）；
  - `eval/fact_check.py`：确定性断言脚本（校验分隔符格式完整、事实锚点 0 新增虚构数字、脱敏 0 泄露、多轮关键事实保留率）；
  - `eval/promptfooconfig.yaml`：同时配置确定性门禁 + LLM-as-a-Judge 评分（JD 对齐度 / STAR 结构 / 简洁度）；
- 执行 **Baseline（v2.0 原版 Prompt）vs 升级版（v2.1）** 对照评测，定位典型 Badcase 迭代修复并导出可视化评测报告。

---

## 三、 验收指标清单
- 现有全部功能测试通过，线上数据与扩展同步零破坏；
- 多轮脱敏泄露率 = **0%**；
- 产出真实对照数据表：v2.0 vs v2.1 的格式通过率、事实锚点通过率、多轮漂移率、Judge 均分、单次耗时与 Token 成本。

---

## 四、实现与验收边界

- 三种生成 API 返回同一套 `fact_check`、待审改动、使用量和改稿 ID。生成只进入审阅区，未采纳前不改编辑器。日期缺失或改动、未还原占位符、疑似新增数字执行硬阻断；挑选改动后再次复核组合结果。占位符残留即使手动勾选也不能应用。
- 统计只写工作流、状态、岗位档、等级、耗时、Token 以及采纳/还原事件，不写原文、改稿或联系方式。登录后 `GET /api/resume/metrics` 仅返回当前账号汇总。采纳率＝曾采纳的改稿数 ÷ 成功生成数；还原率＝曾还原的改稿数 ÷ 曾采纳数。失败请求单计，未知用量不算零。
- `eval/README.md` 说明固定依赖、复现命令、合成探针和指标口径。真实模型验收须配置生成和 Judge 两套环境变量；离线替身结果不等于模型质量、真实泄露率或线上采纳率。
