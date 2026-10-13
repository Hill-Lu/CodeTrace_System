# 1.0.2 更新收尾与图标修复

## 问题原因

实际安装的 1.0.0 更新器只等待内部 Python 子进程退出。PyInstaller 外层进程可能仍短暂占用 CodeTraceUpdater.exe，启动器立即替换失败后弹出笼统的“启动文件缺失或版本信息损坏”，并遗留 CodeTraceUpdater.pending.exe。
本次现场检查发现 current.json 指向 1.0.1，主程序也运行在 versions/1.0.1，属于更新收尾失败，而不是主程序未升级。
桌面快捷方式图标由 Windows 缓存管理；Qt 主窗口和弹窗还需要 QApplication.setWindowIcon，不能只设置 EXE 图标。

## 1.0.2 修复行为

- 更新器继续等待外层进程退出；启动器兼容旧更新器的子进程 PID，文件占用时最多重试 15 秒。
- 暂时无法完成替换时保留 pending 文件，下次启动自动尝试恢复，原主程序仍可启动。
- 收尾失败和主程序启动失败分别提示，并在 %LOCALAPPDATA%\CodeTrace_System\updates\launcher.log 记录诊断。
- 主程序携带 assets/CodeTrace_System.ico，设置全局 Qt 图标供主窗口、任务栏和应用弹窗继承。
- 原生错误弹窗设置标题图标，同时保留正文的标准错误标志；更新成功后通知 Windows 刷新图标。
- 继续使用原发布密钥、数据库结构版本 1 和更新协议版本 1，不清除用户数据。

## 服务器发布

已发布的 1.0.1 不可覆盖。使用新文件 CodeTrace_System-1.0.2-server-upload.zip：

1. 在宝塔上传到 /www/wwwroot/updates.uniquelu.cn 并在此目录解压。
2. 确认生成 releases/1.0.2 和 stable.json.next；不要额外套一层目录，不漏传 files/.bootstrap。
3. 确认新版 manifest.json、files/CodeTraceApp.exe、files/.bootstrap/CodeTrace_System.exe 与完整安装包可通过 HTTPS 访问。
4. 最后执行：

```bash
cd /www/wwwroot/updates.uniquelu.cn
mv -f stable.json.next stable.json
```

保留 releases/1.0.0 和 releases/1.0.1。不要上传私钥，暂不切换清单即可保持现有线上版本。

## 用户操作

正式 1.0.0 或 1.0.1 用户通过“帮助 → 检查更新”获取 1.0.2，确认下载和重启。
原模型配置、项目、聊天与向量数据保持不变。启动后的自动检查仍至少间隔 24 小时，手动检查可立即进行。
主窗口和弹窗的 Qt 图标需要重启新版生效；已经打开的旧窗口不会因桌面图标刷新而改变。
如果无法程序内更新，正常关闭应用后运行 CodeTrace_System-1.0.2-Setup.exe 覆盖安装，不要卸载或选择删除数据。

## 验收

运行更新相关测试，包含真实 Windows 文件占用重试、失败保留旧文件、启动恢复和窗口图标继承。
还需运行真实打包启动器的隔离文件占用测试，及包含 application_icon、dialog_icon 的打包主程序运行时自检。
本地产物签名、文件哈希和旧客户端增量组装验证通过后才能上传。
最终在线升级和重启验收在服务器发布后进行，不能仅凭本地测试宣布已完成线上验收。
