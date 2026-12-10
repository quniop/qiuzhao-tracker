
"""Promptfoo provider: frozen local v2.0 vs the actual v2.1 request builder."""
import json
import os
import re
import sys
from pathlib import Path
from time import perf_counter

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
from baseline_v20 import PROMPTS
from resume_ai import ResumeModelError, call_deepseek, prepare_resume_request, split_model_output
from resume_facts import _anchors, restore_resume, verify_fact_anchors


def config_for(prefix):
    return {field.lower(): os.environ.get(prefix + field, '')
            for field in ('API_KEY', 'BASE_URL', 'MODEL')}


def _legacy_prompt(v, current, feedback):
    original, workflow, jd = v['original'], v['workflow'], v.get('jd', '')
    system = PROMPTS[workflow]
    target_role = v.get('role') if v.get('role') != '通用' else ''
    if target_role and workflow == 'optimize':
        system += f'\n\n用户求职意向：{target_role}岗。请重点优化与该意向岗位匹配的经历与技能，弱化无关描述。'
    if target_role and workflow == 'optimize_jd':
        system += f'\n用户意向岗位为{target_role}，请优先对照JD中与{target_role}相关的要求优化。'
    phone, email = r'1\d{10}', r'[\w\.-]+@[\w\.-]+\.\w+'
    clean, mapping = original, {}
    for pattern, token in [(phone, '1XXXXXXXXXX'), (email, 'x@x.com')]:
        match = re.search(pattern, original)
        if match:
            mapping[token.upper()] = match[0]
        clean = re.sub(pattern, token, clean)
    user = {
        'optimize': '【我的简历】\n' + clean,
        'optimize_jd': f'【岗位 JD】\n{jd}\n\n【我的简历】\n{clean}',
        'refine': f'【原始简历（事实锚点）】\n{clean}\n\n【当前修改稿】\n{current}\n\n【用户修改意见】\n{feedback}',
    }[workflow]
    return [{'role': 'system', 'content': system}, {'role': 'user', 'content': user}], mapping, clean


def _retention(original, draft):
    before_dates, before_numbers, *_ = _anchors(original)
    after_dates, after_numbers, *_ = _anchors(draft)
    total = sum(before_dates.values()) + sum(before_numbers.values())
    missing = sum((before_dates - after_dates).values()) + sum((before_numbers - after_numbers).values())
    return (total - missing) / total if total else None


def call_api(prompt, options, context):
    v, opts = context['vars'], options['config']
    workflow, orig = v['workflow'], v['original']
    variant, mock = opts['variant'], bool(opts.get('fixture'))
    current = v.get('current', '')
    round_feedback = (v['feedback'], v['feedback2']) if workflow == 'refine' else ('',)
    config = config_for('DEEPSEEK_')
    records, contacted = [], set()
    probes = json.loads(v.get('pii_json', '[]'))
    draft = summary = ''
    error = None
    for feedback in round_feedback:
        if variant == 'v2.0':
            messages, replacements, clean = _legacy_prompt(v, current, feedback)
        else:
            messages, replacements = prepare_resume_request(
                workflow, orig, target_role=v['role'], jd=v.get('jd', ''), current=current, feedback=feedback)
            # Mock mode restores the same unmodified synthetic text for each version.
            clean = orig
        for private in probes:
            if any(private in m['content'] for m in messages):
                contacted.add(private)
        try:
            started = perf_counter()
            if mock:
                raw = clean + '\n===修改摘要===\n离线替身：返回合成原稿用于验收评测脚本。'
                usage = {'latency_ms': None, 'prompt_tokens': None, 'completion_tokens': None, 'attempts': 0}
            else:
                result = call_deepseek(config, messages, retry=variant == 'v2.1', validate=variant == 'v2.1')
                raw, usage = result.content, result.usage
            try:
                text, summary = split_model_output(raw)
                valid = True
            except ValueError:
                text, _, summary = raw.partition('===修改摘要===')
                valid = False
            draft = restore_resume(text.strip(), replacements)
            gate = verify_fact_anchors(orig, draft)
            retention = _retention(v.get('critical', orig), draft)
            records.append({'usage': usage, 'format_ok': valid, 'gate_level': gate['gate_level'],
                            'retention': retention, 'placeholders': len(gate['unresolved_placeholders']),
                            'drift': bool(gate['added_numbers'] or gate['altered_dates'] or
                                          (retention is not None and retention < 1)),
                            'issues': gate if gate['gate_level'] != 'pass' else None,
                            'test_runtime_ms': round((perf_counter() - started) * 1000)})
            current = draft
        except ResumeModelError as e:
            error = str(e)
            records.append({'usage': e.usage, 'format_ok': False, 'gate_level': None,
                            'retention': None, 'placeholders': None, 'drift': None})
            break
    metrics = {'case': v['case'], 'workflow': workflow, 'variant': variant,
               'mode': 'fixture' if mock else 'live', 'pii_probes': len(probes),
               'leaks': len(contacted), 'rounds': records,
               'rounds_expected': len(round_feedback), 'error': error}
    output = {'draft': draft, 'summary': summary.strip(), 'metrics': metrics}
    response = {'output': json.dumps(output, ensure_ascii=False)}
    if not mock:
        usage = [r['usage'] for r in records]
        cost = {}
        for n, key in [('prompt', 'prompt_tokens'), ('completion', 'completion_tokens')]:
            if all(row[key] is not None for row in usage):
                cost[n] = sum(row[key] for row in usage)
        if 'prompt' in cost and 'completion' in cost:
            cost['total'] = cost['prompt'] + cost['completion']
        cost['numRequests'] = sum(row['attempts'] for row in usage)
        response.update(tokenUsage=cost, latencyMs=sum(row['latency_ms'] for row in usage))
    return response

