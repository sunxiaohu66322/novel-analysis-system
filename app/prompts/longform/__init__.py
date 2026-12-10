from app.prompts.longform import v1, v2

# 当前生效的提示词版本。要回退到 v1，把 current 改成 v1 即可（缓存键随之变化，
# 旧批次不会被误复用，会按 v1 重新计算）。
current = v2
PROMPT_VERSION = current.PROMPT_VERSION

__all__ = ["v1", "v2", "current", "PROMPT_VERSION"]
