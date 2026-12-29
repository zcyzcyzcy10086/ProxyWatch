# ProxyWatch · Windows 代理监测

> **Windows 10/11 x64 免安装测试版 `v0.2.1-beta.1`**
>
> [下载 Windows 版 ZIP](https://github.com/zcyzcyzcy10086/ProxyWatch/releases/download/v0.2.1-beta.1/ProxyWatch-v0.2.1-beta.1-windows-x64.zip) · [更新说明与校验文件](https://github.com/zcyzcyzcy10086/ProxyWatch/releases/tag/v0.2.1-beta.1) · [所有版本](https://github.com/zcyzcyzcy10086/ProxyWatch/releases)

轻量托盘工具，适合用本机 HTTP 或混合端口的订阅用户。v0.2.1-beta.1 支持 Windows 10/11 x64。默认只读，不接管网络，不读取订阅链接，只有手动确认路径迁移才会修改已有防火墙规则，也不负责导入订阅或切换节点。

## 开始使用

1. 从 Releases 下载 Windows x64 ZIP，解压整个文件夹。保留 _internal 子目录，双击 ProxyWatch.exe。测试版未签名，可对照同名 .sha256 文件校验 ZIP。
2. 在系统托盘悬停查看概览，点击打开详情、日志或立即检查。右键退出。默认不自启，需要自启可在 shell:startup 放置快捷方式。
3. 自动识别 Windows 手动代理中的 localhost 或 127.0.0.1，优先 HTTPS 项，无法识别时检查 7890。右键“端口设置”可指定 HTTP/混合端口，填 0 恢复自动。纯 TUN、PAC、远程代理、SOCKS 专用端口不在首版完整支持范围，系统代理关闭不一定是故障。
4. 需要出口检查时，右键开启并确认。核对当前 IP 可信后点“固定当前出口 IP”。更换线路前可取消固定。此功能仅比较地址，不阻止流量。

## v0.2.1-beta.1 更新

- 路径修复直接加载 Windows 自带的签名和防火墙模块，避免从 PowerShell 7 启动时误用模块。
- 手动复检显示进度与结果，取消修复或没有旧规则可迁移时，面板会直接提示。
- 出口探测单站超时从 5 秒放宽到 8 秒。主站失败时尝试备用站，监测日志中可查看并复制各站的错误和耗时。

## 更新后修复应用路径

右键托盘图标，选择“检查并修复应用路径”。检测到可迁移规则时，概览和告警页也提供按钮。扫描不需要管理员权限。核对应用、规则名和目标程序后确认，Windows 会请求管理员授权。使用同一个 Windows 账号完成授权。

- 识别 Claude、Codex、Muse 的指定 x64 WindowsApps 安装包和 Antigravity 的用户级及系统级标准安装目录。支持已知辅助程序与两种语言服务器文件名。商店版 Muse 按包身份、签名类型及目录核验，其他应用还核对程序文件签名。
- 仅迁移本地已有、启用的出站阻止规则。原连接可能受影响。不会创建缺失规则、迁移允许规则、处理自定义目录或替换未知文件。旧进程仍在运行时先完成应用更新。没有可迁移项不代表已受防火墙保护。
- 确认前后重新核对计划，旧路径备份在 %LOCALAPPDATA%\ProxyWatch\Backups。更新后核对活动与持久规则，失败时尝试恢复。独立进程等待 120 秒，超时未确认会尝试回滚。断电、关机或进程被强制终止时无法保证恢复。
- 路径审计约每五分钟运行，手动检查会重新扫描。需要 Windows PowerShell、防火墙模块和本地脚本运行许可。若系统阻止未签名脚本，请按所在组织要求处理，保持安全策略不变。

## 如何理解提醒

- 大约每 5 秒采样。所选端口绑定非回环地址时提醒，涵盖 TCP 和 UDP。防火墙、路由和 NAT 会影响实际可达性。工具不从外网扫描端口，不检查其他管理端口。
- 每 5 分钟读取 Windows 域、专用、公用防火墙配置文件开关，含当前未使用的配置。不判断各条放行规则。立即检查会重新采样，检查耗时可能延长间隔。
- 按常见进程名识别 Claude、Codex、Antigravity、Muse、Claude Code。按端口和虚拟网卡名称推断路径，语言服务器可能被其他软件复用。公网 TCP 走未识别的接口会提示疑似直连。UDP 只统计端点。短连接、子进程、同名应用、内网目的地址和其他虚拟网卡可能漏报或误报。
- 出口检测默认关闭。开启后约每分钟及手动检查时，调用系统 curl 通过所选本地代理请求 https://api.ipify.org 。主站失败后，备用站为 https://www.cloudflare.com/cdn-cgi/trace 。服务方会看到该请求的公网 IP。程序不会在失败后主动改用直连，但代理自身规则可能让探测请求直连。结果只代表探测请求。系统通知可能受勿扰模式影响。

## 本地数据与卸载

%LOCALAPPDATA%\ProxyWatch 保存设置、可选的固定 IP 和轮换的事件日志。退出后可删除解压目录和该数据目录。如自行添加过自启，请移除对应快捷方式。日常监测无需管理员权限。

## 本地构建

Windows PowerShell，Python 3.14 x64（含 tkinter），在源码目录执行

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\build.ps1
```

构建脚本运行单元测试、打包和只读冒烟测试，并产生 ZIP 与 SHA-256。冒烟测试要求可读取 Windows 防火墙。
