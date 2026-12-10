/**
 * BOSS直聘 DOM 提取器
 *
 * 从搜索结果页和详情页提取结构化岗位数据。
 * 使用多套 fallback 选择器应对 BOSS直聘页面结构变化。
 */

const Extractor = {

  /** 当前页面类型 */
  detectPageType() {
    const url = location.href;
    const path = location.pathname;

    if (path.includes('/job_detail/')) {
      return 'detail';
    }
    // 搜索页 + 右侧JD面板 也算 detail（BOSS直聘新版布局）
    if (path.includes('/web/geek/job') || path.includes('/web/geek/job-search')) {
      return this._hasJDPanel() ? 'detail' : 'search';
    }
    if (path.includes('/web/geek/chat')) {
      return 'chat';
    }
    return 'other';
  },

  /** 检测搜索页是否已展开右侧 JD 面板 */
  _hasJDPanel() {
    // 通过"职位描述"文字检测
    const allText = document.body.innerText;
    if (!allText.includes('职位描述')) return false;
    // 检测是否有 JD 内容容器（右侧展开区域）
    const candidates = [
      '.job-detail-section', '.detail-section', '.job-detail-content',
      '[class*="job-detail"]', '[class*="jobDetail"]',
      '.job-sec-text', '.detail-content',
      '.job-description', '.job-content'
    ];
    for (const sel of candidates) {
      if (document.querySelector(sel)) return true;
    }
    // 文本检测兜底：职位描述 + 足够长的文字
    return allText.length > 200;
  },

  /**
   * 从搜索结果页提取岗位列表
   * @returns {Array} 岗位对象数组
   */
  extractFromSearch() {
    const jobs = [];

    // ─── 策略1：通过 li 元素（BOSS直聘常见结构）───
    const jobLists = document.querySelectorAll('.job-list-box');
    if (jobLists.length > 0) {
      for (const list of jobLists) {
        const cards = list.querySelectorAll('li');
        for (const card of cards) {
          const job = this._extractJobCard(card);
          if (job && job.title && job.company) {
            job.url = this._getCardUrl(card) || location.href;
            jobs.push(job);
          }
        }
      }
      if (jobs.length > 0) return jobs;
    }

    // ─── 策略2：通过 class 含 job-card 的元素 ───
    const jobCards = document.querySelectorAll('[class*="job-card"], [class*="jobCard"], [class*="job_item"]');
    for (const card of jobCards) {
      // 排除太小的元素
      if (card.offsetHeight < 40) continue;
      const job = this._extractJobCard(card);
      if (job && job.title && job.company) {
        job.url = this._getCardUrl(card) || location.href;
        jobs.push(job);
      }
    }
    if (jobs.length > 0) return jobs;

    // ─── 策略3：通过语义结构推断 ───
    // 寻找包含职位名称链接、薪资、公司的重复结构
    const salaryEls = document.querySelectorAll('.salary, .red, [class*="salary"]');
    for (const sal of salaryEls) {
      // 向上找卡片容器
      let card = sal.closest('li, [class*="card"], [class*="item"], article');
      if (!card) card = sal.parentElement?.parentElement;
      if (!card) continue;

      const job = this._extractJobCard(card);
      if (job && job.title && job.company) {
        job.url = this._getCardUrl(card) || location.href;
        // 去重
        if (!jobs.some(j => j.url === job.url || (j.title === job.title && j.company === job.company))) {
          jobs.push(job);
        }
      }
    }

    return jobs;
  },

  /**
   * 从详情页提取完整岗位信息
   */
  extractFromDetail() {
    const job = {
      id: Utils.uid(),
      source: 'zhipin',
      url: location.href,
      title: '',
      company: '',
      salary: { min: 0, max: 0, text: '' },
      location: '',
      experience: '',
      education: '',
      tags: [],
      description: '',
      bossName: '',
      bossTitle: '',
      companyInfo: '',
      extractedAt: Date.now(),
      status: 'new'
    };

    // ─── 职位名称 ───
    const titleEl = document.querySelector('.name h1, .job-name h1, h1, [class*="job-title"], [class*="jobName"], .position-title, .job-detail-title h1');
    if (titleEl) job.title = titleEl.textContent.trim();

    // ─── 薪资 ───
    const salaryEl = document.querySelector('.name .salary, .job-name .salary, .salary, [class*="job_salary"], .job-detail-salary, [class*="salary"]');
    if (salaryEl) {
      const salaryText = salaryEl.textContent.trim();
      job.salary = Utils.parseSalary(salaryText);
    }

    // ─── 公司 ───
    const companyEl = document.querySelector('.company-info .name, .job-sec .name, [class*="company"] a, .company-name, [class*="companyName"], .job-detail-company');
    if (companyEl) job.company = companyEl.textContent.trim();

    // ─── 地点 ───
    const locEl = document.querySelector('.job-location, [class*="location"], .condition-address, .job-detail-address, [class*="jobArea"]');
    if (locEl) job.location = locEl.textContent.trim();

    // ─── 经验/学历 ───
    const infoEls = document.querySelectorAll('.job-info .item, .condition-list span, .job-require-item, .job-detail-tags span, .info-primary .tag-list span, .job-detail-info span');
    for (const el of infoEls) {
      const t = el.textContent.trim();
      if (t.includes('经验') || t.includes('年') || t.includes('应届')) job.experience = t;
      if (t.includes('学历') || t.includes('本科') || t.includes('大专') || t.includes('硕士')) job.education = t;
    }

    // ─── 标签 ───
    const tagEls = document.querySelectorAll('.tag-list li, .job-tags .tag, [class*="skill"], .job-card-footer .tag-item, .job-detail-tags .tag');
    job.tags = [...tagEls].map(t => t.textContent.trim()).filter(Boolean);

    // ─── 职位描述（核心：搜索页右侧面板 + 详情页）───
    // 策略1: 通过常见容器类名
    let descEl = document.querySelector('.job-detail-section .detail-content, .job-detail-content, .detail-content, .job-sec-text, [class*="job-desc"], [class*="jobDesc"], .job-description, .job-detail-text');

    // 策略2: 通过"职位描述"标题定位相邻内容
    if (!descEl) {
      const headings = document.querySelectorAll('h2, h3, h4, .section-title, [class*="title"]');
      for (const h of headings) {
        if (h.textContent.trim() === '职位描述') {
          // 找下一个兄弟元素或父级的下一个内容区
          let next = h.nextElementSibling;
          while (next && !next.textContent.trim()) next = next.nextElementSibling;
          if (next && next.textContent.trim().length > 20) {
            descEl = next;
            break;
          }
          // 找父容器的内容
          const parent = h.parentElement;
          if (parent) {
            const sibling = parent.querySelector('.content, .text, .detail, [class*="content"]');
            if (sibling && sibling.textContent.trim().length > 20) {
              descEl = sibling;
              break;
            }
          }
        }
      }
    }

    // 策略3: 通过文本特征匹配 JD 区域
    if (!descEl) {
      const allDivs = document.querySelectorAll('div[class*="content"], div[class*="detail"], div[class*="desc"], section');
      for (const div of allDivs) {
        const text = div.textContent.trim();
        // JD 通常较长且包含"岗位职责"或"职位描述"
        if (text.length > 50 && (text.includes('岗位职责') || text.includes('职位描述') || text.includes('工作内容'))) {
          descEl = div;
          break;
        }
      }
    }

    if (descEl) job.description = descEl.textContent.trim().slice(0, 3000);

    // ─── Boss 信息 ───
    const bossNameEl = document.querySelector('.boss-info .name, [class*="boss-name"], .job-boss-info .name, .boss-info-attr .name');
    if (bossNameEl) job.bossName = bossNameEl.textContent.trim();

    const bossTitleEl = document.querySelector('.boss-info .title, [class*="boss-title"], .job-boss-info .title, .boss-info-attr .title');
    if (bossTitleEl) job.bossTitle = bossTitleEl.textContent.trim();

    // ─── 公司信息 ───
    const companyInfoEl = document.querySelector('.company-info, [class*="company-desc"], .sider-company, .job-detail-company-info');
    if (companyInfoEl) job.companyInfo = companyInfoEl.textContent.trim().slice(0, 1000);

    return job.title ? job : null;
  },

  /**
   * 提取单个岗位卡片
   */
  _extractJobCard(card) {
    const job = {
      id: Utils.uid(),
      source: 'zhipin',
      salary: { min: 0, max: 0, text: '' },
      tags: [],
      extractedAt: Date.now(),
      status: 'new'
    };

    // ─── 职位名称（多策略）───
    const titleSelectors = [
      '.job-name', '.job-title', 'h3', '.name a',
      '[class*="job-name"]', '[class*="jobName"]', '[class*="job_title"]',
      'a[ka*="job"]', 'a[href*="job_detail"]'
    ];
    for (const sel of titleSelectors) {
      const el = card.querySelector(sel);
      if (el && el.textContent.trim().length > 2) {
        job.title = el.textContent.trim();
        break;
      }
    }

    // ─── 薪资 ───
    const salarySelectors = ['.salary', '.red', '[class*="salary"]', '[class*="pay"]'];
    for (const sel of salarySelectors) {
      const el = card.querySelector(sel);
      if (el) {
        const text = el.textContent.trim();
        if (text.match(/\d/)) {
          job.salary = Utils.parseSalary(text);
          break;
        }
      }
    }

    // ─── 公司 ───
    const companySelectors = [
      '.company-text .name', '.company-name a', '.company-name',
      '[class*="company-name"]', '[class*="companyName"]', '.company-info .name',
      'a[ka*="company"]'
    ];
    for (const sel of companySelectors) {
      const el = card.querySelector(sel);
      if (el && el.textContent.trim()) {
        job.company = el.textContent.trim();
        break;
      }
    }

    // ─── 地点 ───
    const locSelectors = ['.job-area', '.location', '[class*="job-area"]', '[class*="jobArea"]', '[class*="location"]'];
    for (const sel of locSelectors) {
      const el = card.querySelector(sel);
      if (el) {
        job.location = el.textContent.trim();
        break;
      }
    }

    // ─── 标签（技能/福利/经验/学历）───
    const tagLists = card.querySelectorAll('.tag-list li, .tags .tag, [class*="tag"], .condition-list span, .info-detail span');
    for (const tag of tagLists) {
      const t = tag.textContent.trim();
      if (t && t.length > 1 && t.length < 50) {
        if (t.includes('经验') || t.includes('年') || t.includes('应届')) {
          job.experience = t;
        } else if (t.includes('学历') || t.includes('本科') || t.includes('大专') || t.includes('硕士') || t.includes('博士')) {
          job.education = t;
        } else {
          job.tags.push(t);
        }
      }
    }

    return job;
  },

  /**
   * 获取岗位卡片中的跳转链接
   */
  _getCardUrl(card) {
    const linkSelectors = [
      'a[href*="job_detail"]', '.job-name a', '.job-title a', 'h3 a',
      '[class*="job-name"] a', '.name a', '[class*="job-title"] a'
    ];

    for (const sel of linkSelectors) {
      const link = card.querySelector(sel);
      if (link && link.href) {
        // 如果是相对路径，补全
        try {
          return new URL(link.href, location.origin).href;
        } catch (e) {
          return link.href;
        }
      }
    }

    // 从 card 自身寻找
    const selfLink = card.tagName === 'A' ? card : card.querySelector('a');
    if (selfLink && selfLink.href) {
      try {
        return new URL(selfLink.href, location.origin).href;
      } catch (e) {}
    }

    return null;
  }
};
