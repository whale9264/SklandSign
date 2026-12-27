# -*- coding: utf-8 -*-
"""离线单元测试：用本地 mock HTTP 服务验证登录、签名、角色列表、签到与凭证存储。

运行方式（在 source 目录）：
    python -m unittest discover -s tests -v
不会访问任何真实服务器，也不需要真实账号。
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import sys
import threading
import unittest
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

SOURCE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SOURCE_DIR not in sys.path:
    sys.path.insert(0, SOURCE_DIR)

# 测试临时目录放在草稿目录内（系统临时目录可能受沙盒权限限制）
TEST_TMP = os.path.join(SOURCE_DIR, 'tests', '_tmp')
os.makedirs(TEST_TMP, exist_ok=True)


class TestTempDir:
    """测试用临时目录：用 os.makedirs 创建（权限继承正常），位于草稿目录内。

    tempfile.mkdtemp 在当前受限环境下会生成无法写入的 0o700 目录，因此不用它。
    清理由收尾阶段统一处理（草稿目录本身可整体移入回收站）。
    """

    def __init__(self):
        self.name = os.path.join(TEST_TMP, 'case_' + uuid.uuid4().hex[:10])
        os.makedirs(self.name, exist_ok=True)

    def cleanup(self):
        pass

import skland_push  # noqa: E402
from skland_core import (  # noqa: E402
    SklandClient,
    SklandError,
    TokenExpiredError,
    add_token,
    env_tokens,
    get_tokens,
    load_tokens,
    parse_user_token,
    run_sign_in,
    save_tokens,
    token_source,
)

ARK_BINDING = {
    'appCode': 'arknights', 'gameName': '明日方舟',
    'bindingList': [{
        'uid': '1001', 'gameId': 1, 'nickName': '博士', 'channelName': '官服',
        'level': 120, 'isDefault': True,
    }],
}

ENDFIELD_BINDING = {
    'appCode': 'endfield', 'gameName': '明日方舟：终末地',
    'bindingList': [{
        'channelName': '官服', 'roles': [
            {'roleId': 'r1', 'serverId': 's1', 'nickname': '管理员A'},
            {'roleId': 'r2', 'serverId': 's2', 'nickname': '管理员B'},
        ],
    }],
}

OTHER_BINDING = {'appCode': 'other', 'gameName': '其它游戏', 'bindingList': [{'uid': 'x'}]}


class MockState:
    def __init__(self):
        self.requests = []          # 已收到的请求
        self.routes = {}            # path -> (status, payload) 或 callable(req) -> (status, payload)
        self.binding_list = [ARK_BINDING, ENDFIELD_BINDING, OTHER_BINDING]
        self.ark_status = 'ok'
        self.endfield_fail_roles = set()
        self.ark_error_msg = ''

    def reply(self, path, payload, status=200):
        item = self.routes[path]
        if callable(item):
            return item(payload)
        return item

    def handle(self, req, path, body):
        self.requests.append({'method': req.command, 'path': path, 'headers': dict(req.headers),
                              'body': body})

    # --- 根据路径返回响应 ---
    def dispatch(self, req, path, body):
        self.handle(req, path, body)
        if path in self.routes:
            return self.routes[path]
        if path == '/grant':
            data = json.loads(body or b'{}')
            token = data.get('token')
            if token == 'bad-token':
                return 200, {'status': 1, 'msg': '登录已失效，请重新登录'}
            return 200, {'status': 0, 'data': {'code': f'grant-{token}'}}
        if path == '/cred':
            data = json.loads(body or b'{}')
            token = data.get('code', '')[len('grant-'):]
            return 200, {'code': 0, 'data': {'token': f'cred-token-{token}', 'cred': 'cred-secret'}}
        if path == '/binding':
            return 200, {'code': 0, 'data': {'list': self.binding_list}}
        if path == '/ark-sign':
            if self.ark_status == 'already':
                return 200, {'code': 1, 'message': '今日已签到，请勿重复签到'}
            if self.ark_status == 'error':
                return 200, {'code': 1, 'message': self.ark_error_msg or '系统繁忙，请稍后重试'}
            return 200, {'code': 0, 'data': {'awards': [
                {'resource': {'name': '合成玉', 'id': '4001'}, 'count': 200},
                {'resource': {'name': '龙门币', 'id': '4002'}, 'count': 2000},
            ]}}
        if path == '/endfield-sign':
            role_header = req.headers.get('sk-game-role', '')
            parts = role_header.split('_')
            role_id = parts[1] if len(parts) == 3 else ''
            if role_id in self.endfield_fail_roles:
                return 200, {'code': 1, 'message': '系统繁忙，请稍后重试'}
            return 200, {'code': 0, 'data': {
                'awardIds': [{'id': 'a1'}, {'id': 'a2'}],
                'resourceInfoMap': {'a1': {'name': '武陵调度券', 'count': 100},
                                    'a2': {'name': '干员经验', 'count': 5}},
            }}
        return 404, {'status': 404, 'msg': 'not found'}


class MockHandler(BaseHTTPRequestHandler):
    state: MockState = None  # 由测试注入

    def log_message(self, *args):  # 静默
        pass

    def _handle(self):
        length = int(self.headers.get('Content-Length') or 0)
        body = self.rfile.read(length) if length else b''
        path = self.path.split('?')[0]
        status, payload = self.state.dispatch(self, path, body)
        raw = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        self._handle()

    def do_POST(self):
        self._handle()


class SklandTestBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.state = MockState()
        handler = type('BoundHandler', (MockHandler,), {'state': cls.state})
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), handler)
        cls.base = f'http://127.0.0.1:{cls.server.server_address[1]}'
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        self.state.requests.clear()
        self.state.routes.clear()
        self.state.binding_list = [ARK_BINDING, ENDFIELD_BINDING, OTHER_BINDING]
        self.state.ark_status = 'ok'
        self.state.endfield_fail_roles = set()
        self.state.ark_error_msg = ''

    def make_client(self, token='tok-good', cred='cred-secret'):
        client = SklandClient(timeout=5, d_id_provider=lambda: 'Bfake-device')
        client.urls = {
            'binding': self.base + '/binding',
            'send_phone_code': self.base + '/send-code',
            'token_by_phone_code': self.base + '/login-code',
            'token_by_phone_password': self.base + '/login-pwd',
            'grant_code': self.base + '/grant',
            'cred_code': self.base + '/cred',
            'sign_arknights': self.base + '/ark-sign',
            'sign_endfield': self.base + '/endfield-sign',
        }
        client.set_credentials(token, cred)
        return client

    def finds(self, path):
        return [r for r in self.state.requests if r['path'] == path]


class SignatureTests(SklandTestBase):
    def verify_sign(self, request, token, payload):
        headers = request['headers']
        ca = {'platform': headers['platform'], 'timestamp': headers['timestamp'],
              'dId': headers['dId'], 'vName': headers['vName']}
        ca_str = json.dumps(ca, separators=(',', ':'))
        s = request['path'] + payload + headers['timestamp'] + ca_str
        expected = hashlib.md5(hmac.new(token.encode(), s.encode(), hashlib.sha256).hexdigest()
                               .encode()).hexdigest()
        self.assertEqual(headers['sign'], expected)
        self.assertEqual(headers['cred'], 'cred-secret')
        self.assertEqual(headers['dId'], 'Bfake-device')
        self.assertEqual(headers['platform'], '3')
        self.assertEqual(headers['vName'], '1.0.0')
        self.assertEqual(headers['X-Requested-With'], 'com.hypergryph.skland')
        self.assertEqual(headers['User-Agent'], 'Mozilla/5.0 (Linux; Android 12; SM-A5560 Build/V417IR; wv) '
                                                  'AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 '
                                                  'Chrome/101.0.4951.61 Safari/537.36; SKLand/1.52.1')

    def test_get_signature(self):
        self.make_client().get_binding_list()
        request = self.finds('/binding')[0]
        self.assertEqual(request['method'], 'GET')
        self.verify_sign(request, 'tok-good', '')

    def test_post_signature_uses_exact_json_body(self):
        self.make_client().sign_for_arknights(ARK_BINDING['bindingList'][0])
        request = self.finds('/ark-sign')[0]
        body = request['body'].decode('utf-8')
        self.assertEqual(json.loads(body), {'gameId': 1, 'uid': '1001'})
        self.verify_sign(request, 'tok-good', body)

    def test_signature_matches_known_vector(self):
        client = self.make_client()
        with mock.patch('skland_core.time.time', return_value=1700000000):
            sign, ca = client.generate_signature('/api/v1/game/attendance', '{"a": 1}')
        self.assertEqual(ca, {'platform': '3', 'timestamp': '1699999998', 'dId': 'Bfake-device',
                              'vName': '1.0.0'})
        ca_str = '{"platform":"3","timestamp":"1699999998","dId":"Bfake-device","vName":"1.0.0"}'
        s = '/api/v1/game/attendance' + '{"a": 1}' + '1699999998' + ca_str
        expected = hashlib.md5(hmac.new(b'tok-good', s.encode(), hashlib.sha256).hexdigest()
                               .encode()).hexdigest()
        self.assertEqual(sign, expected)


class LoginTests(SklandTestBase):
    def test_password_login(self):
        self.state.routes['/login-pwd'] = (200, {'status': 0, 'data': {'token': 'tok-x'}})
        self.assertEqual(self.make_client().login_by_password('13800000000', 'pw'), 'tok-x')
        request = self.finds('/login-pwd')[0]
        self.assertEqual(json.loads(request['body']), {'phone': '13800000000', 'password': 'pw'})
        self.assertEqual(request['headers']['dId'], 'Bfake-device')
        self.assertEqual(request['headers']['X-Requested-With'], 'com.hypergryph.skland')

    def test_password_login_failure_message(self):
        self.state.routes['/login-pwd'] = (200, {'status': 1, 'msg': '账号或密码错误'})
        with self.assertRaises(SklandError) as ctx:
            self.make_client().login_by_password('138', 'wrong')
        self.assertIn('账号或密码错误', str(ctx.exception))

    def test_password_login_empty_fields(self):
        with self.assertRaises(SklandError):
            self.make_client().login_by_password('', 'pw')
        self.assertEqual(self.state.requests, [])

    def test_send_phone_code_and_login(self):
        self.state.routes['/send-code'] = (200, {'status': 0})
        self.state.routes['/login-code'] = (200, {'status': 0, 'data': {'token': 'tok-c'}})
        client = self.make_client()
        client.send_phone_code('138')
        self.assertEqual(json.loads(self.finds('/send-code')[0]['body']), {'phone': '138', 'type': 2})
        self.assertEqual(client.login_by_phone_code('138', '123456'), 'tok-c')
        self.assertEqual(json.loads(self.finds('/login-code')[0]['body']),
                         {'phone': '138', 'code': '123456'})

    def test_send_phone_code_failure(self):
        self.state.routes['/send-code'] = (200, {'status': 1, 'msg': '需要完成安全验证'})
        with self.assertRaises(SklandError) as ctx:
            self.make_client().send_phone_code('138')
        self.assertIn('需要完成安全验证', str(ctx.exception))

    def test_cred_and_expired_token(self):
        client = self.make_client()
        data = client.get_cred_by_token('tok-good')
        self.assertEqual(data['cred'], 'cred-secret')
        self.assertEqual(json.loads(self.finds('/grant')[0]['body']),
                         {'appCode': '4ca99fa6b56cc2ba', 'token': 'tok-good', 'type': 0})
        self.assertEqual(json.loads(self.finds('/cred')[0]['body']), {'code': 'grant-tok-good', 'kind': 1})
        with self.assertRaises(TokenExpiredError):
            client.get_cred_by_token('bad-token')

    def test_binding_expired(self):
        self.state.binding_list = [ARK_BINDING]
        original_dispatch = self.state.dispatch

        def dispatch(req, path, body):
            if path == '/binding':
                self.state.handle(req, path, body)
                return 200, {'code': 1, 'message': '未登录，请先登录'}
            return original_dispatch(req, path, body)

        with mock.patch.object(self.state, 'dispatch', side_effect=dispatch):
            with self.assertRaises(TokenExpiredError):
                self.make_client().get_binding_list()


class BindingTests(SklandTestBase):
    def test_filters_games_and_maps_fields(self):
        bindings = self.make_client().get_binding_list()
        self.assertEqual([b['appCode'] for b in bindings], ['arknights', 'endfield'])
        self.assertEqual(bindings[0]['gameName'], '明日方舟')
        self.assertEqual(bindings[0]['nickName'], '博士')
        self.assertEqual(bindings[1]['gameName'], '明日方舟：终末地')

    def test_binding_error(self):
        original = self.state.dispatch

        def dispatch(req, path, body):
            if path == '/binding':
                self.state.handle(req, path, body)
                return 200, {'code': 1, 'message': '服务器开小差了'}
            return original(req, path, body)

        with mock.patch.object(self.state, 'dispatch', side_effect=dispatch):
            with self.assertRaises(SklandError) as ctx:
                self.make_client().get_binding_list()
        self.assertIn('服务器开小差了', str(ctx.exception))


class SignTests(SklandTestBase):
    def test_arknights_success(self):
        role = self.make_client().sign_for_arknights(ARK_BINDING['bindingList'][0])
        self.assertEqual(role.status, 'ok')
        self.assertEqual(role.game, '明日方舟')
        self.assertEqual(role.line, '[明日方舟]角色博士(官服)签到成功，获得了：合成玉×200、龙门币×2000')
        self.assertEqual(role.detail, '签到成功，获得了：合成玉×200、龙门币×2000')

    def test_arknights_already_and_failure(self):
        client = self.make_client()
        self.state.ark_status = 'already'
        role = client.sign_for_arknights(ARK_BINDING['bindingList'][0])
        self.assertEqual(role.status, 'already')
        self.assertEqual(role.line, '[明日方舟]角色博士(官服)今日已签到，无需重复签到')
        self.state.ark_status = 'error'
        self.state.ark_error_msg = '系统繁忙，请稍后再试'
        role = client.sign_for_arknights(ARK_BINDING['bindingList'][0])
        self.assertEqual(role.status, 'failed')
        self.assertEqual(role.line, '[明日方舟]角色博士(官服)签到失败：系统繁忙，请稍后再试')

    def test_endfield_two_roles(self):
        client = self.make_client()
        roles = client.sign_for_endfield(ENDFIELD_BINDING['bindingList'][0])
        self.assertEqual([r.status for r in roles], ['ok', 'ok'])
        self.assertEqual(roles[0].game, '明日方舟：终末地')
        self.assertEqual(roles[0].line,
                         '[明日方舟：终末地]角色管理员A(官服)签到成功，获得了：武陵调度券×100、干员经验×5')
        self.assertEqual(roles[1].detail, '签到成功，获得了：武陵调度券×100、干员经验×5')
        requests = self.finds('/endfield-sign')
        self.assertEqual(requests[0]['headers']['sk-game-role'], '3_r1_s1')
        self.assertEqual(requests[1]['headers']['sk-game-role'], '3_r2_s2')
        self.assertEqual(requests[0]['body'], b'')
        # POST 无请求体：签名中的 body 部分为空字符串
        headers = requests[0]['headers']
        ca = {'platform': headers['platform'], 'timestamp': headers['timestamp'],
              'dId': headers['dId'], 'vName': headers['vName']}
        s = '/endfield-sign' + '' + headers['timestamp'] + json.dumps(ca, separators=(',', ':'))
        expected = hashlib.md5(hmac.new(b'tok-good', s.encode(), hashlib.sha256).hexdigest()
                               .encode()).hexdigest()
        self.assertEqual(headers['sign'], expected)
        self.assertEqual(headers['sk-game-role'], '3_r1_s1')

    def test_endfield_one_role_fails_other_continues(self):
        self.state.endfield_fail_roles = {'r1'}
        roles = self.make_client().sign_for_endfield(ENDFIELD_BINDING['bindingList'][0])
        self.assertEqual([r.status for r in roles], ['failed', 'ok'])
        self.assertIn('签到失败：系统繁忙', roles[0].line)

    def test_endfield_missing_role_info(self):
        data = {'gameName': '明日方舟：终末地', 'channelName': '官服',
                'roles': [{'nickname': '残缺角色'}, {'roleId': 'r2', 'serverId': 's2', 'nickname': '管理员B'}]}
        roles = self.make_client().sign_for_endfield(data)
        self.assertEqual([r.status for r in roles], ['failed', 'ok'])
        self.assertIn('角色信息不完整', roles[0].line)

    def test_do_sign_combined_and_report(self):
        report = run_sign_in(['tok-good'], client=self.make_client())
        self.assertTrue(report.ok, report.lines)
        self.assertEqual(report.accounts, 1)
        self.assertEqual((report.role_ok, report.role_already, report.role_failed, report.account_errors),
                         (3, 0, 0, 0))
        self.assertEqual(report.summary_text(), '签到完成：成功 3 个角色')
        self.assertEqual(len(report.lines), 3)
        # 其它游戏的绑定被忽略，不发起签到请求
        self.assertEqual(len(self.finds('/ark-sign')), 1)
        self.assertEqual(len(self.finds('/endfield-sign')), 2)

    def test_report_already(self):
        self.state.ark_status = 'already'
        report = run_sign_in(['tok-good'], client=self.make_client())
        self.assertTrue(report.ok)
        self.assertEqual((report.role_ok, report.role_already), (2, 1))
        self.assertEqual(report.summary_text(), '签到完成：成功 2 个角色，今日已签到 1 个角色')

    def test_report_failed_role(self):
        self.state.endfield_fail_roles = {'r2'}
        report = run_sign_in(['tok-good'], client=self.make_client())
        self.assertFalse(report.ok)
        self.assertEqual((report.role_ok, report.role_failed, report.failed), (2, 1, 1))
        self.assertEqual(report.summary_text(), '签到完成：成功 2 个角色，失败 1 项')

    def test_multi_account_one_expired(self):
        report = run_sign_in(['tok-good', 'bad-token'], client=self.make_client())
        self.assertFalse(report.ok)
        self.assertEqual(report.accounts, 2)
        self.assertEqual((report.role_ok, report.account_errors, report.failed), (3, 1, 1))
        self.assertTrue(any(line.startswith('[账号 2] 签到失败：登录凭证无效或已过期') for line in report.lines))

    def test_multi_account_all_ok(self):
        report = run_sign_in(['tok-a', 'tok-b'], client=self.make_client())
        self.assertTrue(report.ok)
        self.assertEqual((report.role_ok, report.failed, report.accounts), (6, 0, 2))

    def test_no_binding(self):
        self.state.binding_list = [OTHER_BINDING]
        report = run_sign_in(['tok-good'], client=self.make_client())
        self.assertFalse(report.ok)
        self.assertEqual((report.role_ok, report.account_errors, report.failed), (0, 1, 1))
        self.assertIn('未找到可签到的角色', report.lines[0])

    def test_game_level_error_not_duplicated(self):
        """终末地角色列表为空但明日方舟正常时，明日方舟照常成功。"""
        self.state.binding_list = [ARK_BINDING, {'appCode': 'endfield', 'gameName': '明日方舟：终末地',
                                                 'bindingList': [{'channelName': '官服', 'roles': []}]}]
        report = run_sign_in(['tok-good'], client=self.make_client())
        self.assertTrue(report.ok)
        self.assertEqual((report.role_ok, report.role_already, report.failed), (1, 0, 0))
        self.assertEqual(len(report.lines), 1)

    def test_progress_callback_kinds(self):
        events = []
        self.state.ark_status = 'already'
        run_sign_in(['tok-good', 'bad-token'], client=self.make_client(),
                    progress=lambda line, kind: events.append((line, kind)))
        kinds = [kind for _, kind in events]
        self.assertIn('head', kinds)
        self.assertIn('ok', kinds)
        self.assertIn('info', kinds)
        self.assertIn('err', kinds)
        self.assertEqual(sum(1 for line, _ in events if line == '—— 账号 1/2 ——'), 1)

    def test_progress_callback_error_is_ignored(self):
        def broken(line, kind):
            raise RuntimeError('callback boom')

        report = run_sign_in(['tok-good'], client=self.make_client(), progress=broken)
        self.assertTrue(report.ok)

    def test_unreachable_server_reports_error(self):
        client = self.make_client()
        client.urls['grant_code'] = 'http://127.0.0.1:9/grant'
        client.timeout = 0.3
        with mock.patch('skland_core.time.sleep'):
            report = run_sign_in(['tok-good'], client=client)
        self.assertFalse(report.ok)
        self.assertEqual(report.account_errors, 1)
        self.assertIn('网络连接失败', report.lines[0])

    def test_d_id_failure(self):
        calls = []

        def provider():
            calls.append(1)
            raise RuntimeError('设备标识服务不可用')

        client = SklandClient(timeout=1, d_id_provider=provider)
        client.urls['binding'] = self.base + '/binding'
        with mock.patch('skland_core.time.sleep'):
            with self.assertRaises(SklandError) as ctx:
                client.get_binding_list()
        self.assertIn('获取设备标识失败', str(ctx.exception))
        self.assertEqual(len(calls), 2)

    def test_sign_token_full_flow(self):
        result = self.make_client().sign_token('tok-good')
        self.assertTrue(result.ok)
        self.assertEqual(len(result.roles), 3)
        grant = self.finds('/grant')[0]
        self.assertEqual(grant['method'], 'POST')


class TokenStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TestTempDir()
        self.addCleanup(self.tmp.cleanup)
        self.old_env = {k: os.environ.get(k) for k in ('TOKEN', 'SKLAND_DATA_DIR')}
        self.addCleanup(self.restore_env)
        os.environ.pop('TOKEN', None)
        os.environ['SKLAND_DATA_DIR'] = self.tmp.name

    def restore_env(self):
        for key, value in self.old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def test_parse_user_token(self):
        self.assertEqual(parse_user_token('{"data":{"content":" abc "}}'), 'abc')
        self.assertEqual(parse_user_token('"abc"'), 'abc')
        self.assertEqual(parse_user_token('plain-token'), 'plain-token')
        self.assertEqual(parse_user_token('  '), '')
        self.assertEqual(parse_user_token('{"data":{}}'), '')
        self.assertEqual(parse_user_token('{"data":{"content":123}}'), '')
        self.assertEqual(parse_user_token('123'), '')

    def test_save_load_add(self):
        path = os.path.join(self.tmp.name, 'TOKEN.txt')
        self.assertEqual(load_tokens(path), [])
        save_tokens(['a', 'b', 'a', '{"data":{"content":"c"}}'], path)
        self.assertEqual(load_tokens(path), ['a', 'b', 'c'])
        self.assertFalse(add_token('b', path))
        self.assertTrue(add_token('d', path))
        self.assertEqual(load_tokens(path), ['a', 'b', 'c', 'd'])
        self.assertEqual(token_source(), 'file')
        # 原子写入后不应残留临时文件
        self.assertFalse(os.path.exists(path + '.tmp'))

    def test_add_token_rejects_empty(self):
        with self.assertRaises(SklandError):
            add_token('', path=os.path.join(self.tmp.name, 'TOKEN.txt'))

    def test_env_priority(self):
        path = os.path.join(self.tmp.name, 'TOKEN.txt')
        save_tokens(['file-token'], path)
        os.environ['TOKEN'] = 'env-a, env-b'
        self.assertEqual(env_tokens(), ['env-a', 'env-b'])
        self.assertEqual(get_tokens(), ['env-a', 'env-b'])
        self.assertEqual(token_source(), 'env')
        os.environ['TOKEN'] = '{"data":{"content":"json-token"}}'
        self.assertEqual(env_tokens(), ['json-token'])
        os.environ['TOKEN'] = ''
        self.assertEqual(get_tokens(), ['file-token'])
        self.assertEqual(token_source(), 'file')

    def test_source_none(self):
        self.assertEqual(token_source(), 'none')
        self.assertEqual(get_tokens(), [])

    def test_load_tokens_handles_blank_lines(self):
        path = os.path.join(self.tmp.name, 'TOKEN.txt')
        with open(path, 'w', encoding='utf-8') as f:
            f.write('a\n\n  \nb\n')
        self.assertEqual(load_tokens(path), ['a', 'b'])


class PushConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TestTempDir()
        self.addCleanup(self.tmp.cleanup)
        self.old = {k: os.environ.get(k) for k in skland_push.CONFIG_KEYS}
        self.addCleanup(self.restore)
        for key in skland_push.CONFIG_KEYS:
            os.environ.pop(key, None)

    def restore(self):
        for key, value in self.old.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def test_empty_by_default(self):
        cfg = skland_push.load_push_config(os.path.join(self.tmp.name, 'missing.ini'))
        self.assertFalse(skland_push.push_configured(cfg))
        self.assertFalse(skland_push.push_all(['x'], os.path.join(self.tmp.name, 'missing.ini')))

    def test_reads_ini_and_env_overrides(self):
        path = os.path.join(self.tmp.name, 'config.ini')
        with open(path, 'w', encoding='utf-8-sig') as f:
            f.write('[PUSH]\nSC3_SENDKEY = sctp1tkey\nPUSHPLUS_TOKEN = pp-token\nTOPIC = grp\n'
                    'QMSG_TOKEN = qm-token\nQQ = 12345\n\n[OTHER]\nUNKNOWN = x\n')
        cfg = skland_push.load_push_config(path)
        self.assertEqual(cfg['SC3_SENDKEY'], 'sctp1tkey')
        self.assertEqual(cfg['PUSHPLUS_TOKEN'], 'pp-token')
        self.assertEqual(cfg['TOPIC'], 'grp')
        self.assertEqual(cfg['QMSG_TOKEN'], 'qm-token')
        self.assertEqual(cfg['QQ'], '12345')
        self.assertNotIn('UNKNOWN', cfg)
        os.environ['PUSHPLUS_TOKEN'] = 'env-token'
        self.assertEqual(skland_push.load_push_config(path)['PUSHPLUS_TOKEN'], 'env-token')

    def test_push_payloads(self):
        cfg = {'SC3_SENDKEY': 'sctp123tkey', 'PUSHPLUS_TOKEN': 'pp', 'TOPIC': 'grp',
               'QMSG_TOKEN': 'qm', 'QQ': '10001', 'BOT': ''}
        calls = []

        class FakeResponse:
            status_code = 200
            text = ''

            def __init__(self, data):
                self._data = data

            def json(self):
                return self._data

        def fake_post(url, json=None, timeout=None):
            calls.append((url, json, timeout))
            if 'pushplus' in url:
                return FakeResponse({'code': 200, 'msg': 'ok'})
            if 'qmsg' in url:
                return FakeResponse({'success': True})
            return FakeResponse({'code': 0})

        import logging
        with mock.patch.object(skland_push.requests, 'post', side_effect=fake_post):
            cfg_path = os.path.join(self.tmp.name, 'config.ini')
            with open(cfg_path, 'w', encoding='utf-8') as f:
                f.write('[PUSH]\nSC3_SENDKEY=sctp123tkey\nPUSHPLUS_TOKEN=pp\nTOPIC=grp\n'
                        'QMSG_TOKEN=qm\nQQ=10001\n')
            self.assertTrue(skland_push.push_all(['line1', 'line2'], cfg_path))
        self.assertEqual(len(calls), 3)
        sc_url, sc_payload, sc_timeout = calls[0]
        self.assertEqual(sc_url, 'https://123.push.ft07.com/send/sctp123tkey.send')
        self.assertEqual(sc_payload['desp'], 'line1\nline2')
        self.assertTrue(sc_payload['title'].startswith('森空岛签到结果 - '))
        self.assertEqual(sc_timeout, 15)
        pp_url, pp_payload, _ = calls[1]
        self.assertEqual(pp_url, 'https://www.pushplus.plus/send')
        self.assertEqual(pp_payload['token'], 'pp')
        self.assertEqual(pp_payload['template'], 'txt')
        self.assertEqual(pp_payload['topic'], 'grp')
        qm_url, qm_payload, _ = calls[2]
        self.assertEqual(qm_url, 'https://qmsg.zendee.cn/jsend/qm')
        self.assertEqual(qm_payload['qq'], '10001')
        self.assertNotIn('bot', qm_payload)

    def test_push_failure_does_not_raise(self):
        cfg_path = os.path.join(self.tmp.name, 'config.ini')
        with open(cfg_path, 'w', encoding='utf-8') as f:
            f.write('[PUSH]\nPUSHPLUS_TOKEN=pp\n')
        import logging
        logger = logging.getLogger('skland-test-push')
        with mock.patch.object(skland_push.requests, 'post', side_effect=RuntimeError('network down')):
            skland_push._push_pushplus({'PUSHPLUS_TOKEN': 'pp'}, 't', 'd', logger)


class SecurityModuleTests(unittest.TestCase):
    def test_security_module_imports(self):
        import SecuritySm
        self.assertTrue(callable(SecuritySm.get_d_id))
        self.assertTrue(SecuritySm.get_smid().endswith('0'))


if __name__ == '__main__':
    unittest.main(verbosity=2)
