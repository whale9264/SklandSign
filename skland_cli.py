# -*- coding: utf-8 -*-
"""森空岛命令行签到（供计划任务 / 启动器 / 其它自动化工具调用）。

用法：
  森空岛命令行签到.exe             执行签到并输出结果
  森空岛命令行签到.exe --no-push   执行签到但不推送
  森空岛命令行签到.exe --version   显示版本

退出码：0 全部成功或今日已签；1 有角色/账号签到失败；2 没有可用凭证
凭证来源：环境变量 TOKEN 优先，其次是程序目录的 TOKEN.txt（每行一个通行证 Token）。
"""
from __future__ import annotations

import argparse
import json
import logging
import sys

import skland_push
from skland_core import (
    VERSION,
    SklandClient,
    SklandError,
    get_tokens,
    setup_logging,
    run_sign_in,
)

logger = logging.getLogger('skland')


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog='森空岛命令行签到',
        description='森空岛自动签到（明日方舟 / 明日方舟：终末地）命令行版，适合计划任务等自动执行场景。')
    parser.add_argument('--run', action='store_true', help='执行签到（默认行为）')
    parser.add_argument('--no-push', action='store_true', help='本次签到不发送推送通知')
    parser.add_argument('--version', action='store_true', help='显示版本号后退出')
    return parser


def _emit(line: str, kind: str = 'info') -> None:
    try:
        print(line, flush=True)
    except UnicodeEncodeError:
        # 极少数旧控制台编码无法显示全部字符时，用替代字符避免程序崩溃
        encoding = getattr(sys.stdout, 'encoding', None) or 'utf-8'
        print(line.encode(encoding, errors='replace').decode(encoding), flush=True)


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if args.version:
        _emit(f'森空岛命令行签到 v{VERSION}')
        return 0

    setup_logging(console=False)
    try:
        tokens = get_tokens()
    except SklandError as exc:
        _emit(f'读取账号凭证失败：{exc}')
        return 2
    if not tokens:
        _emit('未找到账号凭证。')
        _emit('请先运行「森空岛签到助手」添加账号；或在程序目录放置 TOKEN.txt（每行一个通行证 Token）；')
        _emit('也可以设置环境变量 TOKEN（多个账号用英文逗号分隔）。')
        return 2

    try:
        report = run_sign_in(tokens, client=SklandClient(), progress=_emit)
    except Exception as exc:  # noqa: BLE001 - 兜底：保证命令行给出可读错误而非栈信息
        logger.exception('签到流程异常')
        _emit(f'签到过程发生异常：{type(exc).__name__}: {exc}')
        return 1

    if not args.no_push:
        try:
            skland_push.push_all(report.lines)
        except Exception:  # noqa: BLE001 - 推送失败不影响签到结果
            logger.debug('推送流程异常', exc_info=True)

    _emit(report.summary_text())
    return 0 if report.ok else 1


if __name__ == '__main__':
    sys.exit(main())
