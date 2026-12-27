# 森空岛签到助手（SklandSign）

面向 Windows 的森空岛每日自动签到工具：图形界面版 + 命令行版，支持 **明日方舟** 与 **明日方舟：终末地**，支持多账号、多角色，可选 Server酱³ / PushPlus / QMSG 酱推送。

> 第三方开源工具，与鹰角网络 / 森空岛官方无关。协议实现沿用上游开源项目 skyland-auto-sign（MIT，Copyright (c) 2023 xxyz30），详见 [LICENSE](LICENSE) 与「致谢」。

## 功能

- 图形界面：添加账号（密码 / 短信验证码 / Token 三种登录方式）、立即签到、清除账号、打开程序目录，深色/浅色系统主题自适应，日志实时显示。
- 命令行：`森空岛命令行签到.exe`，适合 Windows 任务计划程序、启动器等自动化场景，支持 `--no-push`、`--version`。
- 登录凭证只保存在本机程序目录的 `TOKEN.txt`（或环境变量 `TOKEN`），不保存密码；日志不记录凭证。

## 下载与运行

到 [Releases](../../releases/latest) 下载 `SklandSign-v1.0.0-win64.7z`（用 7-Zip 或支持 `.7z` 的解压软件解压），解压到任意普通目录后双击 `森空岛签到助手.exe`（命令行版为 `森空岛命令行签到.exe`）。发布包内不含任何账号或推送密钥，首次使用请在界面里添加自己的账号。
- 自动签到账号下所有已绑定的明日方舟 / 终末地角色；今日已签到的角色会自动跳过。
- 可选推送：Server酱³、PushPlus、QMSG 酱（`config.ini` 或同名环境变量，默认关闭）。

## 发布包目录

```
SklandSign\
├─ 森空岛签到助手.exe        图形界面版（双击打开）
├─ 森空岛命令行签到.exe      命令行版
├─ config.ini                可选推送配置（默认全部为空）
├─ 使用说明.txt              面向使用者的说明（推荐先看这个）
├─ README.md                 本文件
├─ LICENSE                   MIT 许可证（含上游版权声明）
└─ source\                   完整源代码、测试、构建脚本
   ├─ skland_core.py         核心：设备标识、登录、账号绑定、签到、凭证与日志
   ├─ skland_gui.py          tkinter 图形界面
   ├─ skland_cli.py          命令行入口
   ├─ skland_push.py         推送模块（Server酱³ / PushPlus / QMSG 酱）
   ├─ SecuritySm.py          设备标识签名（上游协议实现）
   ├─ config.ini / icon.* / requirements.txt
   ├─ tests\test_core.py     本地模拟服务测试（不访问真实接口）
   ├─ tools\make_icon.py     生成图标
   └─ build.ps1              PyInstaller 一键打包脚本
```

> **关于 GitHub 仓库**：本仓库根目录即上表 `source\` 目录内的全部内容（少一层 `source` 文件夹）；发布包由根目录的源码 + 两个已构建的 EXE + 说明与许可构成。

## 运行环境

- 仅支持 Windows 10 / 11 x64（发布包已用 PyInstaller 打包，无需安装 Python）。
- 使用需联网，可直连鹰角官方接口（`*.hypergryph.com`、`fp-it.portal101.cn` 等）。

## 从源码运行

要求 Python 3.10 及以上（自带 tkinter）。

```powershell
cd source
python -m pip install -r requirements.txt
python skland_gui.py            # 图形界面
python skland_cli.py --version  # 命令行：显示版本
python skland_cli.py --run      # 命令行：执行签到
```

运行测试（全部使用本地模拟服务，不需要真实账号，也不会联网签到）：

```powershell
python -m unittest discover -s tests -v
```

## 构建发布包

```powershell
cd source
python -m pip install -r requirements.txt pyinstaller
powershell -ExecutionPolicy Bypass -File build.ps1
powershell -ExecutionPolicy Bypass -File build.ps1 -Python "C:\Python313\python.exe" -NoTests
```

脚本会先跑单元测试，再用 PyInstaller 生成两个单文件 exe，并在 `source` 同级生成 `release\SklandSign\` 发布目录（含说明文件与 `source` 源码副本）。构建产物较大（约 10–20 MB / 个），属于 PyInstaller 单文件的正常体积。

## 配置与数据位置

| 内容 | 位置 | 说明 |
| --- | --- | --- |
| 登录凭证 | `<程序目录>\TOKEN.txt` | 每行一个通行证 Token；`TOKEN` 环境变量优先（逗号分隔可多账号）；`SKLAND_DATA_DIR` 可覆盖数据目录（开发调试用） |
| 日志 | `<程序目录>\logs\YYYY-MM-DD.log` | 不包含 Token、cred 或密码 |
| 推送配置 | `<程序目录>\config.ini` 的 `[PUSH]` 段 | 字段：`SC3_SENDKEY`、`SC3_UID`、`PUSHPLUS_TOKEN`、`TOPIC`、`QMSG_TOKEN`、`QQ`、`BOT`；同名环境变量优先；全部为空则不推送 |

机密信息不要写进仓库或发布包：`TOKEN.txt`、`config.ini` 里的真实推送密钥、`logs\` 都属于运行期数据。

## 安全说明

- 密码仅用于发起登录请求换取凭证，不落盘、不进日志；图形界面密码框以掩码显示。
- 图形界面「清除账号」会把 `TOKEN.txt` 移入回收站，可恢复。
- 网络请求均带超时；推送失败不影响签到结果；异常信息避免输出完整凭证。
- 命令行退出码：`0` 全部成功或已签到；`1` 存在失败项；`2` 无可用凭证。

## 免责声明

本项目仅供学习交流与个人账号的日常签到使用，与鹰角网络 / 森空岛官方无关，也未获其授权或认可。请遵守平台用户协议与使用规则；因使用本工具产生的一切后果由使用者自行承担。

本项目涉及的名称、商标、图标、界面截图等知识产权归各自权利人所有。**如有侵权，请及时通过 GitHub Issues 联系，我们将在核实后第一时间处理或删除相关内容。**

如在使用中遇到 Bug 或有改进建议，欢迎通过 [GitHub Issues](https://github.com/whale9264/SklandSign/issues) 提交反馈。

## 致谢与许可

- 协议实现与设备标识逻辑源自开源项目 **skyland-auto-sign**，作者 xxyz30，MIT License。
- 本项目以 MIT License 发布，完整许可证与上游版权声明见 [LICENSE](LICENSE)。
