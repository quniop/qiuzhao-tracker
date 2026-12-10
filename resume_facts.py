
"""Deterministic resume review. Anchor matching is not semantic fact verification."""
import re
import unicodedata
from collections import Counter
from decimal import Decimal, localcontext
from difflib import SequenceMatcher

_PHONE = r'(?<!\d)(?:(?:[+＋]?[8８][6６])[ \u00a0\u3000-]?)?[1１][3-9３-９]\d[ \u00a0\u3000-]?\d{4}[ \u00a0\u3000-]?\d{4}(?!\d)'
_EMAIL = r'(?<![\w.+-])[\w.+-]+[@＠][\w-]+(?:[.．][\w-]+)+'
_PLACEHOLDER = re.compile(r'\[RESUME_PII_[A-Z]+_\d+\]|X同学|1X{10}|x@x\.com', re.I)
_NAME = r'(?:[\u3400-\u9fff·]{2,10}|[A-Z][A-Za-z\'-]{1,24}(?:[ \t]+[A-Z][A-Za-z\'-]{1,24}){0,3})'
_LABELED_NAME = re.compile(rf'(?m)^[ \t]*(?:[#>*]+[ \t]*)?姓名[*_]*[ \t]*[:：][ \t]*[*_]*({_NAME})(?=[ \t|*，,；;]|$)')
_NAME_HEADING = re.compile(rf'(?m)^[ \t]*#[ \t]+({_NAME})[ \t]*$')

_YEAR = r'(?:19|20)\d{2}'
_MONTH = r'(?:0?[1-9]|1[0-2])(?!\d)'
_DAY = r'(?:0?[1-9]|[12]\d|3[01])(?!\d)'
_DATE = rf'{_YEAR}(?:\.{_MONTH}(?:\.{_DAY})?|/{_MONTH}(?:/{_DAY})?|-(?:{_MONTH})(?:-{_DAY}(?![.年/]))?|年(?:{_MONTH}月(?:{_DAY}日)?)?)'
_END = r'(?:至今|现在|目前|present)'
_SHORT_MONTH = rf'{_MONTH}月?'
_DATES = re.compile(
    rf'(?<![\d.])(?:(?P<first>{_DATE}|{_YEAR}(?!\d))[ \t]*(?:[-–—~～]|至|到)[ \t]*'
    rf'(?P<second>{_DATE}|{_YEAR}(?!\d)|{_END}|{_SHORT_MONTH}(?![%％.]))|(?P<single>{_DATE}))', re.I)
_CN_DIGITS = '零一二三四五六七八九'
_CN_NUMBER = r'[零〇一二两三四五六七八九十百千万亿]{1,32}'
_UNIT = r'个月|百分点|个|万元|亿元|元|人次|人|笔|件|单|项|次|条|份|款|家|场|天|周|月|年|小时|分钟|倍|页|届|万|亿|%|[kKmM](?![A-Za-z])'
_VALUES = re.compile(
    rf'(?P<cnpercent>百分之{_CN_NUMBER})(?P<cnplus>\+)?|'
    rf'(?P<num>[+-]?(?:\d{{1,3}}(?:,\d{{3}})+|\d+)(?:\.\d+)?)(?P<plus>\+)?[ \t]*(?P<unit>{_UNIT})?|'
    rf'(?P<cn>{_CN_NUMBER})[ \t]*(?P<cnunit>{_UNIT})'
)
_ORDINAL = re.compile(r'(?m)^([ \t]*(?:>[ \t]*)*)\d{1,3}[.)][ \t]+')


def redact_inputs(original, *extra, configured_name=''):
    """Use request-scoped tokens and restore only values present in the original."""
    sources = (original, *extra)
    names = {name for field in sources for name in _LABELED_NAME.findall(field)}
    for field in sources:
        first_line = field.lstrip().split('\n', 1)[0]
        heading = _NAME_HEADING.fullmatch(first_line)
        if heading and re.search(rf'{_PHONE}|{_EMAIL}', '\n'.join(field.splitlines()[:5])):
            if heading[1] not in {'简历', '个人简历', '个人资料', '求职简历', '校招简历', '我的简历', 'Resume', 'Curriculum Vitae'}:
                names.add(heading[1])
    if len(configured_name) >= 2:
        names.add(configured_name)
    patterns = [('PHONE', _PHONE), ('EMAIL', _EMAIL)]
    if names:
        patterns.append(('NAME', '|'.join(map(re.escape, sorted(names, key=len, reverse=True)))))
    matcher = re.compile('|'.join(f'(?P<{kind}>{pattern})' for kind, pattern in patterns))
    raw_input = '\n'.join(sources).upper()
    tokens = {}
    restore = {}
    def redact(field, is_original):
        def replace(match):
            kind, value = match.lastgroup, match[0]
            key = (kind, value)
            if key not in tokens:
                n = len(tokens) + 1
                token = f'[RESUME_PII_{kind}_{n}]'
                while token in raw_input or token in tokens.values():
                    n += 1
                    token = f'[RESUME_PII_{kind}_{n}]'
                tokens[key] = token
            token = tokens[key]
            if is_original:
                restore[token] = value
            return token
        return matcher.sub(replace, field)


    return [redact(field, index == 0) for index, field in enumerate(sources)], restore


def restore_resume(text, replacements):
    return _PLACEHOLDER.sub(lambda m: replacements.get(m[0].upper(), m[0]), text)


def _chinese_number(text):
    digits = {c: i for i, c in enumerate(_CN_DIGITS)} | {'两': 2, '〇': 0}
    if all(c in digits for c in text):
        return str(int(''.join(str(digits[c]) for c in text)))
    for c, scale in [('亿', 10**8), ('万', 10**4)]:
        if c in text:
            left, _, right = text.partition(c)
            return str(int(_chinese_number(left or '一')) * scale + int(_chinese_number(right or '零')))
    total = digit = 0
    for i, c in enumerate(text):
        if c in digits:
            digit = digits[c]
        else:
            total += (digit or (i == 0)) * {'十': 10, '百': 100, '千': 1000}[c]
            digit = 0
    return str(total + digit)


def _date_key(match):
    def point(text, year=None):
        if re.fullmatch(_END, text, re.I):
            return '至今'
        numbers = re.findall(r'\d+', text)
        if len(numbers[0]) < 4:
            numbers.insert(0, year)
        return '.'.join([numbers[0], *[f'{int(n):02d}' for n in numbers[1:]]])
    if match['single']:
        return point(match['single'])
    first = point(match['first'])
    return first + '—' + point(match['second'], first[:4])


def _anchors(text):
    text = unicodedata.normalize('NFKC', text)
    placeholders = Counter(m[0].upper() for m in _PLACEHOLDER.finditer(text))
    text = _PLACEHOLDER.sub(' ', text)
    text = re.sub(_EMAIL, ' ', re.sub(_PHONE, ' ', text))
    text = _ORDINAL.sub(r'\1', text)
    dates, values = Counter(), Counter()
    spellings = {}
    def date(match):
        key = _date_key(match)
        dates[key] += 1
        spellings.setdefault(('date', key), Counter())[match[0]] += 1
        return ' '
    text = _DATES.sub(date, text)
    for match in _VALUES.finditer(text):
        p = match.groupdict()
        scale = p['unit'] or p['cnunit'] or ('%' if p['cnpercent'] else '')
        scale = {'K': 'k', 'M': 'm'}.get(scale, scale)
        n = (p['num'].replace(',', '') if p['num'] else
             _chinese_number(p['cn'] or p['cnpercent'][3:]))
        # Preserve precision when normalizing standard Chinese magnitudes.
        magnitude = {'万元': (4, '元'), '亿元': (8, '元'), '万': (4, ''), '亿': (8, '')}.get(scale)
        with localcontext() as ctx:
            ctx.prec = len(n) + 10
            amount = Decimal(n)
            if magnitude:
                power, scale = magnitude
                amount = amount.scaleb(power)
            value = format(amount, 'f')
        if '.' in value:
            value = value.rstrip('0').rstrip('.')
        if value == '-0':
            value = '0'
        key = value + ('+' if p['plus'] or p['cnplus'] else '') + scale
        values[key] += 1
        spellings.setdefault(('value', key), Counter())[match[0].rstrip()] += 1
    return dates, values, placeholders, spellings


def verify_fact_anchors(original, optimized):
    old_dates, old_numbers, _, old_forms = _anchors(original)
    dates, numbers, placeholders, forms = _anchors(optimized)
    added = sorted((numbers - old_numbers).elements())
    missing = sorted((old_numbers - numbers).elements())
    date_changes = [
        f'{kind} {key}'
        for kind, delta in [('新增', dates - old_dates), ('缺失', old_dates - dates)]
        for key in sorted(delta.elements())
    ]
    warnings = []
    if missing:
        warnings.append('改稿省略了原文数字，请核对是否可以省略。')
    if any(
        sum(old_forms[k].values()) == sum(forms[k].values()) and old_forms[k] != forms[k]
        for k in old_forms.keys() & forms.keys()
    ):
        warnings.append('部分数字或日期仅改变了写法，请核对。')
    block = bool(added or date_changes or placeholders)
    return {
        'gate_level': 'block' if block else 'warn' if warnings else 'pass',
        'block_apply_all': block,
        'added_numbers': added,
        'altered_dates': date_changes,
        'unresolved_placeholders': sorted(placeholders.elements()),
        'missing_numbers': missing,
        'warnings': warnings,
    }


def review_resume(original, optimized):
    check = verify_fact_anchors(original, optimized)
    old_lines, new_lines = original.split('\n'), optimized.split('\n')
    changes = []
    hard_dates = {d.split(' ', 1)[1] for d in check['altered_dates']}
    hard_numbers = set(check['added_numbers'])
    matcher = SequenceMatcher(None, old_lines, new_lines)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == 'equal':
            continue
        before, after = old_lines[i1:i2], new_lines[j1:j2]
        bd, _, _, _ = _anchors('\n'.join(before))
        ad, av, ap, _ = _anchors('\n'.join(after))
        reasons = []
        if hard_dates.intersection(bd.keys() | ad.keys()):
            reasons.append('日期与原文不一致')
        if hard_numbers.intersection(av):
            reasons.append('疑似新增数字')
        if ap:
            reasons.append('脱敏占位符未还原')
        changes.append({'from_line': i1, 'to_line': i2, 'before': before, 'after': after, 'reasons': reasons})
    if check['block_apply_all'] and not any(change['reasons'] for change in changes):
        for change in changes:
            change['reasons'].append('请核对整稿事实告警')
    return {'fact_check': check, 'changes': changes}

