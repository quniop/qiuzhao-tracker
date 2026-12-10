/**
 * Background Service Worker（精简版）
 *
 * 职责：
 * 1. 接收详情页提取的岗位 → 存 IndexedDB
 * 2. LLM 打招呼语：GREETING_INIT（读配置/缓存）→ GENERATE_GREETING（调 DeepSeek + 缓存）
 * 3. 设置存取（API 配置 / 简历文本 / 开关）
 */

// 加载依赖
importScripts('lib/utils.js', 'lib/db.js', 'lib/llm.js');

// ─────────────── 初始化 ───────────────

DB.open().then(() => {
  console.log('[BOSS助手] IndexedDB 已就绪');
}).catch(err => {
  console.error('[BOSS助手] IndexedDB 初始化失败:', err);
});

// ─────────────── 消息路由 ───────────────

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  handleMessage(msg, sender).then(sendResponse);
  return true; // 保持通道开放等待异步响应
});

async function handleMessage(msg, sender) {
  switch (msg.action) {

    // ── 存储岗位（详情页提取）──
    case 'STORE_JOBS': {
      return DB.insertJobs(msg.jobs);
    }

    // ── 查询 / 删除岗位 ──
    case 'GET_JOBS': {
      return DB.getJobs(msg.limit || 100);
    }
    case 'DELETE_JOB': {
      await DB.deleteJob(msg.id);
      return { ok: true };
    }

    case 'TRACK_JOB': {
      const settings = await DB.getAllSettings();
      const baseUrl = String(settings.trackerUrl || '').trim().replace(/\/$/, '');
      const token = String(settings.trackerToken || '').trim();
      if (!baseUrl || !token) {
        return { ok: false, error: '请先在扩展设置中填写助手地址和 Token' };
      }
      const job = msg.job || {};
      try {
        const resp = await fetch(baseUrl + '/api/extension/jobs', {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'Authorization': 'Bearer ' + token
          },
          body: JSON.stringify({
            company: job.company || '',
            position: job.title || '',
            city: job.location || '',
            salary: job.salary?.text || job.salary || '',
            jd_url: job.url || '',
            notes: job.description ? job.description.slice(0, 1500) : '',
            status: '已投递'
          })
        });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) return { ok: false, error: data.error || `同步失败（HTTP ${resp.status}）` };
        return data;
      } catch (e) {
        return { ok: false, error: '无法连接秋招助手：' + e.message };
      }
    }

    // ── 设置管理 ──
    case 'GET_SETTINGS': {
      return DB.getAllSettings();
    }

    case 'SAVE_SETTING': {
      await DB.setSetting(msg.key, msg.value);
      return { ok: true };
    }

    case 'SAVE_SETTINGS': {
      for (const [k, v] of Object.entries(msg.settings)) {
        await DB.setSetting(k, v);
      }
      return { ok: true };
    }

    // ── 清空数据（岗位记录 + 打招呼语缓存）──
    case 'CLEAR_ALL': {
      await DB.clearAll();
      await DB.clearGreetingCache();
      return { ok: true };
    }

    // ── 转发给 Content Script（自动提取开关）──
    case 'FORWARD_TO_CONTENT': {
      const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
      if (tab && tab.url && tab.url.includes('zhipin.com')) {
        return chrome.tabs.sendMessage(tab.id, msg.payload);
      }
      return { error: 'Not on BOSS直聘 page' };
    }

    // ── 打招呼语：初始化（读配置 + 缓存）──
    case 'GREETING_INIT': {
      const settings = await DB.getAllSettings();
      const cacheKey = greetingCacheKey(msg.jobId);
      const cached = cacheKey ? await DB.getSetting(cacheKey) : null;
      const hasConnection = !!(settings.useProxy !== false || settings.llmApiKey);
      return {
        auto: settings.autoGreeting !== false,
        hasKey: hasConnection,
        greeting: cached || null
      };
    }

    // ── 打招呼语：生成（DeepSeek + 缓存 + 降级提示词）──
    case 'GENERATE_GREETING': {
      const settings = await DB.getAllSettings();
      const prompt = LLM.buildGreetingPrompt(msg.job, settings.resumeText || '');

      // 检查是否有可用连接（代理或自建 key）
      const useProxy = settings.useProxy !== false;
      if (!useProxy && !settings.llmApiKey) {
        return { error: 'NO_KEY', prompt };
      }

      const cacheKey = greetingCacheKey(msg.jobId);
      if (!msg.force && cacheKey) {
        const cached = await DB.getSetting(cacheKey);
        if (cached) return { greeting: cached, cached: true };
      }

      try {
        const greeting = await LLM.chat({
          useProxy,
          proxyUrl: settings.llmProxyUrl,
          proxyToken: settings.llmProxyToken,
          baseUrl: settings.llmBaseUrl,
          apiKey: settings.llmApiKey,
          model: settings.llmModel,
          messages: [
            { role: 'system', content: LLM.GREETING_SYSTEM },
            { role: 'user', content: prompt }
          ],
          temperature: 0.7,
          maxTokens: 300
        });
        if (cacheKey) await DB.setSetting(cacheKey, greeting);
        return { greeting };
      } catch (e) {
        return { error: e.message, prompt };
      }
    }

    // ── 测试 LLM 连接（设置页用，可传未保存的表单值）──
    case 'TEST_LLM': {
      const settings = await DB.getAllSettings();
      const useProxy = settings.useProxy !== false;
      if (useProxy) {
        try {
          const reply = await LLM.chat({
            useProxy: true,
            proxyUrl: msg.proxyUrl || settings.llmProxyUrl,
            proxyToken: msg.proxyToken || settings.llmProxyToken,
            messages: [{ role: 'user', content: '回复"ok"即可' }],
            maxTokens: 10
          });
          return { ok: true, reply: reply.slice(0, 50) };
        } catch (e) {
          return { ok: false, error: e.message };
        }
      }

      const apiKey = msg.apiKey || settings.llmApiKey;
      if (!apiKey) return { ok: false, error: '请先填写 API Key 或启用代理' };
      try {
        const reply = await LLM.chat({
          useProxy: false,
          baseUrl: msg.baseUrl || settings.llmBaseUrl,
          apiKey,
          model: msg.model || settings.llmModel,
          messages: [{ role: 'user', content: '回复"ok"即可' }],
          maxTokens: 10
        });
        return { ok: true, reply: reply.slice(0, 50) };
      } catch (e) {
        return { ok: false, error: e.message };
      }
    }

    default:
      return { error: 'Unknown action: ' + msg.action };
  }
}

// ─────────────── 工具 ───────────────

function greetingCacheKey(jobId) {
  return jobId ? 'greet_' + jobId : null;
}
