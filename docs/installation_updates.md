# CodeTrace System 安装与持续发布

## 发行结构

主程序采用 PyInstaller onedir，发布目录包含 Python 解释器、PySide6/Qt、四种语言的 Tree-sitter 语法库、NumPy、FAISS、网络和签名验证依赖。用户不运行 pip，也不需要安装 Python。模型 API 仍需自行配置、联网及付费。

默认当前用户安装目录为 `%LOCALAPPDATA%\Programs\CodeTrace_System`。安装向导可改为其他可写目录，桌面快捷方式默认创建，开始菜单提供应用和卸载入口。固定启动入口与更新辅助程序位于安装根目录；应用和依赖在 `versions/<版本>/` 下。用户数据始终位于 `%LOCALAPPDATA%\CodeTrace_System`，安装包不包含数据库或模型密钥。

## 构建

发布机使用 Windows x64、CPython 3.13.12，以及 `packaging/requirements-build.lock`。Inno Setup 编译器单独安装；脚本面向 Inno Setup 6.7.3。先创建发行签名密钥，存放在仓库外：

构建子进程会隔离 PATH 中的外部 DLL 搜索目录，防止文档工具的 ICU DLL 或旧 Windows API 转发库误入发行包而使 Qt 启动失败。必须运行打包后 `CodeTraceApp.exe --runtime-smoke <报告路径>`，不能只看编译是否成功；该自检不访问用户数据库或付费 API。

```powershell
python tools/release.py keygen --directory C:\Users\发布者\.codetrace-release
.\packaging\build.ps1 -PublicKey C:\Users\发布者\.codetrace-release\release.public.key -Iscc 'C:\构建工具\Inno Setup 6\ISCC.exe'
```

私钥绝不能上传到服务器或 Git，必须限制到当前发布者可读并离线保管。公钥通过 PyInstaller runtime hook 同时内置到应用和辅助程序。没有公钥的开发构建需显式 `--development`，不启用检查更新。Ed25519 用于更新内容签名，不等同于 Windows Authenticode；没有代码签名证书时 Windows 可能显示未知发布者，正式推广前应购买或配置可信代码签名服务。

构建输出：`release-output/install/` 与 `release-output/CodeTrace_System-<版本>-Setup.exe`。Inno Setup 保持稳定 AppId，记住安装路径和桌面快捷方式选择。清单中的 `.bootstrap` 仅允许两个固定入口文件；新版确认成功后替换已退出的启动入口，再由维护进程等待更新辅助程序退出后替换它。协议不匹配时增量更新拒绝切换并提示完整安装包，不覆盖正在运行的辅助程序。

## 服务器部署

在域名控制台新增 `updates` 的 A 记录指向 `1.94.244.40`，不修改 `www`。在宝塔新增独立静态站点 `updates.uniquelu.cn`，目录 `/www/wwwroot/updates.uniquelu.cn`，申请 HTTPS 证书、开启自动续期，放行 80/443。模板见 `deploy/updates.nginx.conf`，证书路径应以实际宝塔配置核对。不要把客户端指向管理端口 52000，不下发管理账号。

首次安装与每次发版使用同一公钥。更新 `app/release.py` 中 VERSION，更新说明写入 UTF-8 文本。执行：

```powershell
python tools/release.py publish --private-key C:\Users\发布者\.codetrace-release\release.private.key --app-directory release-output/install/versions/1.0.2 --bootstrap-directory release-output/install --installer release-output/CodeTrace_System-1.0.2-Setup.exe --notes docs/release-notes.txt --output release-output/site
```

发布工具拒绝覆盖相同版本。上传 `releases/<版本>/` 全部文件并核验可访问后，再上传临时 `stable.json.next`，服务器执行同目录原子改名为 `stable.json`。`stable.json` 不缓存，版本文件不可变且可长期缓存。不把密钥或用户数据放到网站目录。客户端只接受该 HTTPS 域名，拒绝下载重定向、重复路径、Windows 特殊名称及路径穿越。

## 日常更新

帮助菜单提供关于及手动检查。主窗口可用后独立后台检查，每次进入应用都检查一次，不再有 24 小时间隔；检查中状态栏右侧显示不确定进度条与“正在检查更新…”，结果在同一位置显示“当前已是最新版本”“发现新版本 x.y.z，可更新”或“检查更新失败，点击重试”，失败不阻塞、可重试。点击“发现新版本”打开与手动检查相同的更新说明弹窗。下载任务与现有导入、问答和向量任务独立。

主窗口退出后由 `CodeTraceUpdater.exe` 接管并显示阶段窗口，依次提示“等待 CodeTrace 正常退出、校验更新文件、切换版本、正在启动新版”，直到新版完成启动握手或给出中间失败原因；失败时窗口保留错误信息与关闭按钮，不会静默消失。下载阶段仍使用带百分比的进度对话框，检查阶段只使用不确定进度，不显示虚构百分比。

每次清单列出目标版本全部文件：哈希相同的本地文件复制到新版，变化、缺失或损坏文件才下载。依赖未变化不会重复下载；PYZ 等归档内容改变时仍下载整个归档。第一版没有二进制差分或单文件续传。取消删除 `.part`，已验证缓存保留。新目录需完整校验并检查磁盘空间，不能覆盖旧目录，不使用硬链接。

选择重启后阻止提交新业务任务，等待当前任务完成，不强杀。辅助程序等待主进程退出并获取同一单实例锁，再切换 current.json。新版报告启动成功后才清理旧版。新版退出且数据库结构未提升时恢复旧指向；如果新版仍存活但未确认，不能强杀来回滚，提示用户关闭后用安装包修复。数据库重建成功后不自动回退到不兼容旧版。

## 数据库与卸载

数据库用 PRAGMA user_version 标记结构版本，旧库完成结构及外键验证后登记基线。界面或逻辑更新不清空项目、对话、证据及向量。新版数据库拒绝由旧应用写入。

未来不兼容结构升级通过本地固定规则执行，先向用户确认，保留 8 项模型配置，在临时库验证后切换。切换期间仅临时保留原文件用于失败恢复，成功即删除，不长期备份。清理旧索引，不删除外部源码和 ZIP 解压副本。服务器清单不能执行 SQL 或任意删除路径。结构版本变更必须同步修改代码、文档和测试，不应只改版本常量。

卸载默认保留用户数据；确认清除本机数据后删除模型配置、项目、聊天、缓存及本应用偏好，不删除外部源码。卸载前必须正常退出。安装目录内的 versions 由本应用专用标记授权清理，不对用户所选安装根目录递归删除。

## 正式发布验收

在没有 Python 的干净 Windows 10/11 x64 虚拟机中安装，验证四种语言、FAISS/NumPy、模型请求、源码定位、快捷方式、卸载以及中文和空格路径。用两个正式签名版本测试更新、断网、取消、文件损坏、签名错误、空间不足、忙碌任务、启动失败及数据库确认/取消。当前自动化测试只证明其覆盖分支，不能代替真实服务器和干净系统验收。

部署 DNS/证书及服务端文件需要站点管理员操作，构建工具不登录宝塔。版本发布前检查许可与运行库交付要求。安装未携带任何付费模型凭据。

## 1.0.1 图标与发布

应用图标嵌入固定启动器和版本化主程序，桌面快捷方式引用固定启动器的内嵌图标。原正式 1.0.0 快捷方式可随启动器更新获得新图标。服务器上传顺序和验收步骤见 [1.0.1 发布操作](RELEASE_1.0.1.md)。

## 1.0.2 修复

旧更新器收尾占用、窗口图标及诊断修复见 [1.0.2 发布说明](RELEASE_1.0.2.md)。
