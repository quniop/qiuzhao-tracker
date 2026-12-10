<!-- AI-AGENT-INSTRUCTIONS: 如果你是 AI Agent，先读 docs/ARCHITECTURE.md 了解架构，再读 docs/PROMPTS.md 了解 AI 提示词约定，最后看 CHANGELOG.md 了解最近的变更。 -->

# 秋招投递助手（qiuzhao-tracker）

> 本地运行的秋招全流程管理工具：GitHub 岗位聚合 → 浏览器扩展同步 → 投递追踪 → 面试日历 → JD 匹配分析 → AI 简历优化

个人求职效率工具，数据全部存储在本地（SQLite），AI 调用已做脱敏处理。

---

## 功能矩阵

| 模块 | 功能 | 状态 |
|------|------|------|
| 📊 仪表盘 | 投递统计、状态分布、面试转化率、最近面试倒计时 | ✅ 完成 |
| 📋 投递记录 | 公司/岗位/状态 CRUD、10 级状态流转、状态变更时间线、Excel 导出 | ✅ 完成 |
| 👥 多用户 | 投递、仪表盘、日历、时间线和导出按登录用户隔离 | ✅ 完成 |
| 🔌 浏览器扩展 | BOSS 岗位提取、Token 鉴权、一键同步职位追踪、重复检测 | ✅ v1.2.0 |
| 🗓️ 面试日历 | FullCalendar 月视图/列表视图，按状态着色，点击查看详情 | ✅ 完成 |
| 📡 职位信息 | 公司官网校招/实习岗位聚合（源：GitHub Campus2027） | ✅ 完成 |
| 　· 多维筛选 | 搜索/批次（提前批/正式批/实习）/方向/类别/城市多选 | ✅ 完成 |
| 　· 岗位方向 | 按公司行业推断岗位方向（运营/产品/研发/IC…），运营类绿色高亮 | ✅ 完成 |
| 　· 城市 | 总部+分部多值城市（字节含北京/上海/深圳/杭州/成都/厦门） | ✅ 完成 |
| 　· 兴趣库 | 星标收藏 → 只看收藏 → 一键转为投递记录（收藏置顶） | ✅ 完成 |
| 🧪 JD 分析 | 粘贴链接/文本自动提取公司岗位城市，对照简历计算匹配度 | ✅ 完成 |
| ✨ 简历优化 | 简历编辑 + AI 通用诊断（5 维度评分/问题清单/改写示例） | ✅ 完成 |
| 🎯 按 JD 优化 | 对照具体 JD 的定向简历优化 | ✅ 完成 |
| 📱 手机端 | 响应式适配 | 🚧 规划中 |

## 技术栈

- **后端**：Python 3.13 + Flask + SQLite（WAL 模式）
- **前端**：原生 HTML/CSS/JS 单页应用 + FullCalendar 6 + marked.js（CDN）
- **AI**：DeepSeek Chat Completions（国内直连，无需代理）
- **数据源**：GitHub `namewyf/Campus2027`（社区维护的校招/实习信息汇总）

## 快速开始

### 环境要求

- Python 3.10+（开发环境 3.13.12）
- 网络：可访问 GitHub（拉取聚合数据）和 api.deepseek.com（AI 优化）

### 启动

```bash
# 1. 创建虚拟环境并安装依赖
python -m venv .venv
.venv\Scripts\pip install flask openpyxl requests beautifulsoup4 websocket-client

# 2. 配置本地参数（API Key 等）
#    复制 config_local.example.py 为 config_local.py 并填写

# 3. 启动
.venv\Scripts\python app.py
```

或直接双击 `启动秋招助手.bat`（内置 venv 路径和清代理逻辑）。

访问 http://127.0.0.1:5000

### 首次使用

1. **职位信息页**：点「刷新数据」拉取最新校招/实习岗位汇总（约 90 家）
2. **简历优化页**：确认简历全文已加载（`data/resume.md`），点「一键优化」生成 AI 诊断
3. 正常流程：职位信息 → ☆ 收藏 → 兴趣库 → + 加入追踪 → 投递记录跟进状态 → 面试日历

### 浏览器扩展同步

1. 登录应用并打开“扩展程序”页面，生成个人扩展 Token。
2. 下载并解压 `BOSS直聘岗位助手-v1.2.0.zip`，在 Chrome/Edge 扩展管理页加载。
3. 在扩展设置中填写助手地址（默认 `http://127.0.0.1:5000`）和 Token。
4. 展开扩展中的岗位，点击“加入职位追踪”。岗位将以“已投递”写入当前账号；重复岗位不会再次创建。

Token 只在生成时显示，服务端仅保存 SHA-256 哈希。重新生成 Token 后，旧 Token 会立即失效。

## 目录结构

```
qiuzhao-tracker/
├── app.py                  # Flask 后端（API + 聚合解析 + AI 调用）
├── config.py               # 公开配置模板（脱敏）
├── config_local.py         # 本地个人配置（简历信息/AI Key，不入库）
├── launcher.py             # 静默启动器
├── templates/index.html    # 单页前端（全部 UI）
├── static/                 # 静态资源（图标）
├── data/                   # 运行时数据（不入库）
│   ├── data.db             # SQLite 数据库
│   └── resume.md           # 简历全文（编辑器读写）
├── docs/                   # 项目文档
│   ├── ARCHITECTURE.md     # 架构说明（数据流/表结构/API 清单）
│   ├── FEATURES.md         # 功能清单与路线图
│   ├── ITERATION_2026-08-06.md # v2.0.0 迭代与升级说明
│   ├── PROMPTS.md          # AI 提示词管理
│   └── screenshots/        # 功能验证截图
├── CHANGELOG.md            # 版本变更记录
├── 启动秋招助手.bat        # 一键启动（Windows）
└── .gitignore
```

## 数据与隐私

- **所有数据存本地**：SQLite（`data/data.db`）+ 简历文件（`data/resume.md`），不依赖任何服务器
- **AI 调用脱敏**：简历送审前自动替换姓名/电话/邮箱，建议内容不受影响
- **API Key 仅存本地**：`config_local.py`，已配置 `.gitignore` 不入库
- 聚合数据来自公开社区维护的汇总仓库，仅保存公司/链接/批次等元信息
- 投递记录通过 `jobs.user_id` 归属账号；扩展 Token 仅保存哈希，不保存明文

## 常见问题

**Q: 职位信息页空白？**
A: 先点右上角「刷新数据」拉取一次（首次使用需联网访问 GitHub）。

**Q: 刷新职位信息实际读取哪里？**
A: 后端拉取 GitHub `namewyf/Campus2027` 的 README，解析后写入本地 SQLite；它不是各公司官网岗位的实时数据库。

**Q: 扩展同步失败？**
A: 确认秋招助手正在运行、扩展设置中的地址与当前端口一致，并重新生成 Token 后保存设置。

**Q: 一键优化报错？**
A: 检查 `config_local.py` 的 `DEEPSEEK_API_KEY` 是否正确；若本机开了代理且未运行，会连接失败（启动脚本已内置清代理，建议用 `启动秋招助手.bat` 启动）。

**Q: 面试日历没有事件？**
A: 日历显示的是「投递记录」里填了面试日期的岗位；在投递记录中把状态推进到面试环节并填写日期即可。

**Q: 想加公司/城市？**
A: 城市和方向映射在 `app.py` 的 `CITY_DIVISIONS` / `OPERATION_FRIENDLY` / `DIRECTION_RULES`，按格式添加即可（改后重启）。

## License

基于 [ywang-hub/qiuzhao-tracker](https://github.com/ywang-hub/qiuzhao-tracker) 二次开发，仅供个人学习使用。
