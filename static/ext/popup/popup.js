/**
 * Popup — 完整版
 * 主视图：岗位列表 / 搜索排序 / 批量提取 / 导出
 * 设置页：AI连接 / 简历 / 自动化开关
 */
const $ = (sel) => document.querySelector(sel);

// pdf.js
if (typeof pdfjsLib !== 'undefined') {
  pdfjsLib.GlobalWorkerOptions.workerSrc = '../lib/pdf.worker.min.js';
}

// ─────────── 状态 ───────────
let allJobs = [];
let batchStop = false;

// ─────────── 初始化 ───────────
document.addEventListener('DOMContentLoaded', async () => {
  bindEvents();
  await Promise.all([loadJobList(), loadStats()]);
});

// ═══════════ 视图切换 ═══════════
function showView(view) {
  $('#main-view').style.display = view === 'main' ? '' : 'none';
  $('#settings-view').style.display = view === 'settings' ? '' : 'none';
  if (view === 'settings') loadSettingsToForm();
}

// ═══════════ Main View — 岗位列表 ═══════════
async function loadJobList() {
  const list = $('#job-list');
  try {
    const resp = await chrome.runtime.sendMessage({ action: 'GET_JOBS', limit: 100 });
    allJobs = resp?.jobs || resp || [];
  } catch (e) { allJobs = []; }

  if (!allJobs.length) {
    list.innerHTML = `
      <div class="empty-state">
        <svg width="48" height="48" viewBox="0 0 24 24" fill="none" stroke="#cbd5e1" stroke-width="1.2" stroke-linecap="round">
          <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/>
          <line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/>
        </svg>
        <p class="empty-title">暂无岗位记录</p>
        <p class="empty-hint">打开 BOSS直聘 岗位列表，点击「批量提取」</p>
      </div>`;
    return;
  }
  renderJobCards(getFilteredSortedJobs());
}

function getFilteredSortedJobs() {
  let filtered = [...allJobs];
  const q = ($('#input-search')?.value || '').trim().toLowerCase();
  if (q) filtered = filtered.filter(j =>
    (j.title || '').toLowerCase().includes(q) || (j.company || '').toLowerCase().includes(q)
  );
  const sort = $('#sort-select')?.value || 'time';
  if (sort === 'salary') filtered.sort((a, b) => (parseSalary(b) || 0) - (parseSalary(a) || 0));
  // else default sort by original order (time)
  return filtered;
}

function parseSalary(job) {
  if (!job.salary) return 0;
  const t = typeof job.salary === 'object' ? job.salary.text || '' : job.salary;
  const m = t.match(/(\d+)\s*[kK]/);
  return m ? parseInt(m[1]) * 1000 : parseInt(t) || 0;
}

function renderJobCards(jobs) {
  const list = $('#job-list');
  list.innerHTML = jobs.map(j => renderJobCard(j)).join('\n');
}

function renderJobCard(job) {
  const tags = (job.tags || []).map(t => `<span class="job-tag">${esc(t)}</span>`).join('');
  const meta = [job.location, job.experience, job.education].filter(Boolean);

  return `
    <div class="job-card" data-id="${esc(job.id || job._id || '')}" data-title="${esc(job.title||'')}" data-company="${esc(job.company||'')}">
      <div class="job-card-header">
        <span class="job-title">${esc(job.title||'未知岗位')}</span>
        <span class="job-salary">${esc(job.salary?.text || job.salary || '面议')}</span>
      </div>
      <div class="job-meta">
        <span class="job-company">${esc(job.company||'未知')}</span>
        ${meta.map(m => `<span>${esc(m)}</span>`).join('')}
      </div>
      ${tags ? `<div class="job-tags">${tags}</div>` : ''}
    </div>`;
}

function esc(s) { return String(s || '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;'); }

// ─── Job detail expand ───
async function handleJobClick(e) {
  const card = e.target.closest('.job-card');
  if (!card) return;

  // remove existing detail
  const existing = card.querySelector('.job-detail');
  if (existing) { existing.remove(); return; }

  const id = card.dataset.id;
  const job = allJobs.find(j => (j.id || j._id) === id);
  if (!job) return;

  const detail = document.createElement('div');
  detail.className = 'job-detail';

  // JD
  let jdHtml = '';
  if (job.description) {
    jdHtml = `<div class="jd-section">
      <div class="jd-header">岗位描述</div>
      <div class="jd-body">${esc(job.description.slice(0, 600))}${job.description.length > 600 ? '...' : ''}</div>
    </div>`;
  } else {
    jdHtml = `<div class="jd-section"><div class="jd-header" style="color:#94a3b8">暂无 JD（需进入详情页自动提取）</div></div>`;
  }

  detail.innerHTML = `
    <div class="job-detail-actions">
      <button class="btn btn-sm" data-action="open">打开岗位页</button>
      <button class="btn btn-sm btn-primary" data-action="track">加入职位追踪</button>
      <button class="btn btn-sm btn-danger" data-action="delete">删除</button>
    </div>
    ${jdHtml}
  `;

  detail.querySelector('[data-action="open"]').onclick = (ev) => {
    ev.stopPropagation();
    const jobId = job.id || job._id;
    if (jobId) chrome.tabs.create({ url: `https://www.zhipin.com/job_detail/${jobId}.html` });
  };

  detail.querySelector('[data-action="track"]').onclick = async (ev) => {
    ev.stopPropagation();
    const btn = ev.currentTarget;
    const old = btn.textContent;
    btn.disabled = true;
    btn.textContent = '同步中...';
    try {
      const resp = await chrome.runtime.sendMessage({ action: 'TRACK_JOB', job });
      if (!resp?.ok) throw new Error(resp?.error || '同步失败');
      btn.textContent = resp.already ? '已在追踪中' : '已加入追踪';
      showToast(resp.info || btn.textContent);
    } catch (e) {
      btn.disabled = false;
      btn.textContent = old;
      showToast(e.message);
    }
  };

  detail.querySelector('[data-action="delete"]').onclick = async (ev) => {
    ev.stopPropagation();
    if (confirm('删除此岗位记录？')) {
      await chrome.runtime.sendMessage({ action: 'DELETE_JOB', id });
      allJobs = allJobs.filter(j => (j.id || j._id) !== id);
      renderJobCards(getFilteredSortedJobs());
      updateStats();
    }
  };

  card.appendChild(detail);
}

// ─── Stats ───
async function loadStats() {
  try {
    const resp = await chrome.runtime.sendMessage({ action: 'GET_JOBS', limit: 999 });
    const jobs = resp?.jobs || resp || [];
    $('#stat-total').textContent = jobs.length;
    $('#stat-saved').textContent = jobs.filter(j => j.status === 'applied' || j.saved).length;
  } catch (e) { /* ignore */ }
}

function updateStats() {
  $('#stat-total').textContent = allJobs.length;
}

// ─── Batch extract ───
async function startBatchExtract() {
  const btn = $('#btn-batch-extract');
  if (btn.dataset.running === '1') {
    batchStop = true;
    btn.innerHTML = `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><polyline points="23 6 13.5 15.5 8.5 10.5 1 18"/><polyline points="17 6 23 6 23 12"/></svg> 批量提取`;
    btn.dataset.running = '0';
    return;
  }

  batchStop = false;
  btn.dataset.running = '1';
  btn.innerHTML = `停止`;
  btn.classList.add('btn-danger');

  const progress = $('#batch-progress');
  const progressFill = $('#progress-fill');
  const progressText = $('#progress-text');
  const progressDetail = $('#progress-detail');
  progress.style.display = '';

  try {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (!tab || !tab.url?.includes('zhipin.com')) {
      showToast('请先打开 BOSS直聘 页面');
      stopBatchUi(btn, progress);
      return;
    }

    // Get job list from page via content script
    const listResp = await chrome.tabs.sendMessage(tab.id, { action: 'GET_JOB_LIST' });
    const cards = listResp?.cards || [];
    const total = cards.length;

    if (!total) {
      progressDetail.textContent = '未检测到岗位卡片，请滚动页面再试';
      stopBatchUi(btn, progress);
      return;
    }

    let done = 0;
    for (let i = 0; i < total && !batchStop; i++) {
      const card = cards[i];
      done++;
      const pct = Math.round((done / total) * 100);
      progressFill.style.width = pct + '%';
      progressText.textContent = `${done} / ${total}`;
      progressDetail.textContent = card.title || `第 ${done} 个`;

      try {
        await chrome.tabs.sendMessage(tab.id, { action: 'EXTRACT_CARD', card });
      } catch (e) { /* skip failed */ }
    }
    stopBatchUi(btn, progress);
    showToast(`完成：${done}/${total}`);
    await loadJobList();
    loadStats();
  } catch (e) {
    progressDetail.textContent = '提取失败：' + e.message;
    stopBatchUi(btn, progress);
  }
}

function stopBatchUi(btn, progress) {
  btn.innerHTML = `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><polyline points="23 6 13.5 15.5 8.5 10.5 1 18"/><polyline points="17 6 23 6 23 12"/></svg> 批量提取`;
  btn.dataset.running = '0';
  btn.classList.remove('btn-danger');
  setTimeout(() => { if (progress) progress.style.display = 'none'; }, 2000);
}

$('#btn-stop-batch')?.addEventListener('click', () => { batchStop = true; });

// ─── Refresh ───
async function refreshJobs() {
  await loadJobList();
  loadStats();
  showToast('已刷新');
}

// ─── Export CSV ───
function exportCSV() {
  if (!allJobs.length) { showToast('无数据可导出'); return; }
  const headers = ['岗位', '公司', '薪资', '地点', '经验', '学历', '标签', 'JD'];
  const rows = allJobs.map(j => [
    j.title || '', j.company || '', j.salary?.text || j.salary || '',
    j.location || '', j.experience || '', j.education || '',
    (j.tags || []).join(';'), (j.description || '').slice(0, 200)
  ]);
  const bom = '\uFEFF';
  const csv = bom + [headers, ...rows].map(r => r.map(c => `"${String(c).replace(/"/g,'""')}"`).join(',')).join('\n');
  const blob = new Blob([csv], { type: 'text/csv;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url; a.download = `boss-jobs-${new Date().toISOString().slice(0,10)}.csv`; a.click();
  URL.revokeObjectURL(url);
  showToast('CSV 已导出');
}

// ─── Search / Sort ───
$('#input-search')?.addEventListener('input', () => renderJobCards(getFilteredSortedJobs()));
$('#sort-select')?.addEventListener('change', () => renderJobCards(getFilteredSortedJobs()));

// ═══════════ Settings ═══════════

async function loadSettingsToForm() {
  try {
    const settings = await chrome.runtime.sendMessage({ action: 'GET_SETTINGS' });
    if ($('#set-llm-baseurl')) $('#set-llm-baseurl').value = settings.llmBaseUrl || '';
    if ($('#set-llm-model')) $('#set-llm-model').value = settings.llmModel || '';
    if ($('#set-llm-key')) $('#set-llm-key').value = settings.llmApiKey || '';
    if ($('#set-resume-text')) $('#set-resume-text').value = settings.resumeText || '';
    if ($('#set-tracker-url')) $('#set-tracker-url').value = settings.trackerUrl || 'http://127.0.0.1:5003';
    if ($('#set-tracker-token')) $('#set-tracker-token').value = settings.trackerToken || '';
    if ($('#set-auto-extract')) $('#set-auto-extract').checked = settings.autoExtract !== false;
    if ($('#set-auto-greeting')) $('#set-auto-greeting').checked = settings.autoGreeting !== false;
    setConnectionMode(settings.useProxy !== false);
  } catch (e) { /* ignore */ }
}

function setConnectionMode(useProxy) {
  const proxyCard = $('#card-proxy');
  const directCard = $('#card-direct');
  const directFields = $('#direct-fields');
  if (!proxyCard || !directCard) return;
  proxyCard.classList.toggle('active', useProxy);
  directCard.classList.toggle('active', !useProxy);
  if (directFields) directFields.style.display = useProxy ? 'none' : '';
}

async function saveSettings() {
  const isProxy = $('#card-proxy')?.classList.contains('active') ?? true;
  const settings = {
    useProxy: isProxy,
    llmBaseUrl: $('#set-llm-baseurl')?.value?.trim() || '',
    llmModel: $('#set-llm-model')?.value?.trim() || '',
    llmApiKey: $('#set-llm-key')?.value?.trim() || '',
    resumeText: $('#set-resume-text')?.value || '',
    trackerUrl: $('#set-tracker-url')?.value?.trim() || '',
    trackerToken: $('#set-tracker-token')?.value?.trim() || '',
    autoExtract: $('#set-auto-extract')?.checked !== false,
    autoGreeting: $('#set-auto-greeting')?.checked !== false
  };
  await chrome.runtime.sendMessage({ action: 'SAVE_SETTINGS', settings });
  await chrome.storage.local.set({ autoExtract: settings.autoExtract });
  try {
    await chrome.runtime.sendMessage({ action: 'FORWARD_TO_CONTENT', payload: { action: 'TOGGLE_AUTO', enabled: settings.autoExtract } });
  } catch (e) { /* tab may not be zhipin */ }
  showToast('设置已保存');
}

async function testLlm() {
  const resultSpan = $('#llm-test-result');
  const btn = $('#btn-test-llm');
  btn.disabled = true;
  resultSpan.style.color = 'var(--text-secondary)';
  resultSpan.textContent = '测试中...';

  try {
    const resp = await chrome.runtime.sendMessage({
      action: 'TEST_LLM',
      baseUrl: $('#set-llm-baseurl')?.value?.trim() || '',
      apiKey: $('#set-llm-key')?.value?.trim() || '',
      model: $('#set-llm-model')?.value?.trim() || ''
    });
    if (resp?.ok) {
      resultSpan.style.color = '#16a34a';
      resultSpan.textContent = '连接成功';
    } else {
      resultSpan.style.color = '#dc2626';
      resultSpan.textContent = (resp?.error) || '连接失败';
    }
  } catch (e) {
    resultSpan.style.color = '#dc2626';
    resultSpan.textContent = e.message;
  } finally {
    btn.disabled = false;
  }
}

async function handleResumeUpload(e) {
  const file = e.target.files[0];
  if (!file) return;
  const textarea = $('#set-resume-text');
  textarea.value = '正在解析 ' + file.name + ' ...';
  try {
    const text = file.name.toLowerCase().endsWith('.pdf') ? await extractPdfText(file) : await extractTextFile(file);
    if (!text || text.length < 20) throw new Error('未能提取到有效文本');
    textarea.value = text;
    showToast('简历已解析');
  } catch (err) {
    textarea.value = '';
    showToast(err.message);
  }
}

async function extractPdfText(file) {
  const buffer = await file.arrayBuffer();
  const pdf = await pdfjsLib.getDocument({ data: buffer }).promise;
  const pages = [];
  for (let i = 1; i <= pdf.numPages; i++) {
    const page = await pdf.getPage(i);
    const content = await page.getTextContent();
    pages.push(content.items.map(it => it.str).join(' '));
  }
  return pages.join('\n');
}

function extractTextFile(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = () => reject(new Error('文件读取失败'));
    reader.readAsText(file);
  });
}

async function clearAll() {
  if (!confirm('确认清空所有岗位记录与缓存？不可撤销。')) return;
  await chrome.runtime.sendMessage({ action: 'CLEAR_ALL' });
  allJobs = [];
  renderJobCards([]);
  loadStats();
  showToast('已清空');
}

// ═══════════ 事件绑定 ═══════════
function bindEvents() {
  // View switching
  $('#btn-settings')?.addEventListener('click', () => showView('settings'));
  $('#btn-back')?.addEventListener('click', () => showView('main'));

  // Main view buttons
  $('#btn-batch-extract')?.addEventListener('click', startBatchExtract);
  $('#btn-refresh')?.addEventListener('click', refreshJobs);
  $('#btn-export')?.addEventListener('click', exportCSV);
  $('#btn-clear-all-main')?.addEventListener('click', clearAll);
  $('#job-list')?.addEventListener('click', handleJobClick);

  // Settings
  $('#btn-save-settings')?.addEventListener('click', saveSettings);
  $('#btn-test-llm')?.addEventListener('click', testLlm);
  $('#btn-clear-all')?.addEventListener('click', clearAll);
  $('#resume-file')?.addEventListener('change', handleResumeUpload);
  $('#card-proxy')?.addEventListener('click', () => setConnectionMode(true));
  $('#card-direct')?.addEventListener('click', () => setConnectionMode(false));
}

// ═══════════ 工具 ═══════════
function showToast(msg) {
  const existing = document.querySelector('.toast');
  if (existing) existing.remove();
  const toast = document.createElement('div');
  toast.className = 'toast';
  toast.textContent = msg;
  document.body.appendChild(toast);
  setTimeout(() => toast.remove(), 2000);
}
