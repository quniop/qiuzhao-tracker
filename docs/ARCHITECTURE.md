# 架构说明

## 1. 总览

```
┌─────────────────────────────────────────────────────┐
│  前端（templates/index.html 单页应用）                │
│  仪表盘 / 投递记录 / 职位信息 / 浏览器扩展 / JD分析 / 简历优化 │
└──────────────┬──────────────────────────────────────┘
               │ REST API (JSON)
┌──────────────▼──────────────────────────────────────┐
│  Flask 后端（app.py）                                 │
│  · 投递记录 API          · 聚合岗位 API               │
│  · 面试日历 API          · 简历读写/优化 API          │
│  · JD 分析 API           · 扩展 Token / 同步 API     │
└───────┬──────────────┬──────────────┬───────────────┘
        │              │              │
   SQLite (data.db)  resume.md     DeepSeek API
   投递/聚合/时间线     简历全文       AI 优化/匹配
```

## 2. 数据表（SQLite，WAL 模式）

### jobs — 投递记录

| 字段 | 说明 |
|------|------|
| id | 主键 |
| user_id | 所属用户 ID，所有个人投递查询的隔离条件 |
| company / position | 公司 / 岗位 |
| jd_url | JD 链接 |
| channel | 渠道（官网校招 / BOSS直聘…） |
| apply_date | 投递日期 |
| status | 状态（待投递→已投递→初筛中→笔试→一面→二面→终面→Offer，及已拒/挂） |
| match_level | 匹配度（高/中/低） |
| city / salary | 城市 / 薪资 |
| notes | 备注 |
| jd_raw / match_analysis | JD 原文 / 匹配分析（JSON） |
| interview_date | 面试日期（日历数据源） |

### extension_tokens — 扩展连接凭据

| 字段 | 说明 |
|------|------|
| user_id | Token 对应的用户，每个用户最多一个有效 Token |
| token_hash | Token 的 SHA-256 哈希，服务端不保存明文 |
| created_at | 生成时间 |

### status_log — 状态变更时间线

| 字段 | 说明 |
|------|------|
| job_id | 关联 jobs.id（级联删除） |
| old_status / new_status | 变更前后状态 |
| changed_at | 变更时间 |

### aggregated_jobs — 聚合岗位（公司官网校招/实习汇总）

| 字段 | 说明 |
|------|------|
| company | 公司名 |
| category | 行业类别（互联网&&AI / 外企 / 游戏…） |
| batch | 批次（校招提前批 / 校招正式批 / 实习） |
| url | 官方投递链接 |
| status_text | 招聘状态文字 |
| update_date | 汇总源更新日期 |
| source | 数据源（Campus2027） |
| **directions** | 岗位方向（运营/产品/市场/电商…，`/` 分隔） |
| **city** | 城市（总部+分部，`/` 分隔，如 `北京/上海/成都`） |
| **favorite** | 兴趣库标记（0/1） |
| **imported_job_id** | 已导入投递记录的 jobs.id（防重复导入） |

## 3. API 清单

### 投递 / 仪表盘

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | /api/dashboard | 仪表盘统计 |
| GET | /api/jobs | 投递记录列表 |
| POST | /api/jobs | 新增投递 |
| PUT | /api/jobs/\<id\> | 更新（自动记状态变更、自动填投递日期） |
| DELETE | /api/jobs/\<id\> | 删除 |
| GET | /api/jobs/\<id\>/timeline | 状态时间线 |
| GET | /api/export | 导出 Excel |

以上接口均从登录会话读取 `current_user.id`，只操作该用户的 `jobs` 记录。

### 浏览器扩展

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | /api/auth/extension-token | 查询当前用户是否已配置 Token |
| POST | /api/auth/extension-token | 生成新 Token，并撤销旧 Token |
| DELETE | /api/auth/extension-token | 撤销当前 Token |
| POST | /api/extension/jobs | Bearer Token 鉴权后写入对应用户的投递记录 |

### 面试日历

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | /api/calendar | 所有含面试日期的记录 |

### 聚合岗位

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | /api/aggregate/refresh | 从数据源拉取并入库（带重试） |
| GET | /api/aggregate/jobs | 列表 + 筛选（search/batch/direction/category/cities/fav） |
| POST | /api/aggregate/jobs/\<id\>/import | 一键转为投递记录 |
| POST | /api/aggregate/jobs/\<id\>/favorite | 收藏/取消收藏 |

### 简历 / AI

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | /api/resume | 读取简历全文 |
| POST | /api/resume | 保存简历全文 |
| POST | /api/resume/optimize | 通用 AI 优化（脱敏后送审） |
| POST | /api/analyze | JD 分析（链接/文本 → 匹配分析） |

## 4. 数据流

### 聚合岗位链路

```
GitHub Campus2027 (markdown 表格)
  → _parse_campus_md（批次/类别/公司/链接/日期解析，html.unescape）
  → _infer_directions（行业→岗位方向） + _infer_city（公司→城市）
  → aggregated_jobs 入库（UNIQUE(company,batch,source) 去重）
  → 职位信息页（多维筛选 + 兴趣库）
  → import → jobs（投递记录，带来源备注）
  → 跟进状态 → interview_date → 面试日历
```

### AI 优化链路

```
resume.md → GET /api/resume → 前端编辑器 → POST /api/resume/optimize
  → _sanitize_resume（姓名/电话/邮箱脱敏）
  → DeepSeek chat completions（RESUME_OPTIMIZE_SYSTEM 提示词）
  → Markdown 报告 → marked.js 渲染
```

### 扩展同步链路

```
BOSS 页面 → 扩展提取岗位 → 用户点击“加入职位追踪”
  → Authorization: Bearer <token>
  → token_hash 查找 user_id
  → 链接或公司+岗位去重
  → jobs 写入（channel=浏览器扩展，status=已投递）
  → 仪表盘按 user_id 统计
```

## 5. 关键设计决策

1. **公司级聚合而非岗位级**：数据源为社区维护的公司级汇总（Campus2027），不抓各公司官网具体岗位（官网结构年年变，爬虫不可持续，GitHub 同类项目全部弃坑）
2. **岗位方向 = 行业推断 + 白名单**：运营友好公司（字节/腾讯/小红书等 20+ 家）强制标注运营方向，其余按行业类别推断
3. **多值城市**：总部 + 主要分部，避免漏掉分部岗位（字节厦门分部等）
4. **本地优先**：数据全在本地 SQLite；AI 调用脱敏；API Key 存 config_local.py 不入库
5. **清代理启动**：本机可能配置了未运行的代理环境变量（127.0.0.1:10809），启动脚本统一清除，避免国内直连被黑洞拦截
6. **用户数据隔离**：聚合职位是共享数据；投递记录、仪表盘、日历和导出按 `jobs.user_id` 隔离
7. **扩展最小权限**：扩展使用独立可撤销 Token，不读取网页登录 Cookie；服务端只保存哈希
