/**
 * Content Script —— 注入 BOSS直聘 页面（精简版）
 *
 * 职责：
 * 1. 仅在【岗位详情页】自动提取岗位 JD + 详细信息，发给 Background 存储
 * 2. 详情页自动生成 LLM 打招呼语，以浮动卡片展示（复制 / 重新生成）
 * 3. 响应 Popup 指令（自动提取开关）
 */

(function () {
  'use strict';

  // ─────────────── 状态 ───────────────

  let autoExtract = true;        // 是否自动提取
  let extractTimer = null;       // 防抖 timer
  let lastUrl = location.href;   // 上一次 URL（检测 SPA 路由切换）
  const extractedKeys = new Set(); // 本次会话已提取的岗位，避免重复
  let greetingJobId = null;      // 当前已加载卡片的岗位 ID
  let greetingJob = null;        // 当前岗位数据（重新生成时用）
  let greetingHost = null;       // 浮动卡片 host 节点

  // ─────────────── 初始化 ───────────────

  async function init() {
    try {
      const { autoExtract: saved } = await chrome.storage.local.get('autoExtract');
      if (saved !== undefined) autoExtract = saved;
    } catch (e) { /* ignore */ }

    if (Extractor.detectPageType() === 'other') return;

    chrome.runtime.onMessage.addListener(handleMessage);

    const observer = new MutationObserver(() => scheduleExtract());
    observer.observe(document.body, { childList: true, subtree: true });

    scheduleExtract(500);

    // 监听 SPA 路由切换
    setInterval(() => {
      if (location.href !== lastUrl) {
        lastUrl = location.href;
        extractedKeys.clear();
        removeGreetingCard();
        greetingJobId = null;
        greetingJob = null;
        scheduleExtract(1000);
      }
    }, 1000);
  }

  // ─────────────── 提取调度（防抖） ───────────────

  function scheduleExtract(delay = 1500) {
    if (!autoExtract) return;
    clearTimeout(extractTimer);
    extractTimer = setTimeout(() => doExtract(), delay);
  }

  async function doExtract() {
    if (!autoExtract) return;

    // 只在详情页提取
    if (Extractor.detectPageType() !== 'detail') return;

    const job = Extractor.extractFromDetail();
    if (!job) return;

    const key = Utils.dedupKey(job);
    if (!extractedKeys.has(key)) {
      extractedKeys.add(key);
      try {
        await chrome.runtime.sendMessage({ action: 'STORE_JOBS', jobs: [job] });
        console.log('[BOSS助手] 已记录岗位:', job.title, '@', job.company);
      } catch (e) {
        console.warn('[BOSS助手] 存储失败:', e);
      }
    }

    // 触发打招呼语卡片（每个岗位只初始化一次）
    const jobId = getJobIdFromUrl() || getJobIdFromPanel(job);
    if (jobId && jobId !== greetingJobId) {
      greetingJobId = jobId;
      greetingJob = job;
      initGreeting();
    }
  }

  function getJobIdFromUrl() {
    const m = location.pathname.match(/job_detail\/([a-zA-Z0-9]+)/);
    return m ? m[1] : null;
  }

  /** 搜索页右侧面板模式：从岗位标题+公司生成稳定哈希 ID */
  function getJobIdFromPanel(job) {
    if (!job || !job.title) return null;
    const key = (job.title + '|' + (job.company || '')).trim();
    if (key.length < 3) return null;
    // 简单 DJB2 哈希，同一岗位始终产生相同 ID
    let h = 5381;
    for (let i = 0; i < key.length; i++) {
      h = ((h << 5) + h + key.charCodeAt(i)) | 0;
    }
    return 'panel_' + Math.abs(h).toString(36);
  }

  // ─────────────── 消息处理 ───────────────

  function handleMessage(msg, sender, sendResponse) {
    switch (msg.action) {
      case 'TOGGLE_AUTO':
        autoExtract = msg.enabled;
        chrome.storage.local.set({ autoExtract });
        if (autoExtract) scheduleExtract(300);
        sendResponse({ autoExtract });
        break;

      case 'EXTRACT_NOW':
        extractedKeys.clear();
        scheduleExtract(100);
        sendResponse({ ok: true });
        break;

      default:
        break;
    }
  }

  // ─────────────── 打招呼语：流程 ───────────────

  async function initGreeting() {
    let init;
    try {
      init = await chrome.runtime.sendMessage({ action: 'GREETING_INIT', jobId: greetingJobId });
    } catch (e) { return; }
    if (!init) return;

    if (init.greeting) {
      // 命中缓存，直接展示
      renderCard({ state: 'done', text: init.greeting });
    } else if (!init.hasKey) {
      // 无 key：取回提示词供降级复制（background 直接返回，不发起 API 调用）
      try {
        const resp = await chrome.runtime.sendMessage({ action: 'GENERATE_GREETING', job: greetingJob, jobId: greetingJobId, force: false });
        renderCard({ state: 'nokey', prompt: resp && resp.prompt });
      } catch (e) {
        renderCard({ state: 'nokey' });
      }
    } else if (init.auto) {
      requestGreeting(false);
    } else {
      renderCard({ state: 'manual' });
    }
  }

  async function requestGreeting(force) {
    renderCard({ state: 'loading' });
    try {
      const resp = await chrome.runtime.sendMessage({
        action: 'GENERATE_GREETING',
        job: greetingJob,
        jobId: greetingJobId,
        force
      });
      if (resp && resp.greeting) {
        renderCard({ state: 'done', text: resp.greeting });
      } else if (resp && resp.error === 'NO_KEY') {
        renderCard({ state: 'nokey', prompt: resp.prompt });
      } else {
        renderCard({ state: 'error', text: (resp && resp.error) || '未知错误', prompt: resp && resp.prompt });
      }
    } catch (e) {
      renderCard({ state: 'error', text: e.message });
    }
  }

  // ─────────────── 打招呼语：浮动卡片（Shadow DOM 隔离样式）───

  const CARD_CSS = `
    .card { position: fixed; right: 16px; bottom: 90px; width: 300px; background: #fff;
      border-radius: 12px; box-shadow: 0 4px 24px rgba(0,0,0,.18); border: 1px solid #e5e7eb;
      font: 13px/1.6 -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif;
      z-index: 2147483647; overflow: hidden; }
    .hd { display: flex; justify-content: space-between; align-items: center;
      padding: 8px 12px; background: #4f46e5; color: #fff; font-weight: 600; font-size: 13px; }
    .close { background: none; border: none; color: #fff; font-size: 16px; cursor: pointer; padding: 0 2px; line-height: 1; }
    .body { padding: 12px; color: #374151; white-space: pre-wrap; max-height: 220px; overflow-y: auto; }
    .muted { color: #9ca3af; }
    .acts { display: flex; gap: 8px; padding: 0 12px 12px; }
    .act { flex: 1; padding: 6px 0; border-radius: 6px; border: 1px solid #d1d5db;
      background: #fff; cursor: pointer; font-size: 12px; color: #374151; }
    .act.primary { background: #4f46e5; color: #fff; border-color: #4f46e5; }
    .act:hover { opacity: .85; }
  `;

  /**
   * @param {{state: string, text?: string, prompt?: string}} opt
   * state: loading / done / manual / nokey / error
   */
  function renderCard(opt) {
    removeGreetingCard();

    const host = document.createElement('div');
    host.id = 'boss-greeting-host';
    const shadow = host.attachShadow({ mode: 'open' });

    const wrap = document.createElement('div');
    wrap.innerHTML =
      '<style>' + CARD_CSS + '</style>' +
      '<div class="card">' +
      '  <div class="hd"><span>✨ AI 打招呼语</span><button class="close" title="关闭">×</button></div>' +
      '  <div class="body"></div>' +
      '  <div class="acts"></div>' +
      '</div>';

    const body = wrap.querySelector('.body');
    const acts = wrap.querySelector('.acts');

    const addBtn = (label, primary, onClick) => {
      const b = document.createElement('button');
      b.className = 'act' + (primary ? ' primary' : '');
      b.textContent = label;
      b.addEventListener('click', onClick);
      acts.appendChild(b);
      return b;
    };

    const copyText = (text, btn) => {
      navigator.clipboard.writeText(text).then(() => {
        const old = btn.textContent;
        btn.textContent = '已复制 ✓';
        setTimeout(() => { btn.textContent = old; }, 1500);
      }).catch(() => { btn.textContent = '复制失败'; });
    };

    switch (opt.state) {
      case 'loading':
        body.innerHTML = '<span class="muted">⏳ 生成中…</span>';
        break;

      case 'done':
        body.textContent = opt.text;
        addBtn('📋 复制', true, (e) => copyText(opt.text, e.target));
        addBtn('↻ 重新生成', false, () => requestGreeting(true));
        break;

      case 'manual':
        body.innerHTML = '<span class="muted">为此岗位生成个性化打招呼语？</span>';
        addBtn('✨ 生成', true, () => requestGreeting(false));
        break;

      case 'nokey':
        body.innerHTML = '<span class="muted">未配置 API Key。可点扩展图标进入设置页配置 DeepSeek；或复制提示词到免费 AI（豆包/Kimi）生成。</span>';
        if (opt.prompt) addBtn('📋 复制提示词', false, (e) => copyText(opt.prompt, e.target));
        break;

      case 'error': {
        const span = document.createElement('span');
        span.className = 'muted';
        span.textContent = '生成失败：' + (opt.text || '');
        body.appendChild(span);
        addBtn('重试', true, () => requestGreeting(false));
        if (opt.prompt) addBtn('📋 复制提示词', false, (e) => copyText(opt.prompt, e.target));
        break;
      }
    }

    wrap.querySelector('.close').addEventListener('click', removeGreetingCard);

    shadow.appendChild(wrap);
    document.body.appendChild(host);
    greetingHost = host;
  }

  function removeGreetingCard() {
    if (greetingHost && greetingHost.parentNode) {
      greetingHost.parentNode.removeChild(greetingHost);
    }
    greetingHost = null;
  }

  // ─────────────── 启动 ───────────────

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
