/**
 * IndexedDB 封装 —— 岗位数据本地存储
 *
 * 数据库：BossJobDB
 * 表：jobs（主键 id，索引：url, status, extractedAt）
 * 表：settings（主键 key）
 */

const DB_NAME = 'BossJobDB';
const DB_VERSION = 1;

class JobDB {
  constructor() {
    this._db = null;
  }

  /** 打开/初始化数据库 */
  open() {
    return new Promise((resolve, reject) => {
      const req = indexedDB.open(DB_NAME, DB_VERSION);

      req.onupgradeneeded = (e) => {
        const db = e.target.result;

        // jobs 表
        if (!db.objectStoreNames.contains('jobs')) {
          const store = db.createObjectStore('jobs', { keyPath: 'id' });
          store.createIndex('url', 'url', { unique: true });
          store.createIndex('status', 'status', { unique: false });
          store.createIndex('extractedAt', 'extractedAt', { unique: false });
          store.createIndex('company', 'company', { unique: false });
        }

        // settings 表
        if (!db.objectStoreNames.contains('settings')) {
          db.createObjectStore('settings', { keyPath: 'key' });
        }
      };

      req.onsuccess = (e) => {
        this._db = e.target.result;
        resolve(this._db);
      };

      req.onerror = () => reject(req.error);
    });
  }

  /** 确保数据库已打开 */
  async _ensure() {
    if (this._db) return this._db;
    return this.open();
  }

  /** 通用事务 */
  _tx(storeName, mode = 'readonly') {
    const tx = this._db.transaction(storeName, mode);
    return tx.objectStore(storeName);
  }

  // ──────────────── jobs CRUD ────────────────

  /** 批量插入岗位（跳过已存在的 url） */
  async insertJobs(jobs) {
    await this._ensure();
    const store = this._tx('jobs', 'readwrite');
    const index = store.index('url');

    let added = 0;
    let skipped = 0;

    for (const job of jobs) {
      try {
        // 检查是否已存在
        const existing = await new Promise((resolve) => {
          const r = index.getKey(job.url);
          r.onsuccess = () => resolve(r.result);
          r.onerror = () => resolve(null);
        });

        if (existing) {
          skipped++;
          continue;
        }

        await new Promise((resolve, reject) => {
          const r = store.add({
            ...job,
            id: job.id || Utils.uid(),
            extractedAt: job.extractedAt || Date.now(),
            status: job.status || 'new',
            matchScore: job.matchScore || 0
          });
          r.onsuccess = () => resolve();
          r.onerror = () => reject(r.error);
        });
        added++;
      } catch (e) {
        // 唯一键冲突也跳过
        skipped++;
      }
    }

    return { added, skipped };
  }

  /** 查询岗位列表 */
  async getJobs(limit = 500) {
    const result = await this.queryJobs({ limit, sortBy: 'extractedAt', sortDir: 'desc' });
    return (result.items || []).map(j => ({ ...j, _id: j.id }));
  }

  /** 查询岗位列表（完整参数） */
  async queryJobs({ status, search, sortBy = 'extractedAt', sortDir = 'desc', limit = 500, offset = 0 } = {}) {
    await this._ensure();
    const results = [];

    const store = this._tx('jobs', 'readonly');
    const index = status ? store.index('status') : store.index('extractedAt');

    return new Promise((resolve) => {
      const r = status ? index.openCursor(IDBKeyRange.only(status), sortDir === 'desc' ? 'prev' : 'next')
                        : index.openCursor(null, sortDir === 'desc' ? 'prev' : 'next');

      r.onsuccess = (e) => {
        const cursor = e.target.result;
        if (!cursor) {
          // 排序 + 搜索过滤 + 分页
          let list = results;

          if (search) {
            const kw = search.toLowerCase();
            list = list.filter(j =>
              j.title.toLowerCase().includes(kw) ||
              j.company.toLowerCase().includes(kw) ||
              (j.tags || []).some(t => t.toLowerCase().includes(kw))
            );
          }

          // 按 matchScore 降序
          if (sortBy === 'matchScore') {
            list.sort((a, b) => (b.matchScore || 0) - (a.matchScore || 0));
          }

          resolve({
            total: list.length,
            items: list.slice(offset, offset + limit)
          });
          return;
        }

        results.push(cursor.value);
        cursor.continue();
      };
    });
  }

  /** 按 ID 获取单个岗位 */
  async getJob(id) {
    await this._ensure();
    const store = this._tx('jobs', 'readonly');
    return new Promise((resolve, reject) => {
      const r = store.get(id);
      r.onsuccess = () => resolve(r.result);
      r.onerror = () => reject(r.error);
    });
  }

  /** 更新岗位状态 */
  async updateStatus(id, status) {
    await this._ensure();
    const store = this._tx('jobs', 'readwrite');
    return new Promise((resolve, reject) => {
      const r = store.get(id);
      r.onsuccess = () => {
        const job = r.result;
        if (!job) return reject(new Error('Job not found'));
        job.status = status;
        job.updatedAt = Date.now();
        store.put(job).onsuccess = () => resolve(job);
      };
      r.onerror = () => reject(r.error);
    });
  }

  /** 更新岗位匹配分数 */
  async updateMatchScores(scores) {
    await this._ensure();
    const store = this._tx('jobs', 'readwrite');

    for (const { id, score } of scores) {
      try {
        await new Promise((resolve) => {
          const r = store.get(id);
          r.onsuccess = () => {
            const job = r.result;
            if (job) {
              job.matchScore = score;
              store.put(job);
            }
            resolve();
          };
          r.onerror = () => resolve();
        });
      } catch (e) { /* skip */ }
    }
  }

  /** 删除岗位 */
  async deleteJob(id) {
    await this._ensure();
    const store = this._tx('jobs', 'readwrite');
    return new Promise((resolve, reject) => {
      const r = store.delete(id);
      r.onsuccess = () => resolve();
      r.onerror = () => reject(r.error);
    });
  }

  /** 获取统计信息 */
  async getStats() {
    await this._ensure();
    const allJobs = await this.queryJobs({ limit: 99999 });

    const stats = {
      total: allJobs.total,
      byStatus: {},
      todayNew: 0,
      avgScore: 0
    };

    const todayStart = new Date();
    todayStart.setHours(0, 0, 0, 0);
    const todayTs = todayStart.getTime();

    let scoreSum = 0;
    let scoreCount = 0;

    for (const job of allJobs.items) {
      stats.byStatus[job.status] = (stats.byStatus[job.status] || 0) + 1;
      if (job.extractedAt >= todayTs) stats.todayNew++;
      if (job.matchScore != null) {
        scoreSum += job.matchScore;
        scoreCount++;
      }
    }

    stats.avgScore = scoreCount > 0 ? Math.round(scoreSum / scoreCount) : 0;
    return stats;
  }

  /** 导出全部数据 */
  async exportAll() {
    const result = await this.queryJobs({ limit: 99999 });
    return result.items;
  }

  /** 清空所有数据 */
  async clearAll() {
    await this._ensure();
    const store = this._tx('jobs', 'readwrite');
    return new Promise((resolve, reject) => {
      const r = store.clear();
      r.onsuccess = () => resolve();
      r.onerror = () => reject(r.error);
    });
  }

  /** 清空打招呼语缓存（settings 表中 greet_* 键） */
  async clearGreetingCache() {
    await this._ensure();
    const store = this._tx('settings', 'readwrite');
    return new Promise((resolve) => {
      const r = store.openCursor();
      r.onsuccess = (e) => {
        const cursor = e.target.result;
        if (!cursor) return resolve();
        if (typeof cursor.key === 'string' && cursor.key.startsWith('greet_')) {
          cursor.delete();
        }
        cursor.continue();
      };
      r.onerror = () => resolve();
    });
  }

  // ──────────────── settings ────────────────

  async getSetting(key) {
    await this._ensure();
    const store = this._tx('settings', 'readonly');
    return new Promise((resolve) => {
      const r = store.get(key);
      r.onsuccess = () => resolve(r.result ? r.result.value : null);
      r.onerror = () => resolve(null);
    });
  }

  async setSetting(key, value) {
    await this._ensure();
    const store = this._tx('settings', 'readwrite');
    return new Promise((resolve, reject) => {
      const r = store.put({ key, value });
      r.onsuccess = () => resolve();
      r.onerror = () => reject(r.error);
    });
  }

  async getAllSettings() {
    await this._ensure();
    const store = this._tx('settings', 'readonly');
    return new Promise((resolve) => {
      const settings = {};
      const r = store.openCursor();
      r.onsuccess = (e) => {
        const cursor = e.target.result;
        if (!cursor) return resolve(settings);
        settings[cursor.value.key] = cursor.value.value;
        cursor.continue();
      };
    });
  }
}

// 单例
const DB = new JobDB();
