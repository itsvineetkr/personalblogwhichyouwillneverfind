import re
import time
import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient
import analytics
import main


class AnalyticsHelpersTests(unittest.TestCase):
    def test_visit_tokens_are_signed_and_expire(self):
        token = analytics.sign_visit('a' * 32, 'test-secret')
        self.assertEqual(analytics.verify_visit(token, 'test-secret'), 'a' * 32)
        self.assertIsNone(analytics.verify_visit(token, 'wrong-secret'))
        self.assertIsNone(analytics.verify_visit('not-a-token', 'test-secret'))
        with patch('analytics.time.time', return_value=time.time() + 3700):
            self.assertIsNone(analytics.verify_visit(token, 'test-secret'))

    def test_referrer_removes_sensitive_parts(self):
        self.assertEqual(analytics.referral_origin('https://user:password@example.com/private?token=secret#fragment'), 'https://example.com')
        self.assertIsNone(analytics.referral_origin('javascript:alert(1)'))

    def test_details_validation(self):
        self.assertEqual(analytics.clean_details({'cpu_cores': 8, 'ram_gb': None, 'prefers_dark': False}), {'cpu_cores': 8, 'ram_gb': None, 'prefers_dark': False})
        for data in [{'ip_address': 'forged'}, {'cpu_cores': True}, {'cpu_cores': -1}, {'ram_gb': float('nan')}, {'timezone': 'x' * 513}, {'prefers_dark': 'yes'}, []]:
            with self.subTest(data=data), self.assertRaises(ValueError):
                analytics.clean_details(data)

    def test_local_addresses_not_geolocated(self):
        with patch('analytics.geo_reader') as reader:
            for address in ['127.0.0.1', '192.168.1.1', '::1', 'invalid']:
                self.assertEqual(analytics.ip_details(address), {})
            reader.assert_not_called()


class AnalyticsRouteTests(unittest.TestCase):
    def setUp(self):
        self.collection = MagicMock()
        self.collection.insert_one = AsyncMock()
        self.collection.update_one = AsyncMock()
        self.collection.create_index = AsyncMock()
        self.collection.drop_index = AsyncMock()
        self.collection.update_many = AsyncMock()
        self.cursor = self.collection.find.return_value
        self.cursor.sort.return_value = self.cursor
        self.cursor.skip.return_value = self.cursor
        self.cursor.limit.return_value = self.cursor
        self.cursor.to_list = AsyncMock(return_value=[])
        self.patches = [patch.object(analytics, 'COLLECTION', self.collection),
                        patch.object(analytics, 'ENABLED', True),
                        patch.object(analytics, 'RETENTION_DAYS', 90),
                        patch.object(main.database, 'get_posts', AsyncMock(return_value=[])),
                        patch.object(analytics, 'ip_details', return_value={})]
        for item in self.patches:
            item.start()
        self.client = TestClient(main.app)

    def tearDown(self):
        self.client.close()
        for item in reversed(self.patches):
            item.stop()

    def token(self):
        response = self.client.get('/')
        return re.search(r'data-visit-token="([^"]+)"', response.text).group(1)

    def test_public_visit_and_browser_report(self):
        response = self.client.get('/?secret=hidden', headers={'Referer': 'https://example.com/private?secret=x', 'X-Forwarded-For': '1.1.1.1'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers['cache-control'], 'private, no-store')
        visit = self.collection.insert_one.await_args.args[0]
        self.assertEqual(visit['path'], '/')
        self.assertEqual(visit['referrer'], 'https://example.com')
        self.assertNotEqual(visit['ip_address'], '1.1.1.1')
        self.assertIn('expires_at', visit)
        token = re.search(r'data-visit-token="([^"]+)"', response.text).group(1)
        response = self.client.post('/api/visit-details', headers={'X-Visit-Token': token}, json={'screen_width': 1920, 'prefers_dark': True})
        self.assertEqual(response.status_code, 202)
        query, update = self.collection.update_one.await_args.args
        self.assertEqual(query['_id'], visit['_id'])
        self.assertEqual(query['details_received_at'], {'$exists': False})
        self.assertEqual(update['$set']['details']['screen_width'], 1920)
        self.assertNotIn('upsert', self.collection.update_one.await_args.kwargs)

    def test_opt_out_and_admin_visits_excluded(self):
        for header in [{'DNT': '1'}, {'Sec-GPC': '1'}]:
            response = self.client.get('/', headers=header)
            self.assertNotIn('data-visit-token', response.text)
        self.client.cookies.set('admin_password', main.ADMIN_PASSWORD)
        response = self.client.get('/')
        self.assertNotIn('data-visit-token', response.text)
        self.collection.insert_one.assert_not_called()

    def test_disabled_collection(self):
        with patch.object(analytics, 'ENABLED', False):
            self.assertNotIn('data-visit-token', self.client.get('/').text)
            self.assertEqual(self.client.post('/api/visit-details', json={}).status_code, 202)
        self.collection.insert_one.assert_not_called()

    def test_invalid_and_oversized_reports(self):
        self.assertEqual(self.client.post('/api/visit-details', json={}).status_code, 403)
        token = self.token()
        headers = {'X-Visit-Token': token}
        self.assertEqual(self.client.post('/api/visit-details', headers=headers, json={'ip_address': 'forged'}).status_code, 400)
        self.assertEqual(self.client.post('/api/visit-details', headers=headers, content='x' * 8193).status_code, 413)
        self.assertEqual(self.client.post('/api/visit-details', headers={**headers, 'Sec-Fetch-Site': 'cross-site'}, json={}).status_code, 403)
        self.collection.update_one.assert_not_called()

    def test_startup_creates_sort_and_expiry_indexes(self):
        with TestClient(main.app):
            pass
        self.collection.create_index.assert_any_await([('visited_at', -1), ('_id', -1)])
        self.collection.create_index.assert_any_await('expires_at', expireAfterSeconds=0)

    def test_indefinite_retention_removes_existing_expiry(self):
        with patch.object(analytics, 'RETENTION_DAYS', 0):
            with TestClient(main.app) as client:
                self.assertEqual(client.get('/').status_code, 200)
        self.collection.drop_index.assert_awaited_once_with('expires_at_1')
        self.collection.update_many.assert_awaited_once_with(
            {'expires_at': {'$exists': True}}, {'$unset': {'expires_at': ''}})
        self.assertNotIn('expires_at', self.collection.insert_one.await_args.args[0])
        self.collection.create_index.assert_awaited_once_with([('visited_at', -1), ('_id', -1)])

    def test_indefinite_retention_handles_missing_index(self):
        self.collection.drop_index.side_effect = analytics.OperationFailure('Index not found', code=27)
        with patch.object(analytics, 'RETENTION_DAYS', 0), TestClient(main.app):
            pass
        self.collection.update_many.assert_awaited_once()

    def test_failed_geo_lookup_still_saves_visit(self):
        with patch.object(analytics, 'ip_details', side_effect=RuntimeError('unavailable')):
            self.assertEqual(self.client.get('/').status_code, 200)
        self.assertEqual(self.collection.insert_one.await_args.args[0]['ip_details'], {})

    def test_database_failure_does_not_break_blog(self):
        self.collection.insert_one.side_effect = RuntimeError('database unavailable')
        self.assertEqual(self.client.get('/').status_code, 200)

    def test_visitor_dashboard_is_private_and_escapes_values(self):
        self.assertEqual(self.client.get('/admin/visitors', follow_redirects=False).status_code, 303)
        self.collection.find.assert_not_called()
        self.client.cookies.set('admin_password', main.ADMIN_PASSWORD)
        self.cursor.to_list.return_value = [{
            'path': '/<script>alert(1)</script>', 'ip_address': '127.0.0.1', 'browser': 'Test',
            'device_type': 'desktop', 'visited_at': datetime.now(timezone.utc), 'ip_details': {},
            'details': {'cpu_cores': 8}, 'details_received_at': datetime.now(timezone.utc),
        }]
        response = self.client.get('/admin/visitors?page=2')
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('/<script>alert(1)</script>', response.text)
        self.assertIn('/&lt;script&gt;', response.text)
        self.cursor.skip.assert_called_with(50)
        self.assertEqual(response.headers['cache-control'], 'private, no-store')

    def test_database_error_is_visible_in_dashboard(self):
        self.client.cookies.set('admin_password', main.ADMIN_PASSWORD)
        self.cursor.to_list.side_effect = RuntimeError('unavailable')
        response = self.client.get('/admin/visitors')
        self.assertEqual(response.status_code, 200)
        self.assertIn('temporarily unavailable', response.text)
