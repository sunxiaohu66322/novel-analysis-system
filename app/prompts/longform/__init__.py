from app.prompts.longform import v1, v2, v3

# 当前生效的提示词版本。回退只改这一行（缓存键含版本，旧批次不会被误复用）。
current = v3
PROMPT_VERSION = current.PROMPT_VERSION

__all__ = ["v1", "v2", "v3", "current", "PROMPT_VERSION"]
