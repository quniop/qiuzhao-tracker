
"""Per-user resume workflow telemetry, without prompts, resumes or contact data."""
import secrets

ACTIONS = {'apply_all', 'apply_partial', 'restore_original'}


def init_resume_metrics(db):
    db.execute("""CREATE TABLE IF NOT EXISTS ai_eval_logs (
        id TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        workflow_type TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('ok', 'error')),
        role_profile TEXT NOT NULL,
        latency_ms INTEGER NOT NULL,
        prompt_tokens INTEGER,
        completion_tokens INTEGER,
        attempts INTEGER NOT NULL,
        gate_level TEXT CHECK(gate_level IN ('block', 'warn', 'pass')),
        fact_check_passed INTEGER,
        user_action TEXT CHECK(user_action IN ('apply_all', 'apply_partial', 'restore_original')),
        ever_applied INTEGER NOT NULL DEFAULT 0,
        ever_restored INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""")
    db.execute('CREATE INDEX IF NOT EXISTS idx_ai_eval_logs_user_workflow ON ai_eval_logs(user_id, workflow_type)')


def record_generation(db, *, user_id, workflow, role, usage, gate_level=None):
    eval_id = secrets.token_urlsafe(18)
    db.execute("""INSERT INTO ai_eval_logs
        (id, user_id, workflow_type, status, role_profile, latency_ms, prompt_tokens,
         completion_tokens, attempts, gate_level, fact_check_passed)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (eval_id, user_id, workflow, 'ok' if gate_level else 'error', role, usage['latency_ms'],
         usage['prompt_tokens'], usage['completion_tokens'], usage['attempts'], gate_level,
         int(gate_level != 'block') if gate_level else None))
    db.commit()
    return eval_id


def record_action(db, user_id, eval_id, action):
    count = db.execute("""UPDATE ai_eval_logs
        SET user_action = ?,
            ever_applied = CASE WHEN ? IN ('apply_all', 'apply_partial') THEN 1 ELSE ever_applied END,
            ever_restored = CASE WHEN ? = 'restore_original' THEN 1 ELSE ever_restored END
        WHERE id = ? AND user_id = ? AND status = 'ok'
          AND (? <> 'apply_all' OR gate_level <> 'block')
          AND (? <> 'restore_original' OR ever_applied = 1)""",
        (action, action, action, eval_id, user_id, action, action)).rowcount
    db.commit()
    return count == 1


def summarize(db, user_id):
    rows = db.execute("""SELECT workflow_type, COUNT(*) AS requests,
        SUM(status = 'ok') AS drafts, SUM(gate_level = 'block') AS blocked_drafts,
        SUM(ever_applied) AS adopted_drafts, SUM(ever_restored) AS restored_drafts,
        AVG(CASE WHEN status = 'ok' THEN latency_ms END) AS avg_latency_ms,
        AVG(CASE WHEN status = 'ok' THEN prompt_tokens END) AS avg_prompt_tokens,
        AVG(CASE WHEN status = 'ok' THEN completion_tokens END) AS avg_completion_tokens,
        COUNT(CASE WHEN status = 'ok' THEN prompt_tokens END) AS drafts_with_prompt_tokens,
        COUNT(CASE WHEN status = 'ok' THEN completion_tokens END) AS drafts_with_completion_tokens
        FROM ai_eval_logs WHERE user_id = ? GROUP BY workflow_type ORDER BY workflow_type""",
        (user_id,))
    result = []
    for row in rows:
        item = dict(row)
        item['blocked_drafts'] = item['blocked_drafts'] or 0
        n, a, r = item['drafts'], item['adopted_drafts'], item['restored_drafts']
        item['adoption_rate'] = a / n if n else None
        item['restore_rate'] = r / a if a else None
        result.append(item)
    return result

