/**
 * LLM 客户端（OpenAI 兼容格式）+ 打招呼语提示词
 *
 * 默认 DeepSeek（https://api.deepseek.com / deepseek-chat），
 * 可通过配置切换到任何 OpenAI 兼容接口（Kimi / 智谱 / 通义 / OpenAI 等）。
 * 仅供 background service worker 调用（扩展源 + host_permissions，无 CORS 限制）。
 */

const LLM = {

  DEFAULTS: {
    baseUrl: 'https://api.deepseek.com',
    model: 'deepseek-chat',
    proxyUrl: 'https://broad-pine-6b23.yongjianjiang80.workers.dev'  // Cloudflare Workers 代理，国内稳定
  },

  /**
   * 统一 LLM 调用（代理优先，直连兜底）
   * @param {object} opts
   *   - useProxy:   是否走代理（默认 true 若配置了 proxyUrl）
   *   - proxyUrl:   代理地址
   *   - proxyToken: 代理鉴权 token（可选）
   *   - baseUrl:    直连时 LLM API 地址
   *   - apiKey:     直连时 LLM Key
   *   - model:      模型名
   *   - messages:   消息数组
   */
  async chat({ useProxy, proxyUrl, proxyToken, baseUrl, apiKey, model, messages, temperature = 0.7, maxTokens = 500 }) {
    const proxy = useProxy !== false && (proxyUrl || this.DEFAULTS.proxyUrl);

    if (proxy) {
      // ── 代理模式：走 Vercel，不需要用户 key ──
      const url = proxy.replace(/\/+$/, '') + '/api/greet';
      const headers = { 'Content-Type': 'application/json' };
      if (proxyToken) headers['Authorization'] = 'Bearer ' + proxyToken;

      const resp = await fetch(url, {
        method: 'POST',
        headers,
        body: JSON.stringify({ messages, temperature, maxTokens })
      });

      if (!resp.ok) {
        const text = await resp.text().catch(() => '');
        throw new Error(`Proxy ${resp.status}: ${text.slice(0, 200)}`);
      }

      const data = await resp.json();
      const content = data.choices?.[0]?.message?.content;
      if (!content) throw new Error('代理返回内容为空');
      return content.trim();
    }

    // ── 直连模式：用户自己的 key ──
    if (!apiKey) throw new Error('NO_KEY');
    const url = (baseUrl || this.DEFAULTS.baseUrl).replace(/\/+$/, '') + '/chat/completions';

    const resp = await fetch(url, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'Authorization': 'Bearer ' + apiKey
      },
      body: JSON.stringify({
        model: model || this.DEFAULTS.model,
        messages,
        temperature,
        max_tokens: maxTokens
      })
    });

    if (!resp.ok) {
      const text = await resp.text().catch(() => '');
      throw new Error(`API ${resp.status}: ${text.slice(0, 200)}`);
    }

    const data = await resp.json();
    const content = data.choices?.[0]?.message?.content;
    if (!content) throw new Error('LLM 返回内容为空');
    return content.trim();
  },

  /** 打招呼语 system prompt */
  GREETING_SYSTEM: [
    '你是求职沟通专家，帮求职者写 BOSS直聘 上发给招聘方的第一句话（打招呼语）。',
    '',
    '核心思路：先分析JD中列出的核心要求（技术栈/业务方向/项目经验/软技能），再从求职者简历中精准匹配与这些要求对应的能力，在打招呼语中逐一体现。',
    '',
    '要求：',
    '1. 开头必须称呼对方姓氏（如"王女士好"/"李先生您好"），显得尊重、非群发；如果未提供Boss姓名则用"您好"',
    '2. 精读JD，提炼出3个该岗位最看重的核心要求（如"熟练React"、"电商经验"、"数据分析"），然后从简历中找到与这3个要求一一对应的能力点，用"关键词+具体数据/项目案例"的格式呈现。每点要能看出是针对JD某项要求的回应',
    '3. 语气专业自信但不傲慢，真诚不浮夸，控制在80-120字',
    '4. 结尾引导进一步沟通（如"期待有机会详聊"或"方便进一步沟通吗"）',
    '5. JD有要求但简历不具备的能力绝不提及，不编造不夸大',
    '6. 只输出打招呼语正文，不要任何解释、前缀、后缀或引号'
  ].join('\n'),

  /**
   * 构造打招呼语 user prompt
   * @param {object} job 岗位对象（title/company/salary/location/experience/education/tags/description）
   * @param {string} resumeText 用户简历纯文本（可为空）
   */
  buildGreetingPrompt(job, resumeText) {
    const parts = [];
    parts.push(`【岗位】${job.title || '未知岗位'} @ ${job.company || '未知公司'}`);

    // Boss 信息（用于称呼）
    if (job.bossName || job.bossTitle) {
      const bossParts = [];
      if (job.bossName) bossParts.push('招聘方：' + job.bossName);
      if (job.bossTitle) bossParts.push('职位：' + job.bossTitle);
      parts.push(bossParts.join('，'));
    }

    const meta = [];
    if (job.salary && job.salary.text) meta.push('薪资：' + job.salary.text);
    if (job.location) meta.push('地点：' + job.location);
    if (job.experience) meta.push(job.experience);
    if (job.education) meta.push(job.education);
    if (meta.length > 0) parts.push(meta.join('，'));

    if (job.tags && job.tags.length > 0) parts.push('标签：' + job.tags.join('、'));
    if (job.description) parts.push('JD：\n' + job.description.slice(0, 1500));

    parts.push('\n【我的简历】\n' + (resumeText ? resumeText.slice(0, 2000) : '（未提供简历，请基于JD要求写通用版）'));
    return parts.join('\n');
  }
};
