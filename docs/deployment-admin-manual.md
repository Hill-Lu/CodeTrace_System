# CodeTrace 部署方案与管理员手册

- **适用代码仓库**：[`Hill-Lu/CodeTrace_System`](https://github.com/Hill-Lu/CodeTrace_System)（`https://github.com/Hill-Lu/CodeTrace_System.git`）
- **基线版本（`main`）**：`v2.0.1`（在 `50cfc70` 性能安全加固与 `7d0d0d9` 版本号升级基础上完善测试集、文档与 CI）
- **软件版本 / 协议**：`VERSION = 2.0.1` ｜ `SCHEMA_VERSION = 1` ｜ `UPDATER_PROTOCOL = 1`

> **与原参考文档的关键核对更新**：
> 1. **GitHub 版本已演进**：相比原参考文档的 `c85bb31`（2.0.0），仓库在 `50cfc70` 新增了 SQLite WAL 模式、Windows DPAPI 模型密钥加密存储、批量检索与并发评估优化等特性，并在 `7d0d0d9` 起升级至 `2.0.1`。
> 2. **源码默认更新域名**：[`app/updates/release.py`](https://github.com/Hill-Lu/CodeTrace_System/blob/main/app/updates/release.py) 中默认配置为 `UPDATE_ORIGIN = "https://updates.uniquelu.cn"`，[`main.py`](https://github.com/Hill-Lu/CodeTrace_System/blob/main/main.py#L204-L206) 「帮助 → 关于」也展示了该域名；若更换为自定义域名且需启用在线更新，必须同步修改源码再打包发布。
> 3. **客户端更新强制禁止重定向**：[`app/updates/update_core.py`](https://github.com/Hill-Lu/CodeTrace_System/blob/main/app/updates/update_core.py#L44-L61) 使用 `NoRedirect`，在线更新站点对 `https://<域名>/stable.json` 和 `/releases/...` 必须直接返回 `200 OK`，不得发生 `301/302` 跳转。
> 4. **密钥存储说明**：[`app/storage/secret_store.py`](https://github.com/Hill-Lu/CodeTrace_System/blob/main/app/storage/secret_store.py) 已启用 Windows DPAPI 加密保存 API Key（前缀 `dpapi:v1:`），但 [`ui/settings_dialog.py`](https://github.com/Hill-Lu/CodeTrace_System/blob/main/ui/settings_dialog.py#L109) 界面提示文案仍写有旧描述“（未加密）”，下文运维部分已按实际代码行为给出说明与跨机迁移注意事项。

---

## 一、系统部署架构与总体流程

### 1.1 部署架构说明

CodeTrace 采用**“纯 Windows x64 桌面客户端 + 静态 HTTPS 分发/更新站 + 外部大模型 API”**的轻量化部署架构：

- **构建发布机（Windows x64）**：从 GitHub 拉取源码，使用锁定的 Python 3.13.12 环境、PyInstaller 与 Inno Setup 编译桌面程序与安装包；正式发布时在本地离线使用 Ed25519 私钥生成不可变静态发布目录与签名清单。
- **Linux 分发服务器**：仅作为**纯静态 HTTPS 文件服务器**（Nginx / 宝塔），对外提供完整安装包与在线更新所需的 `stable.json` 和 `releases/<VERSION>/` 文件，**无需运行后端业务进程或服务端数据库**。
- **终端用户电脑（Windows 10/11 x64）**：下载安装包即可安装，**无需安装 Python，也无需系统管理员权限**（每用户安装至 `%LOCALAPPDATA%\Programs\CodeTrace_System`）。源码解析、SQLite 存储与 FAISS 向量检索均在本地完成；仅在执行代码向量化与 AI 问答时由客户端直连配置的 OpenAI 兼容 API（Chat 与 Embedding 服务）。

### 1.2 核心准备项清单

| 准备项 | 详细要求（对应仓库代码约束） |
| --- | --- |
| **构建机（Windows）** | 64 位 Windows（`AMD64/x86_64`，[`tools/build_windows.py`](https://github.com/Hill-Lu/CodeTrace_System/blob/main/tools/build_windows.py#L35-L38) 硬校验）；已安装 Git、PowerShell、**CPython 3.13.12（64 位，精确到小版本）**、**Inno Setup 6.5.0+**（记下 `ISCC.exe` 路径）；可访问 GitHub 与 PyPI 源。 |
| **本地工作目录** | 本文以 `E:\CodeTraceDeploy` 为例（如无 E 盘可改为 `C:\CodeTraceDeploy` 并同步替换后续命令）。正式发布另需一个**独立离线密钥目录**（如 `E:\CodeTraceKeys`，切勿置于源码目录内）。 |
| **Linux 服务器** | 具备公网 IPv4 的 Linux 服务器（SSH 路线以 Ubuntu 24.04 LTS 为例），预留充足磁盘空间存放当前与历史不可变版本文件。 |
| **域名与 HTTPS** | 可管理 DNS 的子域名（源码默认 `updates.uniquelu.cn`；下文示例以 `updates.example.com` 表示，请替换为实际域名）。添加 A 记录指向服务器公网 IPv4；云安全组与系统防火墙放行 **TCP 80、443**。 |
| **管理权限** | 宝塔路线需可管理站点的宝塔账号；命令行路线需 SSH 账号及 `sudo` 权限，并确认实际 SSH 端口可达。 |
| **客户端运行要求** | Windows 10 或 Windows 11（64 位，[`packaging/CodeTrace_System.iss`](https://github.com/Hill-Lu/CodeTrace_System/blob/main/packaging/CodeTrace_System.iss#L14-L16) 要求 `MinVersion=10.0`、`x64compatible`）；如需代码问答，需提前准备 OpenAI 兼容的 Chat API 与阿里云百炼 `text-embedding-v4` Embedding API 凭据。 |

### 1.3 三个关键目录与两种发布路线

- **本地目录约定**：
  1. 准备目录：`E:\CodeTraceDeploy`（拉取源码前所在目录）
  2. 源码目录：`E:\CodeTraceDeploy\CodeTrace_System`（构建、冒烟测试、生成发布清单目录）
  3. 产物目录：`E:\CodeTraceDeploy\CodeTrace_System\release-output`（安装包 `CodeTrace_System-2.0.1-Setup.exe` 与组装目录 `install\`）
- **发布路线选择**：
  - **仅提供安装包下载（关闭应用内更新）**：第 2 节 → 第 3.1~3.4 节（开发构建） → 第 5 节（宝塔）或第 6 节（SSH）上传安装包 → 第 7 节验收。
  - **完整正式发布（含应用内签名在线更新，生产推荐）**：第 2 节 → 第 3.1~3.2 节 + 第 4 节（离线密钥 + 正式签名构建 + 生成 `publish-site`） → 第 5 节（宝塔）或第 6 节（SSH）先传 `releases/` 再原子替换 `stable.json` → 第 7 节验收。

---

## 二、从 GitHub 获取源码

### 2.1 创建并进入工作目录

在 Windows 构建机打开 PowerShell，执行：

```powershell
New-Item -ItemType Directory -Force -Path E:\CodeTraceDeploy
Set-Location -LiteralPath E:\CodeTraceDeploy
```

### 2.2 克隆仓库并锁定基线提交

在同一个 PowerShell 窗口执行（确保 `E:\CodeTraceDeploy\CodeTrace_System` 尚未被占用）：

```powershell
git clone https://github.com/Hill-Lu/CodeTrace_System.git CodeTrace_System
Set-Location -LiteralPath E:\CodeTraceDeploy\CodeTrace_System
git switch --detach v2.0.1
git rev-parse HEAD
```

确认当前已检出 `v2.0.1` 标签对应提交（`git describe --tags --exact-match` 输出 `v2.0.1`）。

### 2.3 核对目录结构

```powershell
Get-Location
Get-ChildItem -Name
```

当前路径应为 `E:\CodeTraceDeploy\CodeTrace_System`，目录列表中应包含 `main.py`、`app`、`ui`、`packaging`、`tools`、`requirements.txt`。

---

## 三、在构建机生成 Windows 安装包

### 3.1 校验 Python 版本并安装锁定依赖

在 `E:\CodeTraceDeploy\CodeTrace_System` 目录执行：

```powershell
py -3.13 -c "import sys, struct; print(sys.version.split()[0], struct.calcsize('P') * 8)"
py -3.13 -m venv .build-venv
$Py = '.\.build-venv\Scripts\python.exe'
& $Py -m pip install -r .\packaging\requirements-build.lock
```

> **严格要求**：第一条命令输出必须为 `3.13.12 64`。[`tools/build_windows.py`](https://github.com/Hill-Lu/CodeTrace_System/blob/main/tools/build_windows.py#L37-L38) 强制校验 `sys.version_info[:3] == (3, 13, 12)`，使用其他 3.13.x 小版本会直接中止构建。

### 3.2 确认 Inno Setup 编译器路径

将以下示例路径替换为本机 `ISCC.exe` 实际位置，确认输出为 `True`：

```powershell
$Iscc = 'C:\Program Files (x86)\Inno Setup 6\ISCC.exe'
Test-Path -LiteralPath $Iscc -PathType Leaf
```

### 3.3 方式 A：快速开发构建（仅安装包下载，禁用在线更新）

如果暂不需要应用内在线更新，仅需生成独立下载安装包，执行：

```powershell
& $Py .\tools\build_windows.py --development --iscc $Iscc
```

- 该模式不会注入发布公钥，应用内点击「帮助 → 检查更新」将提示“当前为开发版本，或尚未配置正式发布公钥”。
- 如需在同一源码目录**重复打包**同一版本，需追加 `--refresh-layout` 参数（仅重新组装并编译安装包而不重跑 PyInstaller 时可追加 `--assemble-only --refresh-layout`）。
- 构建产物内部将自动生成三部分可执行结构：
  - `release-output\install\CodeTrace_System.exe`（固定启动入口，[`tools/launcher.py`](https://github.com/Hill-Lu/CodeTrace_System/blob/main/tools/launcher.py)）
  - `release-output\install\CodeTraceUpdater.exe`（独立升级程序，[`tools/updater.py`](https://github.com/Hill-Lu/CodeTrace_System/blob/main/tools/updater.py)）
  - `release-output\install\versions\2.0.1\CodeTraceApp.exe`（主程序目录，`main.py`）
  - `release-output\CodeTrace_System-2.0.1-Setup.exe`（最终安装包）

### 3.4 构建后本地冒烟测试与哈希记录

代码内置了无用户数据、不调用付费 API 的运行时冒烟检测（[`app/runtime/runtime_smoke.py`](https://github.com/Hill-Lu/CodeTrace_System/blob/main/app/runtime/runtime_smoke.py)），依次校验五种 Tree-sitter 语法解析、FAISS/NumPy、Qt 界面与图标、SSL、SQLite、OpenAI SDK、Ed25519 及发布公钥：

```powershell
.\release-output\install\versions\2.0.1\CodeTraceApp.exe --runtime-smoke .\smoke-report.json
Get-Content .\smoke-report.json
```

- **方式 A（`--development`）**：除 `"release_public_key": false` 外，其余所有检查项均应为 `true`。
- **方式 B（第 4 节正式构建）**：所有检查项及 `"passed"` 均必须为 `true`。

计算并记录安装包 SHA-256，供发布后核验：

```powershell
Get-Item .\release-output\CodeTrace_System-2.0.1-Setup.exe
Get-FileHash .\release-output\CodeTrace_System-2.0.1-Setup.exe -Algorithm SHA256
```

---

## 四、方式 B：正式签名构建与在线更新发布准备（生产推荐）

如果希望用户安装后可通过「帮助 → 检查更新」和启动自动检查完成安全增量升级，按本节执行。

### 4.1 核对或修改更新源域名

打开 [`app/updates/release.py`](https://github.com/Hill-Lu/CodeTrace_System/blob/main/app/updates/release.py) 检查 `UPDATE_ORIGIN`：

```python
VERSION = "2.0.1"
SCHEMA_VERSION = 1
COMPATIBLE_SCHEMA_VERSIONS = (0, 1)
UPDATER_PROTOCOL = 1
UPDATE_ORIGIN = "https://updates.uniquelu.cn"
UPDATE_PUBLIC_KEY = ""
```

- 若实际部署域名**不是** `updates.uniquelu.cn`：
  1. 将 `app/updates/release.py` 中的 `UPDATE_ORIGIN` 修改为 `https://<你的实际域名>`（末尾不带 `/`）。
  2. 建议同步修改 [`main.py`](https://github.com/Hill-Lu/CodeTrace_System/blob/main/main.py#L206) 「关于」对话框中的域名展示文案，保持一致。
  3. **请勿**直接把公钥或私钥提交到 Git 仓库；公钥会在构建时由脚本自动通过运行时钩子注入。

### 4.2 离线生成 Ed25519 发布密钥对（仅首次部署执行一次）

在源码目录外创建离线密钥目录（例如 `E:\CodeTraceKeys`）并生成密钥：

```powershell
$KeyDir = 'E:\CodeTraceKeys'
& $Py .\tools\release.py keygen --directory $KeyDir
```

该命令会在 `E:\CodeTraceKeys` 下生成：
- `release.private.key`（PKCS#8 PEM 格式私钥，独占创建以防覆盖）：**严禁上传到服务器或提交到 Git，必须离线妥善备份并限制目录 NTFS 访问权限**。私钥一旦丢失，旧版客户端将无法验证后续新版本的签名。
- `release.public.key`（32 字节 Base64 公钥）：打包时传入构建脚本。

### 4.3 注入公钥执行正式构建

方式 1（直接调用一键脚本 [`packaging/build.ps1`](https://github.com/Hill-Lu/CodeTrace_System/blob/main/packaging/build.ps1)）：

```powershell
.\packaging\build.ps1 -PublicKey "$KeyDir\release.public.key" -Iscc $Iscc
```

方式 2（在已创建 `.build-venv` 的当前窗口直接调用 `build_windows.py`；如已有旧构建目录加 `--refresh-layout`）：

```powershell
& $Py .\tools\build_windows.py --public-key "$KeyDir\release.public.key" --iscc $Iscc --refresh-layout
```

构建完成后，务必执行第 3.4 节的 `--runtime-smoke` 验收，此时 `"release_public_key": true` 且 `"passed": true`。

### 4.4 生成不可变静态发布目录与签名清单

先准备本版本的更新说明文件（UTF-8 编码，不超过 20,000 字符），再调用 [`tools/release.py`](https://github.com/Hill-Lu/CodeTrace_System/blob/main/tools/release.py) 生成待上传站点目录 `E:\CodeTraceDeploy\publish-site`：

```powershell
Set-Content -Path .\release-notes-2.0.1.txt -Encoding UTF8 -Value @"
CodeTrace 2.0.1 正式发布：
- 优化向量批量检索、符号关系提取与并发证据评估性能
- 新增 Windows DPAPI 本地模型密钥加密与 SQLite WAL 并发加固
- 完整支持增量文件校验更新与启动握手自动回滚
"@

& $Py .\tools\release.py publish `
  --private-key "$KeyDir\release.private.key" `
  --app-directory .\release-output\install\versions\2.0.1 `
  --bootstrap-directory .\release-output\install `
  --installer .\release-output\CodeTrace_System-2.0.1-Setup.exe `
  --notes .\release-notes-2.0.1.txt `
  --output E:\CodeTraceDeploy\publish-site `
  --database-policy compatible
```

> **关于 `--database-policy` 参数**：
> - `compatible`（默认）：常规版本升级，完整保留用户本地数据库、项目、聊天记录与索引。
> - `reset_confirmed`：仅当未来版本发生破坏性数据库结构变更（需同步提高 `SCHEMA_VERSION` 且调整 `COMPATIBLE_SCHEMA_VERSIONS`）时使用，客户端将在下载前与启动新版时两次明确提示用户确认，且保留模型配置与原始源码。

生成后的 `E:\CodeTraceDeploy\publish-site` 结构如下（已自动剔除私钥，且禁止包含 `.sqlite3`/`.key`/`.pem` 或符号链接）：

```text
E:\CodeTraceDeploy\publish-site\
├── stable.json                                 # 当前稳定版 Ed25519 签名信封（必须最后原子上传）
└── releases\
    └── 2.0.1\                                  # 不可变版本目录，严禁覆盖已发布版本
        ├── CodeTrace_System-2.0.1-Setup.exe    # 完整安装包
        ├── manifest.json                       # 2.0.1 签名清单备份
        └── files\                              # 客户端差量复用与下载源
            ├── CodeTraceApp.exe
            ├── _internal\...
            └── .bootstrap\
                ├── CodeTrace_System.exe
                └── CodeTraceUpdater.exe
```

---

## 五、Linux 服务器发布——路线一：宝塔面板

适用于已安装宝塔面板的 Linux 服务器。

### 5.1 创建纯静态站点

1. 登录宝塔面板，在「软件商店」确认 **Nginx** 处于运行状态。
2. 打开「网站 → HTML 项目 → 添加项目」（部分版本为「添加站点 → 纯静态」），填写：

| 配置项 | 填写内容 |
| --- | --- |
| **绑定域名** | `updates.example.com`（替换为实际域名；仅绑一个最终域名，避免多域名跳转） |
| **网站根目录** | `/www/wwwroot/updates.example.com`（以面板实际路径为准） |
| **站点类型** | 纯静态（不创建数据库、不创建 PHP/FTP） |

### 5.2 配置 HTTPS 与缓存规则

1. 进入站点「设置 → SSL」，申请 Let's Encrypt 证书或导入已有证书（文件验证前需确保域名 A 记录生效且 80 端口公网可达）。
2. 验证 `https://updates.example.com` 可正常握手后，开启「强制 HTTPS」。
3. 打开站点「设置 → 配置文件」，确保配置满足以下要求（**禁止对 HTTPS 下的 `/stable.json` 或 `/releases/` 做 301/302 重定向，且允许访问 `.bootstrap` 隐藏目录**）：

```nginx
location = /stable.json {
    add_header Cache-Control "no-cache, no-store, must-revalidate";
    try_files $uri =404;
}

location ^~ /releases/ {
    # 注意：发布目录包含 files/.bootstrap/，切勿被宝塔默认的 deny all 点文件规则拦截！
    add_header Cache-Control "public, max-age=31536000, immutable";
    try_files $uri =404;
}
```

> **重要避坑（宝塔默认规则）**：宝塔新建站点的默认 Nginx 配置常带有 `location ~ /\. { deny all; }`，这会直接导致客户端下载 `/releases/2.0.1/files/.bootstrap/CodeTrace_System.exe` 时返回 **403 Forbidden**！上面的 `location ^~ /releases/` 前缀匹配优先级高于正则 `~ /\.`，可有效避免 `.bootstrap` 被拦截。

### 5.3 上传发布文件

- **仅提供安装包下载（方式 A）**：
  在宝塔「文件」进入站点根目录，逐级新建 `releases/2.0.1`，将本地 `E:\CodeTraceDeploy\CodeTrace_System\release-output\CodeTrace_System-2.0.1-Setup.exe` 上传至：
  `/www/wwwroot/updates.example.com/releases/2.0.1/CodeTrace_System-2.0.1-Setup.exe`
- **完整在线更新发布（方式 B，严格遵守上传顺序）**：
  1. 先将本地 `E:\CodeTraceDeploy\publish-site\releases\2.0.1` 打包为压缩包上传到站点根目录下的 `releases/` 并解压（确认 `/www/wwwroot/updates.example.com/releases/2.0.1/files/.bootstrap/CodeTrace_System.exe` 等文件齐全可读），然后删除临时压缩包。
  2. 在浏览器或终端确认 `https://updates.example.com/releases/2.0.1/manifest.json` 与 `.bootstrap/CodeTrace_System.exe` 均可返回 200 后，**最后**将 `E:\CodeTraceDeploy\publish-site\stable.json` 上传为站点根目录下的 `stable.json.next`，再重命名为 `stable.json` 覆盖旧文件（避免上传中途出现半写入文件）。

---

## 六、Linux 服务器发布——路线二：SSH 命令行（Ubuntu 24.04 LTS）

适用于无宝塔面板的 Linux 服务器。以下命令中将 `deploy` 替换为实际 SSH 用户名，`updates.example.com` 替换为实际域名；如 SSH 非默认 22 端口，请在 `ssh` 加 `-p <端口>`、`scp` 加 `-P <端口>`。

### 6.1 安装 Nginx 与 Certbot

在 Windows PowerShell 登录服务器：

```powershell
ssh deploy@updates.example.com
```

在远程 Linux 终端执行：

```bash
sudo apt update
sudo apt install -y nginx certbot python3-certbot-nginx
sudo mkdir -p /var/www/codetrace/releases
```

### 6.2 配置站点与 HTTPS 证书

打开站点配置文件：

```bash
sudoedit /etc/nginx/sites-available/codetrace
```

写入以下配置并保存（将 `updates.example.com` 替换为实际域名）：

```nginx
server {
    listen 80;
    server_name updates.example.com;
    root /var/www/codetrace;

    location = /stable.json {
        add_header Cache-Control "no-cache, no-store, must-revalidate";
        try_files $uri =404;
    }

    location ^~ /releases/ {
        add_header Cache-Control "public, max-age=31536000, immutable";
        try_files $uri =404;
    }

    location / {
        try_files $uri =404;
    }
}
```

启用站点并申请 Let's Encrypt 证书：

```bash
sudo ln -sf /etc/nginx/sites-available/codetrace /etc/nginx/sites-enabled/codetrace
sudo nginx -t
sudo systemctl reload nginx
sudo certbot --nginx --redirect -d updates.example.com
```

> 确认 Certbot 自动续期定时任务正常：`sudo systemctl status certbot.timer`。

### 6.3 上传并发布文件

#### 场景 1：仅上传安装包（方式 A）

在 Windows PowerShell 执行：

```powershell
Set-Location -LiteralPath E:\CodeTraceDeploy\CodeTrace_System
scp .\release-output\CodeTrace_System-2.0.1-Setup.exe deploy@updates.example.com:~/
```

回到 Linux SSH 终端安装到站点目录：

```bash
sudo install -D -m 0644 "$HOME/CodeTrace_System-2.0.1-Setup.exe" \
  /var/www/codetrace/releases/2.0.1/CodeTrace_System-2.0.1-Setup.exe
rm -f "$HOME/CodeTrace_System-2.0.1-Setup.exe"
```

#### 场景 2：完整在线更新发布（方式 B，先版本目录、后原子切换 `stable.json`）

在 Windows PowerShell 将 `releases\2.0.1` 归档并上传（保留目录层级）：

```powershell
Set-Location -LiteralPath E:\CodeTraceDeploy\publish-site
tar -czf release-2.0.1.tar.gz -C releases 2.0.1
scp .\release-2.0.1.tar.gz .\stable.json deploy@updates.example.com:~/
```

回到 Linux SSH 终端按**严格原子顺序**发布：

```bash
# 1. 检查不可变版本目录是否已存在，严禁覆盖已发布版本
test ! -e /var/www/codetrace/releases/2.0.1 || { echo "版本 2.0.1 已存在，请递增版本号"; exit 1; }

# 2. 先部署完整不可变版本目录并规范权限
sudo mkdir -p /var/www/codetrace/releases
sudo tar -xzf "$HOME/release-2.0.1.tar.gz" -C /var/www/codetrace/releases
sudo chmod -R a+rX /var/www/codetrace/releases/2.0.1

# 3. 验证关键文件已就绪后，再通过同分区 mv 原子替换 stable.json
sudo install -m 0644 "$HOME/stable.json" /var/www/codetrace/stable.json.next
sudo mv -f /var/www/codetrace/stable.json.next /var/www/codetrace/stable.json

# 4. 清理家目录临时文件
rm -f "$HOME/release-2.0.1.tar.gz" "$HOME/stable.json"
```

---

## 七、发布验收与终端试装检查

### 7.1 服务端 HTTP 状态与无重定向验收

在任意可联网的 Windows PowerShell 中执行（替换域名）：

```powershell
# 检查安装包是否返回 200（禁用重定向检查）
curl.exe -sSI https://updates.example.com/releases/2.0.1/CodeTrace_System-2.0.1-Setup.exe

# 若已发布在线更新（方式 B），额外检查 stable.json 与 .bootstrap 均直接返回 HTTP/2 200（不能是 301/302/403）
curl.exe -sSI https://updates.example.com/stable.json
curl.exe -sSI https://updates.example.com/releases/2.0.1/files/.bootstrap/CodeTrace_System.exe
```

### 7.2 客户端下载、校验与安装验收

1. 在 Windows 10/11 64 位测试电脑通过浏览器下载：
   `https://updates.example.com/releases/2.0.1/CodeTrace_System-2.0.1-Setup.exe`
2. 在下载目录打开 PowerShell 核对哈希，结果必须与第 3.4 节记录的 `Hash` 完全一致：
   ```powershell
   Get-FileHash .\CodeTrace_System-2.0.1-Setup.exe -Algorithm SHA256
   ```
3. 双击运行安装向导（默认安装到 `%LOCALAPPDATA%\Programs\CodeTrace_System`，不要求管理员权限）。
4. 启动 CodeTrace，逐项确认：
   - 点击「帮助 → 关于」，确认版本号为 `CodeTrace 2.0.1` 及更新站点域名正确。
   - 若为正式签名包（方式 B），点击「帮助 → 检查更新」，确认提示 `当前已是最新版本 2.0.1` 且无签名/重定向报错。
   - 点击「设置 → 模型与 API 配置」，填入 Chat 与 Embedding（阿里云百炼 `text-embedding-v4`）信息后点击两侧「测试连接」验证连通性。
   - 导入一个测试源码目录或 ZIP 包，验证语法解析、代码浏览、生成向量与带引用问答正常。

---

## 八、管理员运维手册

### 8.1 客户端目录结构与数据分布

管理员排障、备份或清理时，需明确区分**程序安装目录**与**用户数据目录**（二者完全隔离，升级或卸载默认不破坏用户数据）：

| 位置 | 路径 | 内容与说明 |
| --- | --- | --- |
| **程序安装目录** | `%LOCALAPPDATA%\Programs\CodeTrace_System\` | `CodeTrace_System.exe`（启动器）、`CodeTraceUpdater.exe`（升级辅助程序）、`current.json`（当前生效版本指针）、`codetrace-install.marker`（安装标记）、`versions\<VERSION>\`（各版本程序本体）。 |
| **用户数据根目录** | `%LOCALAPPDATA%\CodeTrace_System\` | 独立于安装目录，由 [`app/storage/storage_paths.py`](https://github.com/Hill-Lu/CodeTrace_System/blob/main/app/storage/storage_paths.py) 统一管理。 |
| ├─ SQLite 数据库 | `...\CodeTrace_System\data\codetrace_system.sqlite3` | 保存项目/版本元数据、代码块、符号关系、对话历史、评估记录、向量缓存与模型配置。**已启用 WAL 模式**，运行时可能同时存在 `-wal`、`-shm` 文件。 |
| ├─ ZIP 源码副本 | `...\CodeTrace_System\projects\<project_id>\<sha256>\` | ZIP 导入的持久化解压副本（含 `.extract_complete` 标记）；目录导入不复制源码。 |
| ├─ 本地向量索引 | `...\CodeTrace_System\indexes\<project_id>\<version_id>\...` | FAISS 索引文件 `index.faiss`（回退为 `vectors.npy`）及 `metadata.json`。 |
| ├─ 更新缓存与日志 | `...\CodeTrace_System\updates\` | 下载暂存 `updates\<version>\`（`manifest.json`、`cache\`、`staged\`）及启动器错误日志 `updates\launcher.log`。 |
| └─ 单实例锁 | `...\CodeTrace_System\instance.lock` | 配合 Windows 内核互斥量 `CodeTraceSystem.Running` 防止多开与升级冲突。 |
| **Windows 注册表** | `HKCU\Software\ASTSystem\CodeLens` | 仅保存窗口布局、外观主题、`updates/last_check`、`updates/ignored` 等非敏感界面偏好（旧版残留模型配置会在启动时自动迁移入 SQLite 并清除）。 |

### 8.2 安全与密钥管理规范

1. **发布私钥管理**：`release.private.key` 仅存于受控离线环境，建议加密冷备至少两份；任何情况下不可放入源码目录、构建服务器共享盘或 Nginx 静态目录。
2. **客户端 API Key 加密与跨机迁移**：
   - 最新代码在写入 SQLite `settings` 表时，通过 [`app/storage/secret_store.py`](https://github.com/Hill-Lu/CodeTrace_System/blob/main/app/storage/secret_store.py) 调用 Windows DPAPI（`CryptProtectData`）以当前 Windows 登录用户凭据加密 `chat/key` 和 `embedding/key`（密文前缀 `dpapi:v1:`），兼容读取旧库明文值。
   - **迁移提示**：由于 DPAPI 密文绑定原机器的 Windows 用户凭据，若将 `codetrace_system.sqlite3` 迁移到**另一台电脑或另一个 Windows 账号**下，会出现“Windows DPAPI 解密模型密钥失败”；迁移后需清除/重设对应密钥并在「设置 → 模型与 API 配置」重新保存。
   - **提示文案差异备注**：当前 `main` 提交下界面底部文案（`ui/settings_dialog.py`）仍显示“（未加密）”，实际落盘已为 DPAPI 加密，面向安全审计可依据 `app/storage/secret_store.py` 说明。
3. **API 与出站网络白名单（内网/企业环境）**：
   - 在线更新：需放行客户端对 `UPDATE_ORIGIN` 的 TCP 443 出站访问（支持系统 TLS 信任库）。
   - AI 服务：需放行客户端对所配置 Chat API 域名及阿里云百炼 Embedding API 域名的出站访问。Embedding 参数在代码中固定为模型 `text-embedding-v4`、维度 `1024`、单批上限 `10` 条。

### 8.3 后续版本迭代发布 SOP（例如 `2.0.1` → `2.0.2`）

1. **递增版本号**：修改 [`app/updates/release.py`](https://github.com/Hill-Lu/CodeTrace_System/blob/main/app/updates/release.py) 中的 `VERSION = "2.0.2"`（必须为三段非负整数 `MAJOR.MINOR.PATCH`，[`update_core.py`](https://github.com/Hill-Lu/CodeTrace_System/blob/main/app/updates/update_core.py#L18) 拒绝非三段格式及降级）。
2. **正式打包与冒烟测试**：使用**同一把** `release.public.key` 执行 `tools/build_windows.py --public-key ... --iscc ...`，并运行 `--runtime-smoke` 确认 `passed: true`。
3. **签名生成新版本目录**：使用对应的 `release.private.key` 运行 `tools/release.py publish`，生成新的 `releases/2.0.2/` 与新的 `stable.json`（保留旧 `releases/2.0.1/`，**严禁删除或覆写已发布历史版本目录**）。
4. **先传目录、再切换清单**：先将 `releases/2.0.2/` 完整上传到服务器并验证 200 可达，最后原子替换根目录 `stable.json`。
5. **客户端升级与回滚机制说明**：
   - 客户端自动/手动检查后仅下载 SHA-256 变化的增量文件并校验完整暂存目录。
   - 用户确认重启后，等待所有业务任务正常结算，移交 `CodeTraceUpdater.exe`（**从不强杀主进程**）。
   - 切换 `current.json` 后以 `CODETRACE_UPDATE_NONCE` 拉起新版并等待 120 秒启动握手文件 `startup-<nonce>.json`：
     - **握手成功**：更新 `CodeTrace_System.exe`、延迟收尾替换 `CodeTraceUpdater.exe` 并清理旧版本目录。
     - **握手失败且数据库未升级**：自动把 `current.json` 恢复为旧版本并重新拉起旧版。

### 8.4 数据备份、重置与卸载规范

- **安全备份客户端数据库**：
  由于数据库启用了 WAL 日志模式，**切勿在程序运行时直接复制单个 `codetrace_system.sqlite3` 文件**。请先完全退出 CodeTrace（确认无 `CodeTraceApp.exe` 进程），再整体备份 `%LOCALAPPDATA%\CodeTrace_System\data\` 目录（含 `-wal`/`-shm` 若存在）以及 `indexes\`、`projects\` 目录。
- **备份并清空业务数据（维护工具）**：
  代码内置 [`app/storage/database_reset.py`](https://github.com/Hill-Lu/CodeTrace_System/blob/main/app/storage/database_reset.py) 的 `backup_and_clear(db_path)` 函数，可先通过 SQLite 在线备份 API 生成带时间戳的完整备份并通过 `PRAGMA integrity_check` 校验，再事务化清空业务表。调用前必须确保应用已完全关闭。
- **标准卸载**：
  关闭正在运行的 CodeTrace 后，通过「开始菜单 → CodeTrace → 卸载 CodeTrace」或 Windows「应用和功能」卸载：
  - **默认卸载**：仅移除程序文件与快捷方式，保留 `%LOCALAPPDATA%\CodeTrace_System` 下的模型配置、项目历史、聊天记录和缓存。
  - **彻底清理**：在卸载弹窗勾选「同时删除本机数据（模型密钥、项目历史、聊天与缓存）」，卸载程序将一并删除 `%LOCALAPPDATA%\CodeTrace_System` 与注册表项 `HKCU\Software\ASTSystem\CodeLens`（不会删除用户磁盘上的原始外部项目目录和原始 ZIP 文件）。

### 8.5 常见故障排查速查表

| 故障现象 / 报错信息 | 常见原因 | 管理员处置方法 |
| --- | --- | --- |
| 构建报错 `锁定构建环境为 Python 3.13.12 x64` | 本机 Python 不是精确的 3.13.12（64 位） | 安装官方 Python 3.13.12 amd64，重建 `.build-venv` 后重新安装 `packaging\requirements-build.lock`。 |
| 构建报错 `已有组装目录，请明确 --refresh-layout 后重试` | `release-output\install\versions\<VERSION>` 已存在 | 确认是重建本地构建产物后，为 `build_windows.py` 追加 `--refresh-layout`。 |
| 检查更新报 `更新站点不允许重定向` | 更新 URL 返回了 301/302（例如 HTTP 跳转、带/不带 `www` 跳转或 CDN 跳转） | 用 `curl.exe -sSI` 检查 `https://<域名>/stable.json` 与 `/releases/...`，确保 Nginx 直接返回 `200 OK`。 |
| 下载更新报 `403 Forbidden`（尤其在 `.bootstrap/` 文件） | 宝塔/Nginx 默认规则拦截了以 `.` 开头的隐藏目录 | 按第 5.2 节添加 `location ^~ /releases/` 前缀匹配块，放行 `/releases/` 下的 `.bootstrap/`。 |
| 检查更新报 `下载地址不是受信任的 HTTPS 更新站点` 或 `发布清单签名或格式校验失败` | 发布时 `UPDATE_ORIGIN` 与打包时不一致，或签名私钥与内置公钥不匹配 | 核对 `app/updates/release.py` 中 `UPDATE_ORIGIN` 与服务器域名完全一致；确认使用配对的 `release.public.key` 与 `release.private.key`。 |
| 下载安装包返回 `404 Not Found` | 文件名、版本目录层级或 Nginx `root` 路径不匹配 | 核对服务器上精确路径为 `<站点根目录>/releases/2.0.1/CodeTrace_System-2.0.1-Setup.exe`。 |
| 启动提示“启动文件缺失或版本信息损坏”或更新收尾失败 | 安装目录文件被杀软误删或上次更新被异常中断 | 查看 `%LOCALAPPDATA%\CodeTrace_System\updates\launcher.log`；将程序目录加入安全软件白名单，重新运行对应版本完整安装包覆盖修复（不丢本机数据）。 |
| 安装或卸载提示“请正常关闭 CodeTrace 及正在运行的任务后再卸载” | 存在残留进程或正在执行后台扫描/向量化/更新任务 | 等待应用内任务结束后正常退出，不要强杀；在任务管理器确认无 `CodeTraceApp.exe` / `CodeTraceUpdater.exe` 后重试。 |
| 启动提示 `数据库版本不兼容` | 尝试用旧版本程序打开由更高 `SCHEMA_VERSION` 版本创建的数据库 | 严禁强行降级，直接安装等于或高于原数据库版本的安装包。 |
| 导入 ZIP 或扫描目录部分文件被跳过 | 触发源码扫描安全阈值（[`file_service.py`](https://github.com/Hill-Lu/CodeTrace_System/blob/main/app/projects/file_service.py) / [`project_service.py`](https://github.com/Hill-Lu/CodeTrace_System/blob/main/app/projects/project_service.py)） | 检查约束：仅解析 `.py/.java/.js/.jsx/.ts/.tsx`；单文件上限 `2 MB`；自动跳过 `.git/node_modules/.venv/build/dist` 等目录与符号链接；ZIP 上限 `10,000` 个文件且解压总量不超过 `512 MB`。 |
