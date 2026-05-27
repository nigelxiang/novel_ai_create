"""从 config/prompts.yaml 加载 system prompt，结果缓存在进程内。"""
from functools import lru_cache
from pathlib import Path

import yaml

_PROMPTS_PATH = Path(__file__).parent / "prompts.yaml"


@lru_cache(maxsize=1)
def _load_all() -> dict:
    if not _PROMPTS_PATH.exists():
        raise FileNotFoundError(
            f"prompts.yaml 不存在: {_PROMPTS_PATH}。"
            "请确保 config/prompts.yaml 已部署到运行目录。"
        )
    with _PROMPTS_PATH.open(encoding="utf-8") as f:
        data = yaml.safe_load(f)
    if not isinstance(data, dict):
        raise ValueError(f"prompts.yaml 格式错误，顶层必须是 dict，实际为: {type(data)}")
    return data


def get_prompt(key: str) -> str:
    data = _load_all()
    if key not in data:
        raise KeyError(f"prompts.yaml 中不存在 key: {key!r}，可用 key: {list(data.keys())}")
    return data[key]
