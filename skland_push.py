# -*- coding: utf-8 -*-
"""可选的签到结果推送：Server酱³ / PushPlus / QMSG。

配置有两种方式（环境变量优先）：
  1. 程序目录下的 config.ini，[PUSH] 小节填写对应字段；
  2. 系统环境变量（字段名相同）：SC3_SENDKEY / SC3_UID / PUSHPLUS_TOKEN / TOPIC /
     QMSG_TOKEN / QQ / BOT。
未配置任何推送渠道时本模块什么都不做。
"""
from __future__ import annotations

import configparser
import logging
import os
import re
from datetime import date
from typing import Optional

import requests

from skland_core import get_app_dir

CONFIG_KEYS = ('SC3_SENDKEY', 'SC3_UID', 'PUSHPLUS_TOKEN', 'TOPIC', 'QMSG_TOKEN', 'QQ', 'BOT')


def load_push_config(config_path: Optional[str] = None) -> dict:
    """读取 config.ini 并与环境变量合并（环境变量优先）。"""
    cfg = {}
    path = config_path or os.path.join(get_app_dir(), 'config.ini')
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read(path, encoding='utf-8-sig')
    except (configparser.Error, OSError):
        pass
    for section in parser.sections():
        for key, value in parser.items(section):
            key = key.strip().upper()
            if key in CONFIG_KEYS:
                cfg[key] = (value or '').strip()
    for key in CONFIG_KEYS:
        env_value = os.environ.get(key, '').strip()
        if env_value:
            cfg[key] = env_value
    return cfg


def push_configured(cfg: dict) -> bool:
    return any(cfg.get(key) for key in ('SC3_SENDKEY', 'PUSHPLUS_TOKEN', 'QMSG_TOKEN'))


def _post(logger: logging.Logger, name: str, url: str, payload: dict,
          ok_code_key: str = 'code', ok_code=0, ok_success_key: Optional[str] = None):
    try:
        response = requests.post(url, json=payload, timeout=15)
    except Exception as exc:  # noqa: BLE001 - 推送失败不影响签到
        # 不直接把异常文本写入日志：推送 URL 里可能带有密钥
        logger.warning('%s 推送失败：%s', name, type(exc).__name__)
        return
    ok = response.status_code == 200
    if ok:
        try:
            data = response.json()
            if isinstance(data, dict):
                if ok_success_key is not None:
                    ok = bool(data.get(ok_success_key))
                elif ok_code_key in data:
                    ok = str(data.get(ok_code_key)) == str(ok_code)
        except ValueError:
            pass
    if ok:
        logger.info('%s 推送已发送', name)
    else:
        logger.warning('%s 推送失败：HTTP %s %s', name, response.status_code, response.text[:200])


def _push_serverchan3(cfg: dict, title: str, desp: str, logger: logging.Logger) -> None:
    sendkey = cfg.get('SC3_SENDKEY', '')
    if not sendkey:
        return
    uid = cfg.get('SC3_UID', '')
    if not uid:
        match = re.match(r'^sctp(\d+)t', sendkey)
        if not match:
            logger.warning('Server酱³ 配置有误：无法从 SendKey 解析 UID，请同时填写 SC3_UID')
            return
        uid = match.group(1)
    url = f'https://{uid}.push.ft07.com/send/{sendkey}.send'
    _post(logger, 'Server酱³', url, {'title': title, 'desp': desp})


def _push_pushplus(cfg: dict, title: str, desp: str, logger: logging.Logger) -> None:
    token = cfg.get('PUSHPLUS_TOKEN', '')
    if not token:
        return
    payload = {
        'token': token,
        'title': title,
        'content': desp,
        'template': 'txt',
    }
    topic = cfg.get('TOPIC', '')
    if topic:
        payload['topic'] = topic
    _post(logger, 'PushPlus', 'https://www.pushplus.plus/send', payload, ok_code=200)


def _push_qmsg(cfg: dict, title: str, desp: str, logger: logging.Logger) -> None:
    token = cfg.get('QMSG_TOKEN', '')
    if not token:
        return
    text = f'{title}\n{desp}'
    if len(text) > 500:
        text = text[:497] + '...'
    payload = {'msg': text}
    if cfg.get('QQ'):
        payload['qq'] = cfg['QQ']
    if cfg.get('BOT'):
        payload['bot'] = cfg['BOT']
    _post(logger, 'QMSG', f'https://qmsg.zendee.cn/jsend/{token}', payload,
          ok_success_key='success')


def push_all(lines: list, config_path: Optional[str] = None) -> bool:
    """发送签到结果。返回本次是否执行了推送。"""
    logger = logging.getLogger('skland')
    cfg = load_push_config(config_path)
    if not push_configured(cfg):
        return False
    title = f'森空岛签到结果 - {date.today().isoformat()}'
    desp = '\n'.join(lines) if lines else '今日没有可用的账号或没有输出'
    _push_serverchan3(cfg, title, desp, logger)
    _push_pushplus(cfg, title, desp, logger)
    _push_qmsg(cfg, title, desp, logger)
    return True
