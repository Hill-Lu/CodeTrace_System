"""SQLite model configuration; QSettings is used only for legacy migration."""

MODEL_KEYS = (
    "chat/url", "chat/model", "chat/key", "embedding/url", "embedding/key",
    "embedding/model", "embedding/dimensions", "embedding/batch_size",
    "chat/history_enabled",
    "chat/history_turns", "chat/history_char_budget",
)
SECRET_MODEL_KEYS = frozenset({"chat/key", "embedding/key"})
FIXED_EMBEDDING = {
    "embedding/model": "text-embedding-v4",
    "embedding/dimensions": "1024",
    "embedding/batch_size": "10",
}


class ModelSettings:
    def __init__(self, repository):
        self.repository = repository
        self._values = repository.load_model_settings()

    def value(self, key, default=""):
        return self._values.get(key, default)

    def save(self, values):
        saved = {**values, **FIXED_EMBEDDING}
        self.repository.save_model_settings(saved)
        self._values.update(saved)


def migrate_model_settings(repository, legacy):
    """Commit and verify before removing ONLY legacy model groups.

    Existing database keys (including deliberately empty values) win.
    Exceptions never include configuration values.
    """
    current = repository.load_model_settings()
    values = {key: current[key] if key in current else str(legacy.value(key, "") or "")
              for key in MODEL_KEYS}
    values.update(FIXED_EMBEDDING)
    repository.save_model_settings(values)
    if repository.load_model_settings() != values:
        raise RuntimeError("模型配置迁移核验失败，注册表配置尚未删除。")
    legacy.remove("chat")
    legacy.remove("embedding")
    legacy.sync()
    if legacy.status() != legacy.Status.NoError:
        raise RuntimeError("模型配置已存入数据库，但旧注册表配置清理失败。")
