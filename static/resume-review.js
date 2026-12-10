
'use strict';

const resumeReview = (() => {
  const el = id => document.getElementById(id);
  const editor = el('resume-editor');
  const panel = el('resume-review');
  const status = el('resume-gate-status');
  const result = el('resume-review-result');
  const comparison = el('resume-comparison');
  const preview = el('resume-clean-preview');
  const applyAll = el('resume-apply-all');
  const applySelected = el('resume-apply-selected');
  const viewToggle = el('resume-view-toggle');
  const restore = el('resume-restore');
  const buttons = [...document.querySelectorAll('[data-resume-run]')];
  let draft, loading = false, loaded = false, checking = false, revision = 0;
  let originalSnapshot = '';
  let appliedEvalId = null;
  let telemetry = Promise.resolve();

  async function request(url, body) {
    const options = body instanceof FormData ? {method:'POST', body} :
      body ? {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)} : {};
    const response = await fetch(url, options);
    const data = await response.json();
    if (!response.ok || data.error) throw new Error(data.error || '请求失败，请重试。');
    return data;
  }

  function logAction(evalId, action) {
    if (!evalId) return;
    telemetry = telemetry.then(() => request('/api/resume/action', {eval_id:evalId, action}))
      .catch(() => toast('编辑区已更新，采纳统计写入失败。'));
  }

  function resetDraft() {
    draft = null;
    panel.hidden = true;
    status.textContent = '';
    result.textContent = '';
    comparison.replaceChildren();
    preview.textContent = '';
    el('resume-summary').textContent = '';
    el('resume-feedback').value = '';
  }

  async function load() {
    if (loaded) return;
    loaded = true;
    const stamp = revision;
    try {
      const data = await request('/api/resume');
      if (revision === stamp) {
        editor.value = data.text || '';
        originalSnapshot = editor.value;
        restore.disabled = !originalSnapshot;
      }
    } catch (error) {
      loaded = false;
      toast(error.message);
    }
  }

  async function upload(input) {
    const file = input.files[0];
    if (!file) return;
    input.value = '';
    const form = new FormData();
    form.append('file', file);
    const stamp = ++revision;
    try {
      const data = await request('/api/resume/upload', form);
      if (revision !== stamp) return;
      resetDraft();
      editor.value = data.text || '';
      originalSnapshot = editor.value;
      appliedEvalId = null;
      restore.disabled = !originalSnapshot;
      toast('已解析');
    } catch (error) {
      toast(error.message);
    }
  }

  function syncActions() {
    const canApply = !!draft?.draftParts.length && !loading && !checking;
    applyAll.disabled = !canApply || draft.fact_check.block_apply_all;
    applySelected.disabled = !canApply || (!draft.applied && !draft.draftParts.some(part => part.selected));
    viewToggle.disabled = !draft || draft.fact_check.block_apply_all;
    buttons.forEach(button => { button.disabled = loading || checking; });
  }

  function showComparison(show) {
    comparison.hidden = !show;
    preview.hidden = show;
    viewToggle.textContent = show ? '切换纯净视图' : '切换对比视图';
  }

  function make(tag, className, text) {
    const node = document.createElement(tag);
    node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function addDiffText(card, lines, added, pieces) {
    if (!lines.length) return;
    const box = make('div', 'mb-2');
    box.append(make('span', 'small text-secondary', added ? '改稿（新增）' : '原稿（删除）'));
    const tag = added ? 'ins' : 'del';
    const text = make('div', 'resume-diff-text rounded border p-2 ' +
      (added ? 'bg-success-lt' : 'bg-danger-lt'));
    if (!pieces) text.append(make(tag, 'resume-diff-changed fw-semibold', lines.join('\n')));
    else {
      for (const piece of pieces) {
        if (added ? piece.removed : piece.added) continue;
        text.append(piece.added || piece.removed ? make(tag, 'resume-diff-changed fw-semibold', piece.value) :
          document.createTextNode(piece.value));
      }
    }
    box.append(text);
    card.append(box);
  }

  function renderPart(part, index) {
    const card = make('li', 'border rounded p-3');
    card.append(make('h4', 'mb-2', '改动 ' + (index + 1)));
    if (part.reasons.length) card.append(make('p', 'fw-semibold text-danger mb-2', part.reasons.join('；')));
    const pieces = part.before.length && part.after.length ?
      window.Diff?.diffChars(part.before.join('\n'), part.after.join('\n'), {maxEditLength:1200, timeout:50}) : null;
    addDiffText(card, part.before, false, pieces);
    addDiffText(card, part.after, true, pieces);

    const keep = make('button', 'btn btn-sm btn-outline-secondary', '恢复原段');
    keep.type = 'button';
    const accept = make('button', 'btn btn-sm btn-outline-primary', '采纳此段');
    accept.type = 'button';
    accept.setAttribute('aria-label', '采纳此段：改动 ' + (index + 1));
    keep.setAttribute('aria-label', '恢复原段：改动 ' + (index + 1));
    const label = make('span', 'small text-secondary align-self-center', '保留原段');
    const actions = make('div', 'd-flex flex-wrap gap-2');
    actions.append(accept, keep, label);

    let edited, verified;
    function syncPart() {
      const changed = edited && edited.value !== part.after.join('\n');
      accept.disabled = part.selected || !!(edited && (!changed || !verified.checked));
      keep.disabled = !part.selected;
      label.textContent = part.selected ? '已选中待应用' : '保留原段';
      syncActions();
    }
    if (part.reasons.length) {
      const editLabel = make('label', 'form-label', '编辑告警段');
      edited = make('textarea', 'form-control mb-2');
      edited.id = 'resume-edit-part-' + index;
      edited.rows = 3;
      edited.value = part.after.join('\n');
      editLabel.htmlFor = edited.id;
      verified = make('input', 'form-check-input');
      verified.type = 'checkbox';
      const checkLabel = make('label', 'form-check mb-2');
      checkLabel.append(verified, make('span', 'form-check-label', '已核实数据属实'));
      card.append(make('p', 'small text-secondary mb-2', '手动修正并确认，或保留原段。'), editLabel, edited, checkLabel);
      edited.addEventListener('input', () => {
        part.selected = verified.checked = false;
        syncPart();
      });
      verified.addEventListener('change', () => {
        if (!verified.checked) part.selected = false;
        syncPart();
      });
    }

    function markSelection(selected) {
      part.selected = selected;
      result.textContent = (selected ? '已选中' : '已恢复') + '改动 ' + (index + 1) + '。';
      syncPart();
      // Retain focus when the action just used becomes disabled.
      (selected ? keep : accept).focus();
    }
    accept.addEventListener('click', () => {
      if (accept.disabled) return;
      const value = edited?.value;
      part.selection = edited ? (value ? value.split('\n') : []) : part.after;
      markSelection(true);
    });
    keep.addEventListener('click', () => markSelection(false));
    card.append(actions);
    syncPart();
    return card;
  }

  function gateMessage(gate) {
    const details = [
      gate.added_numbers.length && '疑似新增数字：' + gate.added_numbers.join('、'),
      gate.altered_dates.length && '日期差异：' + gate.altered_dates.join('、'),
      gate.unresolved_placeholders.length && '有脱敏占位符尚未还原。',
      gate.missing_numbers.length && '省略数字：' + gate.missing_numbers.join('、'),
      ...gate.warnings,
    ].filter(Boolean);
    const intro = {
      block:'已暂停整篇应用。请逐条跳过或修正告警改动。',
      warn:'核对提醒：可继续应用。',
      pass:'已检查数字、日期和脱敏占位符。请核对措辞后应用。',
    }[gate.gate_level];
    return [intro, ...details].join(' ');
  }

  function renderDraft(data, original) {
    if (!data.fact_check || !Array.isArray(data.changes) || typeof data.resume !== 'string') {
      throw new Error('服务未返回事实核验结果，原文未修改。');
    }
    draft = {...data, original, draftParts:data.changes.map(part => ({...part, selected:false}))};
    const gate = data.fact_check;
    result.textContent = '';
    panel.hidden = false;
    status.className = 'rounded border p-2 mb-3 ' + ({
      block:'bg-danger-lt text-danger', warn:'bg-warning-lt text-warning-emphasis', pass:'bg-success-lt text-success',
    }[gate.gate_level] || '');
    status.textContent = gateMessage(gate);
    el('resume-summary').textContent = data.summary || '未返回修改摘要。';
    const usage = data.usage || {};
    el('resume-usage').textContent = [
      data.role_profile && '方向：' + data.role_profile,
      Number.isFinite(usage.latency_ms) && '用时：' + (usage.latency_ms / 1000).toFixed(1) + ' 秒',
      Number.isFinite(usage.prompt_tokens) && '输入：' + usage.prompt_tokens + ' Token',
      Number.isFinite(usage.completion_tokens) && '输出：' + usage.completion_tokens + ' Token',
      usage.attempts > 1 && '已自动重试一次',
    ].filter(Boolean).join(' · ');
    preview.textContent = data.resume;
    comparison.replaceChildren(...draft.draftParts.map(renderPart));
    if (data.changes.length === 0) {
      comparison.append(make('li', 'text-secondary', '没有检测到可应用的改动。'));
    }
    showComparison(true);
    syncActions();
    el('resume-review-title').focus();
  }

  async function run(mode, button) {
    if (loading || checking) return;
    const text = editor.value.trim();
    const jd = el('jd-input').value.trim();
    const feedback = el('resume-feedback').value.trim();
    if (!text) return toast('请先填写简历内容');
    if (mode === 'jd' && !jd) return toast('请粘贴岗位 JD');
    if (mode === 'refine' && (!draft || !feedback)) {
      el('resume-feedback').focus();
      return toast('请填写修改意见');
    }
    const original = mode === 'refine' ? draft.original : text;
    const body = mode === 'refine' ?
      {original_text:original, current_resume:draft.applied ? text : draft.resume, feedback} :
      mode === 'jd' ? {text, jd} : {text};
    const stamp = revision;
    loading = true;
    syncActions();
    const previous = button.innerHTML; // The original static button markup, never model data.
    button.textContent = '生成中…';
    try {
      const paths = {general:'optimize', jd:'optimize-jd', refine:'refine'};
      const data = await request('/api/resume/' + paths[mode], body);
      if (stamp !== revision) return toast('原文已更改，本次改稿未应用。');
      renderDraft(data, original);
      if (mode === 'refine') el('resume-feedback').value = '';
    } catch (error) {
      toast(error.message);
    } finally {
      loading = false;
      button.innerHTML = previous;
      syncActions();
    }
  }

  function assemble(current, confirmedOnly) {
    const lines = current.original.split('\n');
    const out = [];
    let pos = 0;
    for (const part of current.draftParts) {
      out.push(...lines.slice(pos, part.from_line));
      const selected = part.selected && (!confirmedOnly || part.reasons.length);
      out.push(...(selected ? part.selection : part.before));
      pos = part.to_line;
    }
    out.push(...lines.slice(pos));
    return out.join('\n');
  }

  function writeApplied(current, text, message, action) {
    if (!current.applied) {
      originalSnapshot = editor.value.trim() === current.original ? editor.value : current.original;
    }
    restore.disabled = false;
    current.applied = action !== 'restore_original';
    if (current.applied) appliedEvalId = current.eval_id;
    logAction(appliedEvalId, action);
    if (!current.applied) appliedEvalId = null;
    editor.value = text;
    result.textContent = message;
  }

  applyAll.addEventListener('click', () => {
    if (!draft || applyAll.disabled || draft.fact_check.block_apply_all) return;
    writeApplied(draft, draft.resume, '整篇修改稿已应用到编辑区。', 'apply_all');
    draft.draftParts.forEach(part => {
      part.selected = true;
      part.selection = part.after;
    });
    comparison.replaceChildren(...draft.draftParts.map(renderPart));
  });

  applySelected.addEventListener('click', async () => {
    if (!draft || applySelected.disabled) return;
    const current = draft;
    const stamp = revision;
    const text = assemble(current, false);
    const confirmed = assemble(current, true);
    checking = true;
    syncActions();
    result.textContent = '正在核验所选改动…';
    try {
      const data = await request('/api/resume/review', {original:current.original, draft:text, confirmed});
      if (draft !== current || revision !== stamp || text !== assemble(current, false) ||
          confirmed !== assemble(current, true)) {
        if (draft === current) result.textContent = '选择已改变，请重新应用。';
        return;
      }
      if (!data.may_apply) {
        result.textContent = '所选改动尚未通过核验。' + gateMessage(data.fact_check);
        return;
      }
      if (text === current.original && !appliedEvalId) {
        result.textContent = '选中的改动与原文相同，编辑区未修改。';
        return;
      }
      writeApplied(current, text, '所选改动已应用，未选改动保留原文。',
        text === current.original ? 'restore_original' : 'apply_partial');
    } catch (error) {
      if (draft === current) result.textContent = error.message;
    } finally {
      checking = false;
      syncActions();
    }
  });

  viewToggle.addEventListener('click', () => {
    if (draft && !draft.fact_check.block_apply_all) showComparison(comparison.hidden);
  });
  buttons.forEach(button => button.addEventListener('click', () => run(button.dataset.resumeRun, button)));
  el('resume-upload').addEventListener('change', event => upload(event.currentTarget));
  restore.addEventListener('click', () => {
    revision++;
    resetDraft();
    editor.value = originalSnapshot;
    logAction(appliedEvalId, 'restore_original');
    appliedEvalId = null;
    editor.focus();
    toast('已恢复原文');
  });
  editor.addEventListener('input', () => {
    revision++;
    if (draft) resetDraft();
  });
  return {load};
})();

