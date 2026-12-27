# -*- coding: utf-8 -*-
"""森空岛签到助手 —— 图形界面版（Windows / tkinter）。

功能：
  - 添加账号：鹰角网络通行证 密码登录 / 手机验证码登录 / 网页端 Token 登录
  - 一键签到：明日方舟、明日方舟：终末地（多账号、多角色）
  - 凭证只保存在本机程序目录的 TOKEN.txt；界面与日志不显示凭证内容
  - 可选推送：读取程序目录 config.ini 或环境变量（见 使用说明.txt）
"""
from __future__ import annotations

import ctypes
import logging
import os
import sys
import threading
import time
import tkinter as tk
import webbrowser
from tkinter import messagebox, scrolledtext, ttk
from tkinter import font as tkfont  # noqa: F401 - 保证 tkinter.font 被打包

from skland_core import (
    VERSION,
    SklandClient,
    SklandError,
    add_token,
    env_tokens,
    get_app_dir,
    get_tokens,
    load_tokens,
    parse_user_token,
    run_sign_in,
    setup_logging,
    token_file_path,
    token_source,
)
import skland_push

logger = logging.getLogger('skland')

# ------------------------------- 视觉常量 -------------------------------
BG = '#F3F5FA'
CARD = '#FFFFFF'
TEXT = '#1F2937'
MUTED = '#6B7280'
FAINT = '#9AA3B2'
BORDER = '#E3E8F0'
PRIMARY = '#2D6CDF'
PRIMARY_DARK = '#1F56BC'
PRIMARY_LIGHT = '#E8EEFB'
OK = '#15803D'
ERR = '#DC2626'
WARN = '#D97706'

FONT = 'Microsoft YaHei UI'
LOG_FONT = 'Microsoft YaHei UI'


def resource_path(name: str) -> str:
    """读取打包进 exe 的资源（PyInstaller 临时目录 / 源码目录）。"""
    base = getattr(sys, '_MEIPASS', os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


def move_to_recycle_bin(path: str) -> None:
    """把文件移入 Windows 回收站（不做永久删除）。"""
    if os.name != 'nt':
        raise OSError('当前系统不支持回收站操作，请手动删除该文件')

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [
            ('hwnd', ctypes.c_void_p),
            ('wFunc', ctypes.c_uint),
            ('pFrom', ctypes.c_wchar_p),
            ('pTo', ctypes.c_wchar_p),
            ('fFlags', ctypes.c_ushort),
            ('fAnyOperationsAborted', ctypes.c_int),
            ('hNameMappings', ctypes.c_void_p),
            ('lpszProgressTitle', ctypes.c_wchar_p),
        ]

    FO_DELETE = 3
    flags = 0x0040 | 0x0010 | 0x0004 | 0x0400  # 允许撤销 | 取消确认 | 静默 | 不弹错误界面
    operation = SHFILEOPSTRUCTW()
    operation.wFunc = FO_DELETE
    operation.pFrom = os.path.abspath(path) + '\0'
    operation.fFlags = flags
    result = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(operation))
    if result != 0 or operation.fAnyOperationsAborted:
        raise OSError(f'移入回收站失败（错误码 {result}）')


def apply_styles(root: tk.Tk) -> ttk.Style:
    style = ttk.Style(root)
    try:
        style.theme_use('clam')
    except tk.TclError:
        pass
    style.configure('Primary.TButton', background=PRIMARY, foreground='white',
                    bordercolor=PRIMARY, lightcolor=PRIMARY, darkcolor=PRIMARY,
                    borderwidth=0, focusthickness=0, focuscolor=PRIMARY,
                    padding=(18, 9), font=(FONT, 10, 'bold'), relief='flat')
    style.map('Primary.TButton',
              background=[('disabled', '#A9C0EA'), ('pressed', PRIMARY_DARK), ('active', PRIMARY_DARK)],
              foreground=[('disabled', '#F3F6FB')])
    style.configure('Secondary.TButton', background=PRIMARY_LIGHT, foreground=TEXT,
                    bordercolor=PRIMARY_LIGHT, lightcolor=PRIMARY_LIGHT, darkcolor=PRIMARY_LIGHT,
                    borderwidth=0, focusthickness=0, focuscolor=PRIMARY_LIGHT,
                    padding=(16, 9), font=(FONT, 10), relief='flat')
    style.map('Secondary.TButton',
              background=[('disabled', '#EEF1F6'), ('pressed', '#D2DDF5'), ('active', '#D7E2F7')],
              foreground=[('disabled', '#9AA3B2')])
    style.configure('Link.TButton', background=BG, foreground=MUTED,
                    bordercolor=BG, lightcolor=BG, darkcolor=BG, borderwidth=0,
                    focusthickness=0, focuscolor=BG, padding=(8, 4), font=(FONT, 9),
                    relief='flat')
    style.map('Link.TButton',
              background=[('active', BG), ('pressed', BG)],
              foreground=[('active', PRIMARY), ('pressed', PRIMARY)])
    style.configure('TEntry', fieldbackground='#FBFCFE', bordercolor='#C9D2E0',
                    lightcolor='#C9D2E0', darkcolor='#C9D2E0', padding=6,
                    insertcolor=TEXT)
    style.map('TEntry', bordercolor=[('focus', PRIMARY)], lightcolor=[('focus', PRIMARY)])
    style.configure('TNotebook', background=CARD, borderwidth=0, tabmargins=(0, 0, 0, 0))
    style.configure('TNotebook.Tab', padding=(18, 8), font=(FONT, 10),
                    background='#EEF2F8', foreground=MUTED, borderwidth=0)
    style.map('TNotebook.Tab',
              background=[('selected', CARD), ('active', '#E3EAF6')],
              foreground=[('selected', PRIMARY)])
    style.configure('Vertical.TScrollbar', background='#CBD5E1', troughcolor=CARD,
                    bordercolor=CARD, arrowcolor=MUTED, relief='flat', borderwidth=0)
    return style


class LoginDialog(tk.Toplevel):
    """登录 / 添加账号弹窗：密码、验证码、Token 三种方式。"""

    def __init__(self, parent: tk.Misc, on_success):
        super().__init__(parent)
        self.title('添加账号 · 登录鹰角网络通行证')
        self.configure(bg=BG)
        self.geometry('620x560')
        self.minsize(580, 520)
        self.transient(parent)
        self._on_success = on_success
        self._alive = True
        self._busy = False
        self._code_cooldown = 0
        self._build()
        self.protocol('WM_DELETE_WINDOW', self._close)
        self.bind('<Escape>', lambda _event: self._close())
        self.update_idletasks()
        try:
            x = parent.winfo_rootx() + max((parent.winfo_width() - 620) // 2, 0)
            y = parent.winfo_rooty() + max((parent.winfo_height() - 560) // 2, 0)
            self.geometry(f'+{x}+{y}')
        except tk.TclError:
            pass
        self.after(60, self._grab)

    def _grab(self):
        try:
            self.grab_set()
            self.pwd_phone_entry.focus_set()
        except tk.TclError:
            pass

    # ------------------------------ 构建界面 ------------------------------
    def _build(self):
        head = tk.Frame(self, bg=CARD)
        head.pack(fill='x')
        tk.Label(head, text='登录鹰角网络通行证', font=(FONT, 14, 'bold'), fg=TEXT, bg=CARD)\
            .pack(anchor='w', padx=20, pady=(16, 2))
        tk.Label(head, text='登录成功后只会在本机保存通行证凭证，不会保存你的密码。',
                 font=(FONT, 9), fg=MUTED, bg=CARD).pack(anchor='w', padx=20, pady=(0, 12))

        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill='both', expand=True, padx=20, pady=(12, 0))

        self._build_password_tab()
        self._build_code_tab()
        self._build_token_tab()

        foot = tk.Frame(self, bg=BG)
        foot.pack(fill='x', padx=20, pady=(8, 14))
        self.result_var = tk.StringVar(value='请选择登录方式')
        self.result_label = tk.Label(foot, textvariable=self.result_var, font=(FONT, 9),
                                     fg=MUTED, bg=BG, justify='left', anchor='w',
                                     wraplength=430)
        self.result_label.pack(side='left', fill='x', expand=True)
        ttk.Button(foot, text='关闭', style='Secondary.TButton', command=self._close)\
            .pack(side='right', padx=(10, 0))

    def _entry(self, parent, variable):
        entry = ttk.Entry(parent, textvariable=variable, font=(FONT, 10))
        entry.pack(fill='x', pady=(4, 12), ipady=3)
        return entry

    def _label(self, parent, text, **kwargs):
        opts = dict(font=(FONT, 9), fg=TEXT, bg=CARD)
        opts.update(kwargs)
        return tk.Label(parent, text=text, **opts)

    def _hint(self, parent, text):
        return tk.Label(parent, text=text, font=(FONT, 9), fg=MUTED, bg=CARD,
                        justify='left', wraplength=500)

    def _build_password_tab(self):
        tab = tk.Frame(self.notebook, bg=CARD)
        self.notebook.add(tab, text='密码登录')
        pad = tk.Frame(tab, bg=CARD)
        pad.pack(fill='both', expand=True, padx=20, pady=18)

        self._label(pad, '手机号').pack(anchor='w')
        self.pwd_phone_var = tk.StringVar()
        self.pwd_phone_entry = self._entry(pad, self.pwd_phone_var)
        self._label(pad, '密码').pack(anchor='w')
        self.pwd_password_var = tk.StringVar()
        self.pwd_password_entry = ttk.Entry(pad, textvariable=self.pwd_password_var,
                                            font=(FONT, 10), show='●')
        self.pwd_password_entry.pack(fill='x', pady=(4, 14), ipady=3)

        self.pwd_btn = ttk.Button(pad, text='登录并添加账号', style='Primary.TButton',
                                  command=self._login_password)
        self.pwd_btn.pack(anchor='w', pady=(2, 12))
        self._hint(pad, '推荐方式。若提示人机验证或登录失败，请改用「验证码登录」或「Token 登录」。')\
            .pack(anchor='w')

        self.pwd_phone_entry.bind('<Return>', lambda _e: self.pwd_password_entry.focus_set())
        self.pwd_password_entry.bind('<Return>', lambda _e: self._login_password())

    def _build_code_tab(self):
        tab = tk.Frame(self.notebook, bg=CARD)
        self.notebook.add(tab, text='验证码登录')
        pad = tk.Frame(tab, bg=CARD)
        pad.pack(fill='both', expand=True, padx=20, pady=18)

        self._label(pad, '手机号').pack(anchor='w')
        self.code_phone_var = tk.StringVar()
        self.code_phone_entry = self._entry(pad, self.code_phone_var)

        self._label(pad, '短信验证码').pack(anchor='w')
        row = tk.Frame(pad, bg=CARD)
        row.pack(fill='x', pady=(4, 14))
        self.code_var = tk.StringVar()
        self.code_entry = ttk.Entry(row, textvariable=self.code_var, font=(FONT, 10))
        self.code_entry.pack(side='left', fill='x', expand=True, ipady=3)
        self.send_btn = ttk.Button(row, text='发送验证码', style='Secondary.TButton',
                                   command=self._send_code)
        self.send_btn.pack(side='left', padx=(10, 0))

        self.code_btn = ttk.Button(pad, text='登录并添加账号', style='Primary.TButton',
                                   command=self._login_code)
        self.code_btn.pack(anchor='w', pady=(2, 12))
        self._hint(pad, '验证码会发送到你的手机。若提示需要人机验证或收不到短信，请改用其它登录方式。')\
            .pack(anchor='w')

        self.code_phone_entry.bind('<Return>', lambda _e: self.code_entry.focus_set())
        self.code_entry.bind('<Return>', lambda _e: self._login_code())

    def _build_token_tab(self):
        tab = tk.Frame(self.notebook, bg=CARD)
        self.notebook.add(tab, text='Token 登录')
        pad = tk.Frame(tab, bg=CARD)
        pad.pack(fill='both', expand=True, padx=20, pady=16)

        self._label(pad, '如何获取通行证 Token', font=(FONT, 10, 'bold')).pack(anchor='w', pady=(0, 6))
        self._hint(pad, '1. 用浏览器打开 https://www.skland.com/ 并登录森空岛官网\n'
                        '2. 打开 https://web-api.skland.com/account/info/hg\n'
                        '3. 把页面显示的全部内容复制，粘贴到下面的输入框').pack(anchor='w')
        ttk.Button(pad, text='在浏览器中打开 Token 页面', style='Secondary.TButton',
                   command=lambda: webbrowser.open('https://web-api.skland.com/account/info/hg'))\
            .pack(anchor='w', pady=(10, 8))

        box = tk.Frame(pad, bg=CARD, highlightbackground='#C9D2E0', highlightthickness=1)
        box.pack(fill='both', expand=True)
        self.token_text = tk.Text(box, height=7, wrap='char', font=(FONT, 9), bg='#FBFCFE',
                                  fg=TEXT, bd=0, highlightthickness=0, padx=8, pady=6,
                                  insertbackground=TEXT)
        self.token_text.pack(fill='both', expand=True)

        self.token_btn = ttk.Button(pad, text='验证并添加账号', style='Primary.TButton',
                                    command=self._login_token)
        self.token_btn.pack(anchor='w', pady=(10, 0))

    # ------------------------------ 状态控制 ------------------------------
    def _set_result(self, text: str, color: str = MUTED):
        if not self._alive:
            return
        try:
            self.result_var.set(text)
            self.result_label.configure(fg=color)
        except tk.TclError:
            pass

    def _set_busy(self, busy: bool):
        self._busy = busy
        state = 'disabled' if busy else 'normal'
        for button in (self.pwd_btn, self.code_btn, self.token_btn):
            try:
                button.configure(state=state)
            except tk.TclError:
                pass
        self._update_send_btn()

    def _update_send_btn(self):
        if not self._alive:
            return
        if self._busy or self._code_cooldown > 0:
            state = 'disabled'
        else:
            state = 'normal'
        text = f'重新发送({self._code_cooldown}s)' if self._code_cooldown > 0 else '发送验证码'
        try:
            self.send_btn.configure(state=state, text=text)
        except tk.TclError:
            pass

    def _tick_cooldown(self):
        if not self._alive:
            return
        if self._code_cooldown > 0:
            self._code_cooldown -= 1
            self._update_send_btn()
            try:
                self.after(1000, self._tick_cooldown)
            except tk.TclError:
                pass

    def _run_async(self, busy_text: str, work, on_done):
        if self._busy:
            return
        self._set_busy(True)
        self._set_result(busy_text, MUTED)

        def runner():
            value, error = None, None
            try:
                value = work()
            except Exception as exc:  # noqa: BLE001 - 所有异常都反馈到界面
                error = exc
            # 回调必须回到主线程执行
            try:
                self.after(0, lambda: self._complete(on_done, value, error))
            except (tk.TclError, RuntimeError):
                pass

        threading.Thread(target=runner, daemon=True).start()

    def _complete(self, on_done, value, error):
        if not self._alive:
            return
        self._set_busy(False)
        on_done(value, error)

    # ------------------------------ 登录动作 ------------------------------
    def _login_password(self):
        if self._busy:
            return
        phone = self.pwd_phone_var.get().strip()
        password = self.pwd_password_var.get()
        if not phone or not password:
            self._set_result('请填写手机号和密码。', ERR)
            return

        def work():
            client = SklandClient()
            token = client.login_by_password(phone, password)
            client.get_cred_by_token(token)  # 先验证凭证有效，再保存到本机
            return add_token(token)

        self._run_async('正在登录并验证账号…', work, self._finish_add)

    def _send_code(self):
        if self._busy or self._code_cooldown > 0:
            return
        phone = self.code_phone_var.get().strip()
        if not phone:
            self._set_result('请先填写手机号。', ERR)
            return
        self._set_busy(True)
        self._set_result('正在发送验证码…', MUTED)

        def runner():
            error = None
            try:
                SklandClient().send_phone_code(phone)
            except Exception as exc:  # noqa: BLE001
                error = exc

            def finish():
                if not self._alive:
                    return
                self._set_busy(False)
                if error is not None:
                    self._set_result(str(error) or '发送验证码失败，请稍后重试。', ERR)
                else:
                    self._set_result('验证码已发送，请查看手机短信。', OK)
                    self._code_cooldown = 60
                    self._update_send_btn()
                    self._tick_cooldown()

            try:
                self.after(0, finish)
            except (tk.TclError, RuntimeError):
                pass

        threading.Thread(target=runner, daemon=True).start()

    def _login_code(self):
        if self._busy:
            return
        phone = self.code_phone_var.get().strip()
        code = self.code_var.get().strip()
        if not phone or not code:
            self._set_result('请填写手机号和短信验证码。', ERR)
            return

        def work():
            client = SklandClient()
            token = client.login_by_phone_code(phone, code)
            client.get_cred_by_token(token)
            return add_token(token)

        self._run_async('正在登录并验证账号…', work, self._finish_add)

    def _login_token(self):
        if self._busy:
            return
        raw = self.token_text.get('1.0', 'end').strip()
        token = parse_user_token(raw)
        if not token:
            self._set_result('粘贴的内容里没有找到有效的 Token，请确认复制的是完整页面内容。', ERR)
            return

        def work():
            client = SklandClient()
            client.get_cred_by_token(token)
            return add_token(token)

        self._run_async('正在验证 Token…', work, self._finish_add)

    def _finish_add(self, added, error):
        if error is not None:
            text = str(error).strip() or '操作失败，请稍后重试。'
            self._set_result(text, ERR)
            logger.warning('添加账号失败：%s', text)
            return
        if not added:
            self._set_result('该账号已在本地凭证中，无需重复添加。', MUTED)
            self.after(900, self._close)
            return
        logger.info('已添加一个账号凭证')
        self._set_result('登录成功，账号已添加。', OK)
        try:
            self._on_success()
        except Exception:  # noqa: BLE001 - 主窗口回调失败不影响关闭弹窗
            logger.debug('on_success 回调异常', exc_info=True)
        self.after(600, self._close)

    def _close(self):
        if not self._alive:
            return
        self._alive = False
        try:
            self.grab_release()
        except tk.TclError:
            pass
        try:
            self.destroy()
        except tk.TclError:
            pass


class SklandApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.busy = False
        self._alive = True
        self._dialog = None
        self._logo = None
        self._setup_root()
        apply_styles(root)
        self._build_ui()
        self.root.protocol('WM_DELETE_WINDOW', self._on_close)
        self._refresh_accounts()
        self._welcome()
        self.root.after(450, self._auto_start)

    # ------------------------------ 窗口与样式 ------------------------------
    def _setup_root(self):
        self.root.title(f'森空岛签到助手 v{VERSION}')
        self.root.configure(bg=BG)
        try:
            self.root.iconbitmap(resource_path('icon.ico'))
        except Exception:  # noqa: BLE001 - 图标缺失不影响使用
            pass
        width, height = 780, 640
        try:
            x = max((self.root.winfo_screenwidth() - width) // 2, 0)
            y = max((self.root.winfo_screenheight() - height) // 3, 0)
            self.root.geometry(f'{width}x{height}+{x}+{y}')
            self.root.minsize(680, 560)
        except tk.TclError:
            self.root.geometry(f'{width}x{height}')

    def _build_ui(self):
        # 顶部标题栏
        header = tk.Frame(self.root, bg=CARD)
        header.pack(fill='x')
        inner = tk.Frame(header, bg=CARD)
        inner.pack(fill='x', padx=22, pady=14)
        try:
            self._logo = tk.PhotoImage(file=resource_path('icon.png'))
            tk.Label(inner, image=self._logo, bg=CARD).pack(side='left', padx=(0, 12))
        except Exception:  # noqa: BLE001
            pass
        title_box = tk.Frame(inner, bg=CARD)
        title_box.pack(side='left')
        tk.Label(title_box, text='森空岛签到助手', font=(FONT, 16, 'bold'), fg=TEXT, bg=CARD)\
            .pack(anchor='w')
        tk.Label(title_box, text='明日方舟 · 明日方舟：终末地  每日签到', font=(FONT, 9),
                 fg=MUTED, bg=CARD).pack(anchor='w')
        tk.Label(inner, text=f'v{VERSION}', font=(FONT, 9), fg=FAINT, bg=CARD)\
            .pack(side='right', anchor='n', pady=(4, 0))
        tk.Frame(self.root, bg=BORDER, height=1).pack(fill='x')

        # 主体
        body = tk.Frame(self.root, bg=BG)
        body.pack(fill='both', expand=True, padx=22, pady=(16, 10))

        # 状态卡片
        card = tk.Frame(body, bg=CARD, highlightbackground=BORDER, highlightthickness=1, bd=0)
        card.pack(fill='x')
        card_inner = tk.Frame(card, bg=CARD)
        card_inner.pack(fill='x', padx=18, pady=14)

        left = tk.Frame(card_inner, bg=CARD)
        left.pack(side='left', fill='x', expand=True)
        row = tk.Frame(left, bg=CARD)
        row.pack(anchor='w')
        self._dot = tk.Canvas(row, width=12, height=12, bg=CARD, highlightthickness=0)
        self._dot.pack(side='left', padx=(0, 8))
        self._dot_id = self._dot.create_oval(1, 1, 11, 11, fill=PRIMARY, outline='')
        self.status_var = tk.StringVar(value='准备就绪')
        tk.Label(row, textvariable=self.status_var, font=(FONT, 11, 'bold'), fg=TEXT, bg=CARD)\
            .pack(side='left')
        self.account_var = tk.StringVar(value='')
        tk.Label(left, textvariable=self.account_var, font=(FONT, 9), fg=MUTED, bg=CARD)\
            .pack(anchor='w', pady=(8, 0))

        right = tk.Frame(card_inner, bg=CARD)
        right.pack(side='right', anchor='center')
        self.btn_add = ttk.Button(right, text='添加账号', style='Secondary.TButton',
                                  command=self.open_login)
        self.btn_add.pack(side='left', padx=(0, 8))
        self.btn_sign = ttk.Button(right, text='立即签到', style='Primary.TButton',
                                   command=self.start_sign)
        self.btn_sign.pack(side='left')

        # 日志标题
        log_head = tk.Frame(body, bg=BG)
        log_head.pack(fill='x', pady=(14, 6))
        tk.Label(log_head, text='运行日志', font=(FONT, 10, 'bold'), fg=TEXT, bg=BG)\
            .pack(side='left')
        tk.Label(log_head, text='日志仅保存在本机', font=(FONT, 9), fg=FAINT, bg=BG)\
            .pack(side='right')

        # 日志框
        log_frame = tk.Frame(body, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        log_frame.pack(fill='both', expand=True)
        self.text = tk.Text(log_frame, wrap='word', font=(LOG_FONT, 9), bg=CARD, fg=TEXT,
                            bd=0, highlightthickness=0, padx=12, pady=10, spacing1=1,
                            spacing3=3, cursor='arrow', relief='flat')
        scrollbar = ttk.Scrollbar(log_frame, orient='vertical', command=self.text.yview)
        self.text.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side='right', fill='y')
        self.text.pack(side='left', fill='both', expand=True)
        self.text.tag_configure('info', foreground=TEXT)
        self.text.tag_configure('head', foreground=PRIMARY, font=(LOG_FONT, 9, 'bold'),
                                spacing1=6)
        self.text.tag_configure('ok', foreground=OK)
        self.text.tag_configure('err', foreground=ERR)
        self.text.tag_configure('muted', foreground=MUTED)
        self.text.configure(state='disabled')

        # 底部
        footer = tk.Frame(self.root, bg=BG)
        footer.pack(fill='x', padx=22, pady=(0, 12))
        tk.Label(footer, text='凭证仅保存在本机程序目录，请勿把 TOKEN.txt 分享给他人',
                 font=(FONT, 8), fg=FAINT, bg=BG).pack(side='left')
        ttk.Button(footer, text='清除账号', style='Link.TButton', command=self.clear_accounts)\
            .pack(side='right')
        ttk.Button(footer, text='打开目录', style='Link.TButton', command=self.open_app_dir)\
            .pack(side='right', padx=(0, 4))

    # ------------------------------ 日志与状态 ------------------------------
    def ui_log(self, text: str, tag: str = 'info'):
        if not self._alive:
            return
        stamp = time.strftime('%H:%M:%S')

        def insert():
            if not self._alive:
                return
            try:
                self.text.configure(state='normal')
                self.text.insert('end', f'[{stamp}] {text}\n', tag)
                self.text.see('end')
                self.text.configure(state='disabled')
            except tk.TclError:
                pass

        try:
            self.root.after(0, insert)
        except (tk.TclError, RuntimeError):
            pass

    def _progress(self, line: str, kind: str = 'info'):
        self.ui_log(line, kind)

    def _set_status(self, text: str, color: str = PRIMARY):
        if not self._alive:
            return
        try:
            self.status_var.set(text)
            self._dot.itemconfigure(self._dot_id, fill=color)
        except tk.TclError:
            pass

    def _set_buttons(self, enabled: bool):
        state = 'normal' if enabled else 'disabled'
        for button in (self.btn_add, self.btn_sign):
            try:
                button.configure(state=state)
            except tk.TclError:
                pass

    def _refresh_accounts(self):
        try:
            source = token_source()
            if source == 'env':
                text = f'账号来源：环境变量 TOKEN（{len(env_tokens())} 个账号，优先于本地凭证）'
            elif source == 'file':
                text = f'已保存 {len(load_tokens())} 个账号凭证'
            else:
                text = '尚未添加账号'
        except Exception as exc:  # noqa: BLE001
            text = f'读取账号信息失败：{exc}'
        try:
            self.account_var.set(text)
        except tk.TclError:
            pass

    def _welcome(self):
        self.ui_log(f'森空岛签到助手 v{VERSION} 已启动。', 'head')
        source = token_source()
        if source == 'none':
            self.ui_log('还没有账号：点击右上角「添加账号」，登录鹰角网络通行证。', 'muted')
            self.ui_log('提示：添加账号后会自动读取本机凭证，以后打开即可一键签到。', 'muted')
        elif source == 'env':
            self.ui_log(f'检测到环境变量 TOKEN，共 {len(env_tokens())} 个账号（优先使用）。', 'info')
        else:
            self.ui_log(f'已读取 {len(load_tokens())} 个账号凭证。', 'info')

    # ------------------------------ 动作 ------------------------------
    def _auto_start(self):
        if not self._alive or self.busy:
            return
        try:
            tokens = get_tokens()
        except Exception as exc:  # noqa: BLE001
            self.ui_log(f'读取账号凭证失败：{exc}', 'err')
            self._set_status('读取账号失败，请查看日志', ERR)
            return
        if tokens:
            self.start_sign()

    def open_login(self):
        if self._dialog is not None:
            try:
                if self._dialog.winfo_exists():
                    self._dialog.lift()
                    self._dialog.focus_force()
                    return
            except tk.TclError:
                pass
        self._dialog = LoginDialog(self.root, on_success=self._on_login_success)

    def _on_login_success(self):
        self._refresh_accounts()
        self.ui_log('账号已添加，凭证已保存到本机。', 'ok')
        self._set_status('账号已添加，点击「立即签到」开始签到', OK)

    def start_sign(self):
        if self.busy or not self._alive:
            return
        try:
            tokens = get_tokens()
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror('森空岛签到助手', f'读取账号凭证失败：\n{exc}', parent=self.root)
            return
        if not tokens:
            messagebox.showinfo('还没有账号',
                                '请先点击「添加账号」，登录鹰角网络通行证。\n'
                                '也可以把凭证保存为程序目录下的 TOKEN.txt 后再试。',
                                parent=self.root)
            return
        self.busy = True
        self._set_buttons(False)
        self._set_status('正在签到，请稍候…', PRIMARY)
        self.ui_log(f'开始签到，共 {len(tokens)} 个账号', 'head')

        def worker():
            report = None
            try:
                report = run_sign_in(tokens, client=SklandClient(), progress=self._progress)
                try:
                    skland_push.push_all(report.lines)
                except Exception:  # noqa: BLE001 - 推送不影响签到结果
                    logger.debug('推送流程异常', exc_info=True)
            except Exception as exc:  # noqa: BLE001
                logger.exception('签到流程异常')
                self.ui_log(f'签到过程发生异常：{type(exc).__name__}: {exc}', 'err')
            try:
                self.root.after(0, lambda: self._finish_sign(report))
            except (tk.TclError, RuntimeError):
                pass

        threading.Thread(target=worker, daemon=True).start()

    def _finish_sign(self, report):
        if not self._alive:
            return
        self.busy = False
        self._set_buttons(True)
        if report is None:
            self._set_status('签到出错，请查看日志', ERR)
            return
        summary = report.summary_text()
        self.ui_log(summary, 'ok' if report.ok else 'err')
        self._set_status(summary, OK if report.ok else ERR)

    def open_app_dir(self):
        path = get_app_dir()
        try:
            if os.name == 'nt':
                os.startfile(path)  # type: ignore[attr-defined]
            else:
                webbrowser.open(path)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror('森空岛签到助手', f'无法打开目录：\n{path}\n{exc}', parent=self.root)

    def clear_accounts(self):
        try:
            source = token_source()
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror('森空岛签到助手', f'读取账号信息失败：\n{exc}', parent=self.root)
            return
        if source == 'env':
            messagebox.showinfo(
                '账号来自环境变量',
                '当前账号来自环境变量 TOKEN，本程序不会修改它。\n如需更换，请在系统环境变量中修改后重新打开程序。',
                parent=self.root)
            return
        path = token_file_path()
        if source != 'file' or not os.path.exists(path):
            messagebox.showinfo('没有可清除的账号', '当前没有保存的账号凭证。', parent=self.root)
            return
        if not messagebox.askyesno(
                '清除账号',
                '确定清除本机保存的全部账号凭证吗？\n'
                '（TOKEN.txt 会被移入回收站，不会注销或影响你的鹰角账号）',
                parent=self.root):
            return
        try:
            move_to_recycle_bin(path)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror('清除失败', str(exc), parent=self.root)
            return
        self._refresh_accounts()
        self.ui_log('已清除本机保存的账号凭证（TOKEN.txt 已移入回收站）。', 'info')
        self._set_status('已清除账号，准备就绪', PRIMARY)

    def _on_close(self):
        if self.busy:
            if not messagebox.askokcancel('退出', '正在签到，确定退出吗？\n退出后本次签到会中断。',
                                          parent=self.root):
                return
        self._alive = False
        try:
            self.root.destroy()
        except tk.TclError:
            pass


def main() -> int:
    setup_logging(get_app_dir(), console=False)
    root = tk.Tk()
    SklandApp(root)
    root.mainloop()
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception:  # noqa: BLE001 - windowed 模式没有控制台，用弹窗给出最后的错误信息
        import traceback
        detail = traceback.format_exc()
        try:
            logging.getLogger('skland').error('启动失败\n%s', detail)
        except Exception:
            pass
        try:
            fallback = tk.Tk()
            fallback.withdraw()
            messagebox.showerror('森空岛签到助手', '程序启动失败：\n\n' + detail[-900:])
            fallback.destroy()
        except Exception:
            pass
        sys.exit(1)
