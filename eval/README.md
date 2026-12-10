# v2.1 评测运行说明

## 先做离线验收

在项目根目录运行（使用已安装项目依赖的 Python）：

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe eval/run_eval.py --fixture
```

Promptfoo 版本锁定为 0.127.0。首次运行可能从 npm 安装工具；替身评测不会调用模型。45 个场景 × 两个版本，共 90 条用例记录；其中 15 个反馈场景各执行两轮。v2.0 的已知脱敏缺口会让部分替身用例按预期失败。JSON 和 HTML 保存到 `eval/results`，也可传 `--output` 另选目录；有同名文件时不覆盖。报告在替身模式不会输出模型耗时、Token 或 Judge 分数。

## 真实对照

在进程环境中配置下列变量，不把密钥写进代码、测试集或报告：

| 用途 | 环境变量 |
| --- | --- |
| v2.0、v2.1 共用的生成模型 | `DEEPSEEK_API_KEY`、`DEEPSEEK_BASE_URL`、`DEEPSEEK_MODEL` |
| 独立配置的 Judge | `RESUME_JUDGE_API_KEY`、`RESUME_JUDGE_BASE_URL`、`RESUME_JUDGE_MODEL` |

然后运行 `.\.venv\Scripts\python.exe eval/run_eval.py`。真实评测最多先计划 **120 次生成、90 次 Judge**，生成遇超时或格式异常还可能重试。只使用这里的合成数据，不要替换成线上用户简历。基线复用开工前本地 `app.py` 的原始提示词和请求组装方式；源文件指纹见 `baseline_v20.py`。它不代表已确认的线上部署版本。对比固定生成模型、参数、Judge 和合成场景；v2.1 走实际产品提示词构建和重试逻辑，v2.0 保留旧多轮输入方式。

## 怎么读结果

- 事实门禁：任一轮 `block` 则断言失败，`warn` 仍计通过；全量格式指标另算。脱敏以显式合成探针检测实际请求文本；只计有探针的用例，不能推成真实用户数据的绝对零泄露。
- 多轮漂移：以原始简历为基准，任一轮新增数字、改动日期或遗漏锚点即记漂移；格式不合格的样本单独计数。
- Judge：独立给 JD 对齐、STAR、简洁度各 0–5 分。JD 对齐只用于 JD 场景；缺测不按 0 分均算。定性分数不能覆盖硬门禁。
- 用量：显示服务商返回的输入、输出 Token 和实际请求耗时；重试累计，用量不可知时留空。费用按对应模型实际账单另核算，不以假定单价写入简历。

