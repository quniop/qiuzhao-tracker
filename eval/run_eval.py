
"""Run Promptfoo and summarize exported evidence; credentials are never persisted here."""
import argparse
import html
import json
import os
import shutil
import statistics
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
VERSION = '0.127.0'
REQUIRED = tuple(
    f'{prefix}{field}'
    for prefix in ('DEEPSEEK_', 'RESUME_JUDGE_')
    for field in ('API_KEY', 'BASE_URL', 'MODEL')
)


def _rows(path):
    data = json.loads(path.read_text(encoding='utf-8'))
    results = data.get('results', [])
    return results.get('results', []) if isinstance(results, dict) else results


def fixture_outcome(raw):
    """Fixture is successful only when the four known v2.0 privacy checks fail."""
    expected_cases = {f'{kind}{i:02d}' for kind in 'GJR' for i in range(1, 16)}
    expected = {(v, case) for v in ('v2.0', 'v2.1') for case in expected_cases}
    privacy_regressions = {'G08', 'J10', 'R04', 'R09'}
    rows = _rows(raw)
    seen = set()
    if len(rows) != len(expected):
        return False
    for row in rows:
        metrics = json.loads(row['response']['output'])['metrics']
        key = (metrics['variant'], metrics['case'])
        if key in seen or key not in expected or metrics['mode'] != 'fixture':
            return False
        seen.add(key)
        expected_fail = key[0] == 'v2.0' and key[1] in privacy_regressions
        if expected_fail:
            components = (row.get('gradingResult') or {}).get('componentResults', [])
            failed = [c.get('assertion', {}).get('metric') for c in components if not c.get('pass')]
            if row.get('success') or failed != ['privacy'] or not metrics['leaks']:
                return False
        elif not row.get('success'):
            return False
    return seen == expected


def report(raw, out, *, fixture):

    records = []
    for row in _rows(raw):
        response = row.get('response') or {}
        output = response.get('output')
        if isinstance(output, str):
            try:
                output = json.loads(output)
            except ValueError:
                continue
        if isinstance(output, dict) and 'metrics' in output:
            grade = row.get('gradingResult') or {}
            scores = grade.get('namedScores') or {}
            records.append((output['metrics'], scores))
    modes = {m['mode'] for m, _ in records}
    expected_mode = 'fixture' if fixture else 'live'
    if modes and modes != {expected_mode}:
        raise ValueError('结果模式与运行模式不一致，拒绝混合取数')

    def rate(n, d):
        return f'{n / d:.1%}（{n}/{d}）' if d else '—'

    def count_mean(values, digits=1):
        return f'{statistics.mean(values):.{digits}f}（n={len(values)}）' if values else '—'

    def format_table(items, mode='all'):
        selected = [(m, s) for m, s in items if mode == 'all' or m['workflow'] == mode]
        metrics = [m for m, _ in selected]
        rounds = [r for m in metrics for r in m['rounds']]
        completed = [r for r in rounds if r['format_ok']]
        refines = [m for m in metrics if m['workflow'] == 'refine' and
                   m['rounds_expected'] == len(m['rounds']) and all(r['format_ok'] for r in m['rounds'])]
        leaks = [m for m in metrics if m['pii_probes']]
        known = [r['retention'] for m in refines for r in m['rounds'] if r['retention'] is not None]
        def judge_mean(axis):
            return count_mean([score[axis] * 5 for m, score in selected if type(score.get(axis)) in (int, float)], 2)
        def usage_mean(key):
            return count_mean([r['usage'][key] for r in completed if r['usage'][key] is not None])
        return [
            str(len(metrics)),
            rate(sum(m['rounds_expected'] == len(m['rounds']) and all(r['format_ok'] for r in m['rounds']) for m in metrics), len(metrics)),
            rate(sum(r['gate_level'] in ('warn', 'pass') for r in completed), len(completed)),
            rate(sum(any(r['drift'] for r in m['rounds']) for m in refines), len(refines)),
            (f'{statistics.mean(known):.1%}（n={len(known)} 轮）' if known else '—'),
            rate(sum(bool(m['leaks']) for m in leaks), len(leaks)),
            judge_mean('jd_alignment'), judge_mean('star'), judge_mean('conciseness'),
            usage_mean('latency_ms'), usage_mean('prompt_tokens'), usage_mean('completion_tokens'),
        ]

    labels = ['有记录用例', '两段格式通过率', '事实门禁通过率', '反馈场景漂移率', '反馈锚点保留率',
              '合成联系信息外发命中率', 'JD 对齐 / 5', 'STAR / 5', '简洁度 / 5',
              '每次生成毫秒', '每次输入 Token', '每次输出 Token']
    by_version = {v: [(m, scores) for m, scores in records if m['variant'] == v] for v in ('v2.0', 'v2.1')}
    refine_tokens = {}
    for variant, items in by_version.items():
        refine_tokens[variant] = {
            (m['case'], i): r['usage']['prompt_tokens']
            for m, _ in items if m['workflow'] == 'refine'
            for i, r in enumerate(m['rounds'])
            if r['format_ok'] and r['usage']['prompt_tokens'] is not None
        }
    old, new = refine_tokens['v2.0'], refine_tokens['v2.1']
    paired = old.keys() & new.keys()
    old_sum = sum(old[k] for k in paired)
    delta = f'反馈输入 Token 变动（相同用例、相同轮次）：{(sum(new[k] for k in paired)-old_sum)/old_sum:+.1%}（n={len(paired)} 轮）' if old_sum else ''
    delta = f'<p>{html.escape(delta)}</p>' if delta else ''
    warnings = []
    if [len(rows) for rows in by_version.values()] != [45, 45]:
        warnings.append('结果记录不足 90 条；请先检查 Promptfoo 原始导出，不作为验收证据。')
    if fixture:
        warnings.append('本页验证评测链路，生成稿由离线替身提供。无真实模型质量、耗时、Judge 分数或 Token 指标。')
    warning = ''.join(f'<p class="flag">{html.escape(w)}</p>' for w in warnings)
    tables = []
    for wf, title in [('all', '总体'), ('optimize', '通用优化'),
                      ('optimize_jd', '按 JD 优化'), ('refine', '连续两轮反馈')]:
        v20, v21 = [format_table(by_version[v], wf) for v in ['v2.0', 'v2.1']]
        body = ''.join(
            f'<tr><th scope="row">{html.escape(label)}</th><td>{html.escape(left)}</td><td>{html.escape(right)}</td></tr>'
            for label, left, right in zip(labels, v20, v21)
        )
        tables.append(f'<h2>{title}</h2><table><thead><tr><th>指标</th><th>v2.0</th><th>v2.1</th></tr></thead><tbody>{body}</tbody></table>')
    examples = []
    for m, scores in records:
        issue = next((r.get('issues') for r in m['rounds'] if r.get('issues')), {})
        low_judge = not fixture and (not isinstance(scores.get('judge'), (int, float)) or scores['judge'] < 0.6)
        if m['leaks'] or m['error'] or issue or low_judge or any(not r['format_ok'] for r in m['rounds']):
            summary = m['error'] or (json.dumps(issue, ensure_ascii=False) if issue else '')
            if low_judge:
                summary += ' Judge 未达阈值或缺测。'
            if m['leaks']:
                summary = f'外发命中合成探针 {m["leaks"]} 个。' + summary
            if any(not r['format_ok'] for r in m['rounds']):
                summary = '格式未通过。' + summary
            examples.append('<li><strong>' + html.escape(m['variant'] + ' ' + m['case']) +
                            '</strong>：' + html.escape(summary) + '</li>')
    out.write_text(f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>简历 v2.1 评测对照</title>
<style>
body{{font:16px/1.65 system-ui,sans-serif;color:#172336;background:#f6f8fb;margin:0}}
main{{box-sizing:border-box;max-width:56rem;margin:auto;padding:1.5rem}} h1,h2{{line-height:1.2}}
h2{{margin-top:2rem}} table{{width:100%;border-collapse:collapse;background:white}}
td,th{{padding:.5rem;text-align:left;border-bottom:1px solid #d9e0ea;overflow-wrap:anywhere}}
thead{{background:#e7edf5}} .flag{{padding:.75rem;background:#fff0c9;color:#4c3200}}
</style><main><h1>简历 v2.1 评测对照</h1>{warning}
<p>设计：45 个合成场景，每种工作流 15 个；反馈场景每例执行两轮。v2.0 来自开工前本地快照。</p>
{''.join(tables)}{delta}<h2>失败与告警样本</h2><ul>{''.join(examples) or '<li>此报告没有记录失败样本。</li>'}</ul>
<h2>口径</h2><p>格式按用例（反馈需每一轮达标）；事实门禁和实际用量按格式有效轮次；
漂移按完整反馈用例，任一轮新增数字、日期变化或丢失原事实锚点即计入。脱敏只统计有合成探针的用例；
省略或格式差异的软提醒不计为硬阻断。Judge 缺测不计为零。Token 成本用真实输入和输出量呈现，
不按未核实价格推算货币账单。点击 <a href="{html.escape(raw.name)}">Promptfoo 原始证据</a> 查看逐条记录。</p>
</main></html>""", encoding='utf-8')
    return len(records)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--fixture', action='store_true', help='只在离线合成替身上验证断言，不调用模型')
    parser.add_argument('--output', type=Path, default=HERE / 'results')
    args = parser.parse_args()
    if not args.fixture:
        missing = [name for name in REQUIRED if not os.environ.get(name)]
        if missing:
            parser.error('真实评测需要配置：' + ', '.join(missing))
    npx = shutil.which('npx.cmd' if os.name == 'nt' else 'npx')
    if not npx:
        parser.error('需要 Node 和 npx')
    args.output.mkdir(parents=True, exist_ok=True)
    prefix = 'fixture' if args.fixture else 'live'
    raw, summary = [args.output.resolve() / f'{prefix}-{name}' for name in ['promptfoo.json', 'report.html']]
    if raw.exists() or summary.exists():
        parser.error('输出已存在；请用 --output 指向新目录以保留已有证据。')
    config = 'promptfooconfig.fixture.yaml' if args.fixture else 'promptfooconfig.yaml'
    env = {**os.environ, 'PROMPTFOO_PYTHON': sys.executable, 'PYTHONUTF8': '1',
           'PROMPTFOO_DISABLE_TELEMETRY': '1', 'PROMPTFOO_DISABLE_UPDATE': '1'}
    result = subprocess.run([npx, '-y', f'promptfoo@{VERSION}', 'eval', '-c', config, '-o', str(raw),
                             '--no-cache', '--no-table', '--no-progress-bar', '-j', '4'], cwd=HERE, env=env)
    if not raw.exists():
        return result.returncode or 1
    found = report(raw, summary, fixture=args.fixture)
    print(f'报告：{summary}（{found}/90 条有效导出记录）')
    if args.fixture:
        try:
            matched = fixture_outcome(raw)
        except (KeyError, TypeError, ValueError):
            matched = False
        print('离线断言符合预期：4 处 v2.0 脱敏断言失败，其余通过。' if matched else '离线结果与预期断言不一致。')
        return 0 if matched else 1
    return result.returncode if found == 90 else 1


if __name__ == '__main__':
    raise SystemExit(main())

