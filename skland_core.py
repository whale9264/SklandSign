# -*- coding: utf-8 -*-
"""森空岛签到核心逻辑（无界面，可被图形界面 / 命令行 / 定时任务复用）。

协议实现基于开源项目 skyland-auto-sign（MIT License, Copyright (c) 2023 xxyz30）：
  - 登录：鹰角网络通行证 密码 / 手机验证码 / 网页端 Token
  - 签到：明日方舟、明日方舟：终末地
本文件不包含任何账号、凭证或日志；所有数据只读写调用方的本机目录。
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import sys
import time
from dataclasses import dataclass, field
from datetime import date
from typing import Callable, Optional
from urllib import parse

import requests

from SecuritySm import get_d_id

VERSION = '1.0.0'

APP_CODE = '4ca99fa6b56cc2ba'
TOKEN_FILE_NAME = 'TOKEN.txt'
USER_AGENT = ('Mozilla/5.0 (Linux; Android 12; SM-A5560 Build/V417IR; wv) AppleWebKit/537.36 '
              '(KHTML, like Gecko) Version/4.0 Chrome/101.0.4951.61 Safari/537.36; SKLand/1.52.1')
DEFAULT_TIMEOUT = 20.0

DEFAULT_GAME_NAMES = {
    'arknights': '明日方舟',
    'endfield': '明日方舟：终末地',
}
GAME_ORDER = ('arknights', 'endfield')  # 只处理这两个游戏

# 接口地址（测试时可整体替换为本地 mock 服务）
URLS = {
    'binding': 'https://zonai.skland.com/api/v1/game/player/binding',
    'send_phone_code': 'https://as.hypergryph.com/general/v1/send_phone_code',
    'token_by_phone_code': 'https://as.hypergryph.com/user/auth/v2/token_by_phone_code',
    'token_by_phone_password': 'https://as.hypergryph.com/user/auth/v1/token_by_phone_password',
    'grant_code': 'https://as.hypergryph.com/user/oauth2/v2/grant',
    'cred_code': 'https://zonai.skland.com/web/v1/user/auth/generate_cred_by_code',
    'sign_arknights': 'https://zonai.skland.com/api/v1/game/attendance',
    'sign_endfield': 'https://zonai.skland.com/web/v1/game/endfield/attendance',
}


class SklandError(Exception):
    """业务或网络错误，消息可直接展示给用户。"""


class TokenExpiredError(SklandError):
    """登录凭证已失效，需要重新添加账号。"""


# ---------------------------------------------------------------------------
# 目录与日志
# ---------------------------------------------------------------------------
def get_app_dir() -> str:
    """数据目录：打包后为 exe 所在目录，源码运行时为源码目录。

    可用环境变量 SKLAND_DATA_DIR 覆盖（便于测试或便携使用）。
    """
    override = os.environ.get('SKLAND_DATA_DIR', '').strip()
    if override:
        return os.path.abspath(override)
    if getattr(sys, 'frozen', False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def setup_logging(app_dir: Optional[str] = None, console: bool = False) -> logging.Logger:
    """初始化日志：写入 <数据目录>/logs/YYYY-MM-DD.log。日志不含凭证。"""
    logger = logging.getLogger('skland')
    logger.setLevel(logging.INFO)
    logger.propagate = False
    if logger.handlers:
        return logger
    fmt = logging.Formatter('%(asctime)s [%(levelname)s] %(message)s')
    try:
        logs_dir = os.path.join(app_dir or get_app_dir(), 'logs')
        os.makedirs(logs_dir, exist_ok=True)
        fh = logging.FileHandler(
            os.path.join(logs_dir, date.today().isoformat() + '.log'), encoding='utf-8')
        fh.setFormatter(fmt)
        logger.addHandler(fh)
    except OSError:
        pass  # 目录不可写时不阻塞主流程
    if console:
        sh = logging.StreamHandler()
        sh.setFormatter(fmt)
        logger.addHandler(sh)
    if not logger.handlers:
        logger.addHandler(logging.NullHandler())
    return logger


# ---------------------------------------------------------------------------
# 本地凭证存储（TOKEN.txt：一行一个通行证 Token）
# ---------------------------------------------------------------------------
def token_file_path(app_dir: Optional[str] = None) -> str:
    return os.path.join(app_dir or get_app_dir(), TOKEN_FILE_NAME)


def parse_user_token(text: str) -> str:
    """把网页端复制的 JSON / 带引号的字符串 / 纯 token 统一解析成 token 字符串。"""
    s = (text or '').strip()
    if not s:
        return ''
    try:
        obj = json.loads(s)
    except Exception:
        return s
    if isinstance(obj, dict):
        data = obj.get('data')
        if isinstance(data, dict) and isinstance(data.get('content'), str):
            return data['content'].strip()
    elif isinstance(obj, str):
        return obj.strip()
    return ''


def load_tokens(path: Optional[str] = None) -> list:
    """读取本机保存的账号凭证（去重、保持顺序）。"""
    path = path or token_file_path()
    if not os.path.exists(path):
        return []
    tokens = []
    try:
        with open(path, 'r', encoding='utf-8') as f:
            for line in f:
                token = parse_user_token(line.strip())
                if token and token not in tokens:
                    tokens.append(token)
    except OSError as exc:
        raise SklandError(f'读取凭证文件失败：{exc}') from exc
    return tokens


def save_tokens(tokens, path: Optional[str] = None) -> None:
    """原子写入凭证文件（一行一个）。"""
    path = path or token_file_path()
    cleaned = []
    for token in tokens:
        token = parse_user_token(token)
        if token and token not in cleaned:
            cleaned.append(token)
    try:
        os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8', newline='\n') as f:
            if cleaned:
                f.write('\n'.join(cleaned) + '\n')
        os.replace(tmp, path)
    except OSError as exc:
        raise SklandError(f'保存凭证失败：{exc}') from exc


def add_token(token: str, path: Optional[str] = None) -> bool:
    """追加一个账号凭证；已存在时返回 False。"""
    token = parse_user_token(token)
    if not token:
        raise SklandError('凭证内容为空或格式不正确')
    path = path or token_file_path()
    tokens = load_tokens(path)
    if token in tokens:
        return False
    tokens.append(token)
    save_tokens(tokens, path)
    return True


def env_tokens() -> list:
    """读取环境变量 TOKEN（多个账号用英文逗号分隔；也支持整段 JSON）。"""
    raw = os.environ.get('TOKEN', '').strip()
    if not raw:
        return []
    try:
        obj = json.loads(raw)
        if isinstance(obj, dict):
            token = parse_user_token(raw)
            return [token] if token else []
    except Exception:
        pass
    tokens = []
    for part in raw.split(','):
        token = parse_user_token(part)
        if token and token not in tokens:
            tokens.append(token)
    return tokens


def get_tokens() -> list:
    """当前生效的凭证：环境变量 TOKEN 优先，其次是本机 TOKEN.txt。"""
    tokens = env_tokens()
    if tokens:
        return tokens
    return load_tokens()


def token_source() -> str:
    """返回 'env'、'file' 或 'none'。"""
    if env_tokens():
        return 'env'
    return 'file' if load_tokens() else 'none'


# ---------------------------------------------------------------------------
# 结果模型
# ---------------------------------------------------------------------------
@dataclass
class RoleResult:
    game: str
    nickname: str
    channel: str
    status: str          # 'ok' 本次签到成功 / 'already' 今日已签到 / 'failed' 失败
    detail: str          # 奖励描述或失败原因
    line: str            # 给人看的完整一行


@dataclass
class SignResult:
    ok: bool
    lines: list = field(default_factory=list)
    roles: list = field(default_factory=list)
    error: Optional[str] = None


@dataclass
class RunReport:
    ok: bool = True
    accounts: int = 0
    lines: list = field(default_factory=list)
    role_ok: int = 0
    role_already: int = 0
    role_failed: int = 0
    account_errors: int = 0

    @property
    def failed(self) -> int:
        return self.role_failed + self.account_errors

    @property
    def roles_checked(self) -> int:
        return self.role_ok + self.role_already + self.role_failed

    def summary_text(self) -> str:
        if not self.accounts:
            return '签到未执行：没有可用的账号凭证。'
        text = f'签到完成：成功 {self.role_ok} 个角色'
        if self.role_already:
            text += f'，今日已签到 {self.role_already} 个角色'
        if self.failed:
            text += f'，失败 {self.failed} 项'
        return text


# ---------------------------------------------------------------------------
# 森空岛客户端
# ---------------------------------------------------------------------------
class SklandClient:
    """一个客户端实例串行处理若干账号，线程间不要共享。"""

    def __init__(self, timeout: float = DEFAULT_TIMEOUT, session=None, d_id_provider=None):
        self.timeout = timeout
        self._session = session or requests.Session()
        self._d_id_provider = d_id_provider or get_d_id
        self._d_id = ''
        self._token = ''
        self._cred = ''
        self.urls = dict(URLS)
        self.logger = logging.getLogger('skland')

    # ---- 请求基础设施 ----
    def _request(self, method: str, url: str, **kwargs):
        kwargs.setdefault('timeout', self.timeout)
        last_exc = None
        for attempt in range(2):
            try:
                return self._session.request(method, url, **kwargs)
            except (requests.ConnectionError, requests.Timeout) as exc:
                last_exc = exc
                if attempt == 0:
                    time.sleep(1.0)
            except requests.RequestException as exc:
                raise SklandError(f'网络请求失败：{exc}') from exc
        raise SklandError(f'网络连接失败，请检查网络后重试（{last_exc}）')

    @staticmethod
    def _message(payload: dict) -> str:
        for key in ('msg', 'message', 'error'):
            value = payload.get(key)
            if isinstance(value, str) and value:
                return value
        return '服务器返回未知错误'

    def _json(self, response, what: str) -> dict:
        try:
            payload = response.json()
        except ValueError as exc:
            raise SklandError(
                f'{what}失败：服务器返回了无法解析的内容（HTTP {response.status_code}）') from exc
        if not isinstance(payload, dict):
            raise SklandError(f'{what}失败：服务器返回内容格式不正确')
        return payload

    def get_d_id(self) -> str:
        """惰性获取数美设备标识；失败自动重试一次。"""
        if self._d_id:
            return self._d_id
        last_error = None
        for attempt in range(2):
            try:
                value = self._d_id_provider()
            except Exception as exc:  # noqa: BLE001 - 第三方实现可能抛任意异常
                last_error = exc
                if attempt == 0:
                    time.sleep(1.0)
                continue
            if isinstance(value, str) and value:
                self._d_id = value
                return value
            last_error = RuntimeError('返回了空的设备标识')
        raise SklandError(f'获取设备标识失败：{last_error or "未知错误"}')

    def _login_headers(self) -> dict:
        return {
            'User-Agent': USER_AGENT,
            'Accept-Encoding': 'gzip',
            'Connection': 'close',
            'dId': self.get_d_id(),
            'X-Requested-With': 'com.hypergryph.skland',
        }

    def set_credentials(self, token: str, cred: str) -> None:
        self._token = token or ''
        self._cred = cred or ''

    # ---- 请求签名 ----
    def generate_signature(self, path: str, body_or_query: str):
        """返回 (sign, 签名头字典)。与上游实现保持一致（时间戳提前 2 秒）。"""
        t = str(int(time.time()) - 2)
        header_ca = {
            'platform': '3',
            'timestamp': t,
            'dId': self.get_d_id(),
            'vName': '1.0.0',
        }
        header_ca_str = json.dumps(header_ca, separators=(',', ':'))
        s = path + body_or_query + t + header_ca_str
        token = self._token.encode('utf-8')
        hex_s = hmac.new(token, s.encode('utf-8'), hashlib.sha256).hexdigest()
        sign = hashlib.md5(hex_s.encode('utf-8')).hexdigest()
        return sign, header_ca

    def _signed_headers(self, url: str, method: str, body=None) -> dict:
        parsed = parse.urlparse(url)
        if method.upper() == 'GET':
            payload = parsed.query
        else:
            payload = json.dumps(body) if body is not None else ''
        sign, header_ca = self.generate_signature(parsed.path, payload)
        headers = {
            'cred': self._cred,
            'User-Agent': USER_AGENT,
            'Accept-Encoding': 'gzip',
            'Connection': 'close',
            'X-Requested-With': 'com.hypergryph.skland',
        }
        headers['sign'] = sign
        headers.update(header_ca)
        return headers

    # ---- 登录 ----
    def _extract_token(self, payload: dict, what: str) -> str:
        if payload.get('status') != 0:
            raise SklandError(f'{what}失败：{self._message(payload)}')
        data = payload.get('data')
        token = data.get('token') if isinstance(data, dict) else None
        if not isinstance(token, str) or not token:
            raise SklandError(f'{what}失败：服务器没有返回登录凭证')
        return token

    def login_by_password(self, phone: str, password: str) -> str:
        phone, password = (phone or '').strip(), password or ''
        if not phone or not password:
            raise SklandError('请填写手机号和密码')
        response = self._request(
            'POST', self.urls['token_by_phone_password'],
            json={'phone': phone, 'password': password}, headers=self._login_headers())
        payload = self._json(response, '密码登录')
        return self._extract_token(payload, '密码登录')

    def send_phone_code(self, phone: str) -> None:
        phone = (phone or '').strip()
        if not phone:
            raise SklandError('请填写手机号')
        response = self._request(
            'POST', self.urls['send_phone_code'], json={'phone': phone, 'type': 2},
            headers=self._login_headers())
        payload = self._json(response, '发送验证码')
        if payload.get('status') != 0:
            raise SklandError('发送验证码失败：' + self._message(payload))

    def login_by_phone_code(self, phone: str, code: str) -> str:
        phone, code = (phone or '').strip(), (code or '').strip()
        if not phone or not code:
            raise SklandError('请填写手机号和验证码')
        response = self._request(
            'POST', self.urls['token_by_phone_code'], json={'phone': phone, 'code': code},
            headers=self._login_headers())
        payload = self._json(response, '验证码登录')
        return self._extract_token(payload, '验证码登录')

    # ---- 凭证 ----
    def get_grant_code(self, token: str) -> str:
        response = self._request(
            'POST', self.urls['grant_code'],
            json={'appCode': APP_CODE, 'token': token, 'type': 0},
            headers=self._login_headers())
        payload = self._json(response, '获取认证代码')
        if response.status_code != 200 or payload.get('status') != 0:
            message = self._message(payload)
            if '无效' in message or '过期' in message or '失效' in message:
                raise TokenExpiredError(f'登录凭证无效或已过期：{message}')
            raise SklandError(f'获取认证代码失败：{message}')
        data = payload.get('data')
        code = data.get('code') if isinstance(data, dict) else None
        if not isinstance(code, str) or not code:
            raise SklandError('获取认证代码失败：服务器没有返回认证代码')
        return code

    def get_cred(self, grant: str) -> dict:
        response = self._request(
            'POST', self.urls['cred_code'], json={'code': grant, 'kind': 1},
            headers=self._login_headers())
        payload = self._json(response, '获取签到凭证')
        if payload.get('code') != 0:
            raise SklandError('获取签到凭证失败：' + self._message(payload))
        data = payload.get('data')
        if not isinstance(data, dict) or not data.get('cred') or not data.get('token'):
            raise SklandError('获取签到凭证失败：服务器没有返回完整凭证')
        return data

    def get_cred_by_token(self, token: str) -> dict:
        return self.get_cred(self.get_grant_code(token))

    # ---- 角色列表 ----
    def get_binding_list(self) -> list:
        url = self.urls['binding']
        response = self._request('GET', url, headers=self._signed_headers(url, 'GET'))
        payload = self._json(response, '获取角色列表')
        if payload.get('code') != 0:
            message = self._message(payload)
            if '未登录' in message or '登录失效' in message or '重新登录' in message:
                raise TokenExpiredError('登录已失效，请重新添加账号')
            raise SklandError('获取角色列表失败：' + message)
        bindings = []
        data = payload.get('data') or {}
        for item in data.get('list') or []:
            app_code = item.get('appCode')
            if app_code not in GAME_ORDER:
                continue
            game_name = item.get('gameName') or DEFAULT_GAME_NAMES.get(app_code, '')
            for raw in item.get('bindingList') or []:
                binding = dict(raw)
                binding['appCode'] = app_code
                binding['gameName'] = game_name
                bindings.append(binding)
        return bindings

    # ---- 签到 ----
    @staticmethod
    def _is_already(message: str) -> bool:
        return any(word in message for word in ('重复签到', '已签到', '已经签到', '已领取'))

    def _format_awards(self, prefix: str, award_ids, info_map: dict) -> str:
        awards = []
        for award_id in award_ids or []:
            info = info_map.get(award_id) or {}
            name = info.get('name') or '奖励'
            count = info.get('count') or 1
            awards.append(f'{name}×{count}')
        if awards:
            return prefix + '签到成功，获得了：' + '、'.join(awards)
        return prefix + '签到成功'

    def sign_for_arknights(self, data: dict) -> RoleResult:
        game = data.get('gameName') or DEFAULT_GAME_NAMES['arknights']
        channel = data.get('channelName') or ''
        nickname = data.get('nickName') or ''
        prefix = f'[{game}]角色{nickname}({channel})'
        url = self.urls['sign_arknights']
        body = {'gameId': data.get('gameId'), 'uid': data.get('uid')}
        headers = self._signed_headers(url, 'POST', body)
        response = self._request('POST', url, headers=headers, json=body)
        payload = self._json(response, '明日方舟签到')
        if payload.get('code') != 0:
            message = self._message(payload)
            if self._is_already(message):
                return RoleResult(game, nickname, channel, 'already', message,
                                  prefix + '今日已签到，无需重复签到')
            return RoleResult(game, nickname, channel, 'failed', message,
                              prefix + f'签到失败：{message}')
        data_obj = payload.get('data') or {}
        awards = []
        for award in data_obj.get('awards') or []:
            resource = award.get('resource') or {}
            name = resource.get('name') or '奖励'
            count = award.get('count') or 1
            awards.append({'name': name, 'count': count})
        info_map = {str(i): {'name': a['name'], 'count': a['count']} for i, a in enumerate(awards)}
        line = self._format_awards(prefix, [str(i) for i in range(len(awards))], info_map)
        return RoleResult(game, nickname, channel, 'ok', line[len(prefix):], line)

    def _sign_endfield_role(self, role: dict, game: str, nickname: str,
                            channel: str) -> RoleResult:
        prefix = f'[{game}]角色{nickname}({channel})'
        role_id, server_id = role.get('roleId'), role.get('serverId')
        if not role_id or not server_id:
            raise SklandError('角色信息不完整，无法签到')
        url = self.urls['sign_endfield']
        headers = self._signed_headers(url, 'POST', None)
        headers.update({
            'Content-Type': 'application/json',
            'sk-game-role': f'3_{role_id}_{server_id}',
            'referer': 'https://game.skland.com/',
            'origin': 'https://game.skland.com/',
        })
        response = self._request('POST', url, headers=headers)
        payload = self._json(response, '终末地签到')
        if payload.get('code') != 0:
            message = self._message(payload)
            if self._is_already(message):
                return RoleResult(game, nickname, channel, 'already', message,
                                  prefix + '今日已签到，无需重复签到')
            return RoleResult(game, nickname, channel, 'failed', message,
                              prefix + f'签到失败：{message}')
        data = payload.get('data') or {}
        info_map = data.get('resourceInfoMap') or {}
        award_ids = []
        for item in data.get('awardIds') or []:
            if isinstance(item, dict) and item.get('id') is not None:
                award_ids.append(item.get('id'))
        line = self._format_awards(prefix, award_ids, info_map)
        return RoleResult(game, nickname, channel, 'ok', line[len(prefix):], line)

    def sign_for_endfield(self, data: dict) -> list:
        game = data.get('gameName') or DEFAULT_GAME_NAMES['endfield']
        channel = data.get('channelName') or ''
        results = []
        for role in data.get('roles') or []:
            nickname = role.get('nickname') or ''
            try:
                results.append(self._sign_endfield_role(role, game, nickname, channel))
            except SklandError as exc:
                prefix = f'[{game}]角色{nickname}({channel})'
                results.append(RoleResult(game, nickname, channel, 'failed', str(exc),
                                          prefix + f'签到失败：{exc}'))
        return results

    def do_sign(self, cred_resp: dict) -> SignResult:
        """使用 get_cred_by_token / get_cred_by_token 返回的凭证签到。"""
        if not isinstance(cred_resp, dict) or not cred_resp.get('token') or not cred_resp.get('cred'):
            raise SklandError('签到凭证不完整')
        self.set_credentials(cred_resp.get('token'), cred_resp.get('cred'))
        bindings = self.get_binding_list()
        if not bindings:
            line = '未找到可签到的角色（请确认账号已绑定明日方舟 / 明日方舟：终末地角色）'
            return SignResult(ok=False, lines=[line], error=line)
        result = SignResult(ok=True)
        for binding in bindings:
            app_code = binding.get('appCode')
            game = binding.get('gameName') or DEFAULT_GAME_NAMES.get(app_code, app_code or '')
            try:
                if app_code == 'arknights':
                    roles = [self.sign_for_arknights(binding)]
                elif app_code == 'endfield':
                    roles = self.sign_for_endfield(binding)
                    if not roles:
                        self.logger.warning('[%s] 账号没有终末地角色，跳过', game)
                        continue
                else:
                    continue
            except SklandError as exc:
                # 不直接写进 lines：没有角色成功时由 run_sign_in 记为账号错误，
                # 其他角色成功时由 run_sign_in 追加为失败项，避免重复输出。
                result.ok = False
                result.error = f'[{game}]签到失败：{exc}'
                continue
            for role in roles:
                result.roles.append(role)
                result.lines.append(role.line)
                if role.status == 'failed':
                    result.ok = False
        if not result.roles and not result.lines:
            line = '未找到可签到的角色（请确认账号已绑定明日方舟 / 明日方舟：终末地角色）'
            return SignResult(ok=False, lines=[line], error=line)
        return result

    def sign_token(self, token: str) -> SignResult:
        return self.do_sign(self.get_cred_by_token(token))


def run_sign_in(tokens, client: Optional[SklandClient] = None,
                progress: Optional[Callable[[str, str], None]] = None) -> RunReport:
    """对一组 Token 依次签到，返回汇总结果。不会修改或删除本机凭证文件。

    progress(line, kind) 中 kind 取值：head / ok / info / err。
    """
    logger = logging.getLogger('skland')
    tokens = [t for t in tokens if t]
    report = RunReport(accounts=len(tokens))

    def emit(line: str, kind: str = 'info') -> None:
        if progress is not None:
            try:
                progress(line, kind)
            except Exception:  # noqa: BLE001 - 进度回调失败不影响签到
                logger.debug('progress 回调失败', exc_info=True)

    if not tokens:
        report.ok = False
        line = '未找到可用的账号凭证，请先添加账号。'
        report.lines.append(line)
        logger.warning(line)
        emit(line, 'err')
        return report

    client = client or SklandClient()
    logger.info('===== 开始签到，共 %s 个账号 =====', len(tokens))

    for index, token in enumerate(tokens, 1):
        if len(tokens) > 1:
            emit(f'—— 账号 {index}/{len(tokens)} ——', 'head')
        try:
            result = client.sign_token(token)
        except TokenExpiredError as exc:
            report.account_errors += 1
            line = f'[账号 {index}] 签到失败：{exc}'
            report.lines.append(line)
            logger.warning(line)
            emit(line, 'err')
            continue
        except SklandError as exc:
            report.account_errors += 1
            line = f'[账号 {index}] 签到失败：{exc}'
            report.lines.append(line)
            logger.warning(line)
            emit(line, 'err')
            continue
        except Exception as exc:  # noqa: BLE001 - 单个账号异常不影响其他账号
            report.account_errors += 1
            line = f'[账号 {index}] 签到失败：{type(exc).__name__}: {exc}'
            report.lines.append(line)
            logger.error(line, exc_info=True)
            emit(line, 'err')
            continue

        for role in result.roles:
            if role.status == 'ok':
                report.role_ok += 1
                kind = 'ok'
            elif role.status == 'already':
                report.role_already += 1
                kind = 'info'
            else:
                report.role_failed += 1
                kind = 'err'
            report.lines.append(role.line)
            logger.info(role.line)
            emit(role.line, kind)

        if not result.roles:
            report.account_errors += 1
            line = result.error or (result.lines[0] if result.lines else '未找到可签到的角色')
            if len(tokens) > 1:
                line = f'[账号 {index}] {line}'
            report.lines.append(line)
            logger.warning(line)
            emit(line, 'err')
        elif result.error:
            # 个别游戏绑定异常但其他角色已处理：按失败项记录
            report.role_failed += 1
            report.lines.append(result.error)
            logger.warning(result.error)
            emit(result.error, 'err')

    report.ok = report.failed == 0 and (report.role_ok + report.role_already) > 0
    logger.info(report.summary_text())
    return report
