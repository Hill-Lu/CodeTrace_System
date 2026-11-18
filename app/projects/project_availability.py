"""历史列表和启动恢复共用的路径检查，不修改用户文件。"""
import os
import stat
from pathlib import Path


def project_availability(version) -> dict:
    if not version or version["status"] != "ready":
        return {"available": False, "availability": "无可用版本",
                "availability_detail": "尚无成功扫描的版本，请通过“项目”菜单重新导入目录或 ZIP。"}
    path = Path(version["workspace_path"])
    is_zip = version["source_type"] == "zip"
    subject = "ZIP 解压副本" if is_zip else "项目目录"
    try:
        if not stat.S_ISDIR(path.stat().st_mode):
            raise NotADirectoryError(str(path))
        # is_dir/exists 不能确认目录的读取权限；实际尝试枚举目录。
        with os.scandir(path) as entries:
            next(entries, None)
    except PermissionError:
        return {"available": False, "availability": f"{subject}无访问权限",
                "availability_detail": f"无权限读取{subject}：{path}\n请恢复此目录的读取权限后点击“刷新”，或重新定位到可访问的位置。"}
    except (FileNotFoundError, NotADirectoryError):
        recovery = ("请点击“重新导入 ZIP”选择原 ZIP 或新的 ZIP，重新生成解压副本。"
                    if is_zip else "目录可能已移动、重命名或删除。请点击“重新定位”选择当前目录并重新扫描。")
        return {"available": False, "availability": f"{subject}路径已失效",
                "availability_detail": f"{subject}路径已失效（不存在或已不是文件夹）：{path}\n{recovery}"}
    except OSError as exc:
        return {"available": False, "availability": f"{subject}暂时无法访问",
                "availability_detail": f"无法读取{subject}：{path}\n系统提示：{exc}\n请检查磁盘或网络连接后刷新，或选择其他项目。"}
    return {"available": True, "availability": "可用",
            "availability_detail": f"工作目录：{path}" + ("\n使用已保存的解压副本；无需原 ZIP 文件仍在原位置。" if is_zip else "")}
