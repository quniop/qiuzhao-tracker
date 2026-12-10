/**
 * 共享工具函数
 */

const Utils = {
  /**
   * 生成唯一 ID
   */
  uid() {
    return Date.now().toString(36) + Math.random().toString(36).slice(2, 9);
  },

  /**
   * 从文本中提取薪资范围（返回 { min, max, text }）
   * 支持格式：15K-25K、15-25K、15K-25K·16薪、面议 等
   */
  parseSalary(text) {
    if (!text || text.includes('面议')) {
      return { min: 0, max: 0, text: text || '面议' };
    }

    // 去掉 16薪 之类的后缀
    const clean = text.replace(/·\d+薪|·.*$/, '').trim();
    // 提取数字 + K/千/万
    const match = clean.match(/(\d+\.?\d*)\s*[Kk千]?\s*[-~至到]\s*(\d+\.?\d*)\s*[Kk千]?/);
    if (match) {
      let min = parseFloat(match[1]);
      let max = parseFloat(match[2]);
      if (clean.includes('万')) {
        min *= 10;
        max *= 10;
      }
      return { min: Math.round(min), max: Math.round(max), text };
    }

    // 单一数字
    const single = clean.match(/(\d+\.?\d*)\s*[Kk千]?/);
    if (single) {
      const v = parseFloat(single[1]);
      return { min: v, max: v, text };
    }

    return { min: 0, max: 0, text };
  },

  /**
   * 安全获取 DOM 文本，trim 并返回空字符串 fallback
   */
  text(el, selector) {
    const target = selector ? el.querySelector(selector) : el;
    return target ? target.textContent.trim() : '';
  },

  /**
   * 安全获取属性
   */
  attr(el, selector, name) {
    const target = selector ? el.querySelector(selector) : el;
    return target ? target.getAttribute(name) || '' : '';
  },

  /**
   * 去重：按 url 或 title+company 组合键
   */
  dedupKey(job) {
    return job.url || `${job.title}__${job.company}`;
  },

  /**
   * 延迟函数
   */
  sleep(ms) {
    return new Promise(r => setTimeout(r, ms));
  },

  /**
   * 存储操作封装（chrome.storage.local）
   */
  storage: {
    async get(keys) {
      return chrome.storage.local.get(keys);
    },
    async set(obj) {
      return chrome.storage.local.set(obj);
    }
  }
};

// 如果作为 content script 注入，暴露到 window
if (typeof window !== 'undefined') {
  window.__BOSS_UTILS__ = Utils;
}
