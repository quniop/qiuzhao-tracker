
import tempfile
from contextlib import closing
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import requests

import app as tracker
from resume_facts import redact_inputs, restore_resume, verify_fact_anchors
from resume_ai import ModelResult, ResumeModelError, call_deepseek, prepare_resume_request


USAGE = {'latency_ms': 27, 'prompt_tokens': 110, 'completion_tokens': 37, 'attempts': 1}


def model_result(text):
    return ModelResult(text, USAGE)


class ResumeFactsTests(unittest.TestCase):
    def test_pass_ignores_markdown_ordered_list_markers(self):
        check = verify_fact_anchors('1. 完成 16 万元', '2. 实现 16 万元')
        self.assertEqual(check['gate_level'], 'pass')

    def test_warn_normalized_and_missing_numbers(self):
        check = verify_fact_anchors('历时三个月，处理7,107单，补充2项', '历时3个月，处理7107单')
        self.assertEqual(check['gate_level'], 'warn')
        self.assertEqual(check['missing_numbers'], ['2项'])
        self.assertEqual(check['added_numbers'], [])
        self.assertEqual(len(check['warnings']), 2)

    def test_date_range_change_and_omission_block(self):
        original = '2026.01–2026.04'
        self.assertEqual(verify_fact_anchors(original, '2026年1月至2026年4月')['gate_level'], 'warn')
        self.assertEqual(verify_fact_anchors(original, '2026.01-2026.05')['altered_dates'],
                         ['新增 2026.01—2026.05', '缺失 2026.01—2026.04'])
        self.assertEqual(verify_fact_anchors(original, '实习经历')['gate_level'], 'block')

    def test_unrestored_placeholder_blocks(self):
        for value in ('X同学', '1XXXXXXXXXX', 'x@x.com', '[RESUME_PII_EMAIL_99]'):
            with self.subTest(value=value):
                self.assertEqual(verify_fact_anchors('简历', value)['gate_level'], 'block')

    def test_duplicate_anchor_blocks(self):
        check = verify_fact_anchors('访问率80%', '访问率80%\n转化率80%')
        self.assertEqual(check['added_numbers'], ['80%'])


    def test_same_year_shorthand_and_day_precision(self):
        same = verify_fact_anchors('2026.01–04', '2026年1月至2026年4月')
        self.assertEqual(same['gate_level'], 'warn')
        changed = verify_fact_anchors('2026-01-15 至 2026-04-15', '2026-01-14 至 2026-04-15')
        self.assertEqual(changed['gate_level'], 'block')

    def test_equivalent_amounts_warn(self):
        self.assertEqual(verify_fact_anchors('预算16万元', '预算160000元')['gate_level'], 'warn')

    def test_redacts_a_name_heading_and_multiple_contact_formats(self):
        source = '# Jane Doe\n电话：１３８００１３８０００\nJane+tag@example.test'
        (clean,), mapping = redact_inputs(source)
        for literal in ('Jane Doe', '１３８００１３８０００', 'Jane+tag@example.test'):
            self.assertNotIn(literal, clean)
        self.assertEqual(restore_resume(clean, mapping), source)


class ResumeHttpTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(patch.stopall)
        patch.multiple(tracker, BASE_DIR=tmp.name, DB_PATH=str(Path(tmp.name) / 'data.db'),
                       RESUME_MD_PATH=str(Path(tmp.name) / 'resume.md'),
                       APP_USER='', APP_PASSWORD='', RESUME={'name': '测试姓名'}).start()
        self.client = tracker.app.test_client()
        auth = {'username': 'test-user', 'password': 'test-only'}
        for action in ('register', 'login'):
            status = self.client.post('/api/auth/' + action, json=auth)
            self.assertEqual(status.status_code, 200, status.get_json())

    def test_all_generation_endpoints_return_review_before_application(self):
        original = '访谈用户\n\n完成10单'
        for endpoint, req in (
            ('optimize', {'text': original}),
            ('optimize-jd', {'text': original, 'jd': '岗位说明'}),
            ('refine', {'original_text': original, 'current_resume': '完成18单', 'feedback': '改写'}),
        ):
            with self.subTest(endpoint=endpoint), patch.object(
                tracker, '_call_deepseek', return_value=model_result('开展访谈\n\n完成18单\n===修改摘要===\n调整表述')
            ):
                response = self.client.post('/api/resume/' + endpoint, json=req)
                self.assertEqual(response.status_code, 200, response.get_json())
                data = response.get_json()
                self.assertEqual(data['summary'], '调整表述')
                self.assertEqual(data['fact_check']['added_numbers'], ['18单'])
                self.assertTrue(data['fact_check']['block_apply_all'])
                self.assertEqual([bool(part['reasons']) for part in data['changes']], [False, True])
                self.assertFalse(Path(tracker.RESUME_MD_PATH).exists())

    def test_refine_masks_three_fields_and_restores_only_original_values(self):
        original = '姓名：测试姓名\n电话 13800138000\na+test@example.test b@example.test\n完成10单'
        current = original + '\n仅当前稿 c@example.test'
        feedback = '测试姓名 13800138000 a+test@example.test 仅反馈 d@example.test'
        def model(messages, **kwargs):
            prompt = messages[-1]['content']
            for value in ('测试姓名', '13800138000', 'a+test@example.test',
                          'b@example.test', 'c@example.test', 'd@example.test'):
                self.assertNotIn(value, prompt)
            return model_result(prompt.split('【当前修改稿】\n', 1)[1].split('\n\n【用户修改意见】', 1)[0] + '\n===修改摘要===\n已修改')
        with patch.object(tracker, '_call_deepseek', side_effect=model):
            response = self.client.post('/api/resume/refine', json={
                'original_text': original, 'current_resume': current, 'feedback': feedback,
            })
        data = response.get_json()
        self.assertEqual(response.status_code, 200, data)
        self.assertTrue(data['resume'].startswith(original))
        self.assertNotIn('c@example.test', data['resume'])
        self.assertEqual(data['fact_check']['gate_level'], 'block')
        self.assertEqual(len(data['fact_check']['unresolved_placeholders']), 1)

    def test_selection_recheck_and_explicitly_confirmed_value(self):
        original = '访问率80%\n结论'
        duplicate = original + '\n转化率80%'
        for candidate, confirmed, expected in (
            (duplicate, original, False),
            (duplicate, duplicate, True),
            (duplicate + '\n准确率90%', duplicate, False),
            ('X同学', 'X同学', False),
            ('访问率80%\n说明', original, True),
        ):
            response = self.client.post('/api/resume/review', json={
                'original': original, 'draft': candidate, 'confirmed': confirmed,
            })
            self.assertIs(response.get_json()['may_apply'], expected)

    def test_reject_oversized_input_instead_of_truncating_or_calling_model(self):
        with patch.object(tracker, '_call_deepseek') as model:
            response = self.client.post('/api/resume/optimize', json={'text': '字' * 12001})
        self.assertEqual(response.status_code, 400)
        model.assert_not_called()



    def test_metrics_count_real_actions_and_are_scoped_to_owner(self):
        with patch.object(tracker, '_call_deepseek', return_value=model_result('参与项目。\n===修改摘要===\n精简')):
            d = self.client.post('/api/resume/optimize', json={'text': '我参与项目。'}).get_json()
        eval_id = d['eval_id']
        url = '/api/resume/action'
        for action in ('apply_all', 'apply_partial', 'restore_original', 'restore_original'):
            self.assertEqual(self.client.post(url, json={'eval_id': eval_id, 'action': action}).status_code, 200)
        metrics = self.client.get('/api/resume/metrics').get_json()['workflows'][0]
        self.assertEqual((metrics['requests'], metrics['drafts'], metrics['adopted_drafts'], metrics['restored_drafts']),
                         (1, 1, 1, 1))
        self.assertEqual((metrics['avg_prompt_tokens'], metrics['avg_latency_ms']), (110, 27))
        self.assertEqual((metrics['adoption_rate'], metrics['restore_rate']), (1, 1))
        other = tracker.app.test_client()
        self.assertEqual(other.get('/api/resume/metrics').status_code, 401)
        auth = {'username': 'other-user', 'password': 'test-only'}
        other.post('/api/auth/register', json=auth)
        other.post('/api/auth/login', json=auth)
        self.assertEqual(other.post(url, json={'eval_id': eval_id, 'action': 'apply_all'}).status_code, 409)
        self.assertEqual(other.get('/api/resume/metrics').get_json()['workflows'], [])

    def test_blocked_draft_does_not_accept_apply_all_metrics(self):
        with patch.object(tracker, '_call_deepseek', return_value=model_result('完成99单\n===修改摘要===\n改写')):
            d = self.client.post('/api/resume/optimize', json={'text': '完成10单'}).get_json()
        r = self.client.post('/api/resume/action', json={'eval_id': d['eval_id'], 'action': 'apply_all'})
        self.assertEqual(r.status_code, 409)

    def test_model_failure_does_not_overwrite_editor_or_count_as_draft(self):
        with patch.object(tracker, '_call_deepseek', side_effect=ResumeModelError('格式不正确', USAGE)):
            c = self.client.post('/api/resume/optimize', json={'text': '完成10单'})
        self.assertEqual(c.status_code, 502)
        m = self.client.get('/api/resume/metrics').get_json()['workflows'][0]
        self.assertEqual((m['requests'], m['drafts'], m['adoption_rate']), (1, 0, None))


    def test_lazy_table_migrates_without_touching_extension_jobs(self):
        token = self.client.post('/api/auth/extension-token').get_json()['token']
        extension = tracker.app.test_client()
        body = {'company': '本地合成公司', 'position': 'AI 产品实习', 'jd_url': 'https://company.example.test/job'}
        headers = {'Authorization': 'Bearer ' + token}
        first = extension.post('/api/extension/jobs', json=body, headers=headers).get_json()
        self.assertTrue(first['ok'])
        self.assertFalse(first['already'])
        # Simulate the schema before v2.1; this fixture is an isolated temporary DB.
        import sqlite3
        with closing(sqlite3.connect(tracker.DB_PATH)) as db, db:
            db.execute('DROP TABLE ai_eval_logs')
        self.assertEqual(self.client.get('/api/resume/metrics').get_json(), {'workflows': []})
        repeated = extension.post('/api/extension/jobs', json=body, headers=headers).get_json()
        self.assertEqual(repeated['id'], first['id'])
        self.assertTrue(repeated['already'])
        self.assertEqual(extension.post('/api/extension/jobs', json=body).status_code, 401)


class ResumeAiTests(unittest.TestCase):
    config = {'api_key': 'test', 'model': 'test', 'base_url': 'http://localhost'}

    def response(self, content, prompt=8, completion=4):
        response = Mock()
        response.json.return_value = {
            'choices': [{'message': {'content': content}}],
            'usage': {'prompt_tokens': prompt, 'completion_tokens': completion},
        }
        return response

    def test_roles_and_delta_only_include_replacements(self):
        original = '完成准备工作' * 30 + '\n访谈用户'
        current = original.replace('访谈用户', '访谈用户并归纳')
        actual = []
        for role in ('AI 产品', '产品', '运营', '财务'):
            messages, _ = prepare_resume_request('refine', original, target_role=role,
                                                 current=current, feedback='缩短描述')
            actual.append(messages[0]['content'].split('评审方向：')[1].split('。')[0])
            self.assertIn('【当前修改稿增量】', messages[-1]['content'])
            self.assertEqual(messages[-1]['content'].count('完成准备工作'), 30)
            self.assertIn('访谈用户并归纳', messages[-1]['content'])
        self.assertEqual(actual, ['AI产品', '产品经理', '产品运营', '通用'])

    def test_bad_format_retried_and_reported_usage_summed(self):
        with patch('resume_ai.requests.post', side_effect=[
            self.response('坏格式'), self.response('正文\n===修改摘要===\n摘要'),
        ]) as post:
            result = call_deepseek(self.config, [])
        self.assertEqual(post.call_count, 2)
        self.assertEqual((result.usage['attempts'], result.usage['prompt_tokens'], result.usage['completion_tokens']),
                         (2, 16, 8))

    def test_timeout_unknown_usage_is_not_zero_and_only_one_retry(self):
        with patch('resume_ai.requests.post', side_effect=[
            requests.Timeout, self.response('正文\n===修改摘要===\n摘要'),
        ]):
            result = call_deepseek(self.config, [])
        self.assertIsNone(result.usage['prompt_tokens'])
        self.assertEqual(result.usage['attempts'], 2)
        with patch('resume_ai.requests.post', side_effect=requests.Timeout) as post:
            with self.assertRaises(ResumeModelError) as error:
                call_deepseek(self.config, [])
        self.assertEqual(error.exception.status, 504)
        self.assertEqual(post.call_count, 2)
