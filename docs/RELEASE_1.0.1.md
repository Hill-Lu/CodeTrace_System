# 1.0.1 发布操作

本次更新保留数据库结构版本 1 和更新协议版本 1，使用原发布密钥。不要重新生成密钥。
桌面快捷方式引用固定启动器 CodeTrace_System.exe 的内嵌图标，原始图片对应的多尺寸图标保存在 packaging/assets/CodeTrace_System.ico。

## 本机构建与签名

在项目根目录执行。Python 环境必须为 3.13.12 x64，并安装 packaging/requirements-build.lock 中的依赖。
先保留旧安装包和旧发布目录，将已确认属于本项目的 release-output/install 备份到 install-1.0.0-backup；已有备份时不能覆盖。
新安装目录应只包含 versions/1.0.1，不得混入 versions/1.0.0。

```powershell
.\.venv313\Scripts\python.exe tools/build_windows.py --public-key C:\Users\32774\.codetrace-release\release.public.key --iscc C:\Users\32774\Documents\Codex\2026-10-13\ni-ch\work\inno-portable\ISCC.exe
```

运行打包后程序的 `--runtime-smoke <报告路径>`，确认版本为 1.0.1、所有检查通过。发布前运行现有更新相关测试。

```powershell
.\.venv313\Scripts\python.exe tools/release.py publish --private-key C:\Users\32774\.codetrace-release\release.private.key --app-directory release-output/install/versions/1.0.1 --bootstrap-directory release-output/install --installer release-output/CodeTrace_System-1.0.1-Setup.exe --notes docs/release-notes.txt --output release-output/site --database-policy compatible
```

发布工具拒绝覆盖已有 releases/1.0.1。再次执行时不要删除已发布版本，应递增版本号。
同一版本的 releases 内容不可变。私钥不进入安装包、更新包或服务器。

## 宝塔上传顺序

已校验的服务器上传包为 `release-output/CodeTrace_System-1.0.1-server-upload.zip`。
可将它上传到站点根目录 `/www/wwwroot/updates.uniquelu.cn` 并在这里解压，得到 `releases/1.0.1/` 和 `stable.json.next`。
压缩包不会覆盖当前 `stable.json`。检查新版文件访问成功后再执行下面的 `mv` 切换命令；完成后可删除服务器上的上传 ZIP。
如果不使用上传 ZIP，也可按以下步骤分别上传文件。

1. 上传 release-output/site/releases/1.0.1 整个文件夹到 /www/wwwroot/updates.uniquelu.cn/releases/1.0.1。
2. 包括 files/.bootstrap 中的两个固定入口 EXE；不要漏传隐藏目录，也不要在版本目录多套一层 1.0.1。
3. 检查 https://updates.uniquelu.cn/releases/1.0.1/manifest.json、files/CodeTraceApp.exe、files/.bootstrap/CodeTrace_System.exe 和 CodeTrace_System-1.0.1-Setup.exe 的访问情况。
4. 最后上传 release-output/site/stable.json 到站点根目录，临时命名 stable.json.next。
5. 在服务器终端切换：

```bash
cd /www/wwwroot/updates.uniquelu.cn
mv -f stable.json.next stable.json
```

stable.json 应返回 Cache-Control: no-cache，并由原私钥签名。仅改文件名、手改版本数字或只上传安装包不会生成有效更新。
保留服务器 releases/1.0.0；本次不需要重新配置域名、HTTPS 或数据库。

## 用户操作与验收

正式 1.0.0 用户打开“帮助 → 检查更新”，应看到 1.0.0 → 1.0.1。
点击“下载更新”，下载完整校验后确认重启；程序等待当前业务任务结束再切换。
更新成功后帮助/关于显示 1.0.1，模型配置、项目、聊天和向量仍在，旧快捷方式仍能启动。
桌面图标因 Windows 缓存可能延迟显示，可刷新桌面后再次检查。

启动时也会自动检查，但两次自动检查至少间隔 24 小时；不是持续后台轮询。
选择“忽略此版本”的用户可通过手动检查再次查看该版本。
本次不自动下载或强制重启。取消、断网或校验失败时保持旧程序可用。
程序内增量更新使用 files 中的内容，通常不下载完整 Setup.exe。

服务器切换前无法验收正式服务器的 1.0.0 → 1.0.1 在线更新。
切换后必须用同一公钥构建的正式 1.0.0 安装实例验证下载、重启和原数据保留。
开发构建或使用其他公钥的安装需要先使用正式完整安装包修复。
