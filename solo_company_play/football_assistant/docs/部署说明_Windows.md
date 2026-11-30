# Windows 常驻部署说明（T10 / F6）

> 前提：数据落在 Windows 机器上（家用/队里共用电脑），开机自启、日常无人值守。
> macOS 上开发无法实测 Windows 步骤，本文按标准流程编写；首次部署时逐条核对即可。

## 0. 目录约定

| 内容 | 路径（可用环境变量覆盖） |
|---|---|
| 代码 | `C:\apps\football_assistant` |
| 数据库 | `<项目>\data\football.db`（`FOOTBALL_DB_PATH`） |
| 备份 | `<项目>\data\backups\`（`FOOTBALL_BACKUP_DIR`） |
| 云同步副本 | `<项目>\data\cloud\`（`FOOTBALL_CLOUD_DIR`） |
| CSV 导出 | `<项目>\exports\`（`FOOTBALL_EXPORT_DIR`） |

## 1. 安装基础环境

1. 安装 [uv](https://docs.astral.sh/uv/)（PowerShell）：
   ```powershell
   powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
   ```
2. 把项目同步到 `C:\apps\football_assistant`（git clone 或直接拷贝）。
3. 在项目目录初始化并构建前端（若拷贝时未带 `web/dist`）：
   ```powershell
   cd C:\apps\football_assistant\web
   npm install
   npm run build
   ```
4. 配置密钥：复制 `.env.example` 为 `.env`，填入 `DEEPSEEK_API_KEY`。

## 2. 手动验证一次

```powershell
cd C:\apps\football_assistant
uv run uvicorn app.main:app --host 127.0.0.1 --port 8900
```

浏览器打开 `http://127.0.0.1:8900`，能录入/查询即通过。Ctrl+C 停止。

## 3. NSSM 注册为 Windows 服务（开机自启 + 崩溃自动拉起）

[NSSM](https://nssm.cc/download)（Non-Sucking Service Manager）是 Windows 常驻的标准做法。
下载后把 `nssm.exe` 放到 `C:\apps\nssm\`，管理员 PowerShell 执行：

```powershell
# uv 的绝对路径：uv run 会解析到 .venv，但服务里用 venv 内 uvicorn 更稳
cd C:\apps\football_assistant
uv sync                                # 确保 .venv 已就绪
$uvicorn = ".\.venv\Scripts\uvicorn.exe"

C:\apps\nssm\nssm.exe install FootballAssistant $uvicorn "app.main:app --host 127.0.0.1 --port 8900"
# 工作目录必须设为项目根（.env 和 data/ 都是相对它定位的）
C:\apps\nssm\nssm.exe set FootballAssistant AppDirectory C:\apps\football_assistant
# 崩溃自动重启
C:\apps\nssm\nssm.exe set FootballAssistant AppExit Default
C:\apps\nssm\nssm.exe set FootballAssistant AppRestartDelay 5000

C:\apps\nssm\nssm.exe start FootballAssistant
```

常用管理命令：

```powershell
C:\apps\nssm\nssm.exe status FootballAssistant     # 查看状态
C:\apps\nssm\nssm.exe restart FootballAssistant    # 重启（改代码/重建前端后）
C:\apps\nssm\nssm.exe stop FootballAssistant       # 停止
C:\apps\nssm\nssm.exe remove FootballAssistant confirm   # 卸载服务
```

> 注意：uvicorn.exe 参数走命令行拼接，若 NSSM 版本对参数解析有差异，可改用包一层
> `start.bat`（内容 `cd /d C:\apps\football_assistant && .venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8900`），
> `nssm install FootballAssistant C:\apps\football_assistant\start.bat`。

## 4. 计划任务：每日自动备份（F6）

备份逻辑已内置在 `/api/backup` 端点（sqlite backup API 快照 → `data/backups/`，保留 30 份，
有云盘目录则同步一份到 `data/cloud/`）。每天定时触发一次即可：

管理员 PowerShell：

```powershell
$Action  = New-ScheduledTaskAction -Execute "powershell.exe" `
  -Argument "-NoProfile -Command `"Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8900/api/backup`""
$Trigger = New-ScheduledTaskTrigger -Daily -At 03:00
Register-ScheduledTask -TaskName "FootballDailyBackup" -Action $Action -Trigger $Trigger `
  -Description "足球队助手每日数据库备份"
```

手动验证：`Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8900/api/backup`
返回 `{backup_file, cloud_copied, pruned}` 即成功。

### 云盘同步（可选）

把坚果云/OneDrive/百度网盘同步目录设为 `FOOTBALL_CLOUD_DIR`（.env 里配置），
备份端点会自动往里拷一份，云盘客户端负责上传。若不配置则只留本地备份。

## 5. 局域网访问（队里其他人录入）

默认只监听 `127.0.0.1`（仅本机）。要让局域网访问：

1. NSSM 服务参数把 `--host` 改为 `0.0.0.0`；
2. 防火墙放行：
   ```powershell
   New-NetFirewallRule -DisplayName "FootballAssistant 8900" -Direction Inbound `
     -Protocol TCP -LocalPort 8900 -Action Allow
   ```
3. 其他人访问 `http://<这台机器的局域网IP>:8900`。

> 安全提醒：本应用无登录鉴权，局域网开放意味着同网段任何人可写数据。
> 家庭/队内可信网络可接受；不可信网络请保持 127.0.0.1。

## 6. 数据迁移（换电脑/重装）

只需搬两个东西：
- `data\` 目录（数据库 + 备份）
- `.env`（密钥）

新机器装好环境后把 `data\` 放回原位即无缝继续。

## 7. 常见问题

| 现象 | 处理 |
|---|---|
| 服务起不来 | `C:\apps\nssm\nssm.exe dump FootballAssistant` 看配置；先手动跑第 2 步确认 uvicorn 本身正常 |
| 页面 404 / 白屏 | `web\dist` 没构建，回第 1 步 `npm run build` 后重启服务 |
| NL 查询/录入解析报 502 | `.env` 里 `DEEPSEEK_API_KEY` 没配或失效 |
| 备份任务没跑 | 任务计划程序里查上次运行结果；确认服务在 8900 端口存活 |
