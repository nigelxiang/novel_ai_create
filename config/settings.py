"""配置管理 - 统一的配置中心"""
import os
from pathlib import Path

from dotenv import load_dotenv


def _env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_RUNTIME_DIR = Path(os.getenv("NOVEL_RUNTIME_DIR", str(PROJECT_ROOT / "runtime"))).expanduser()
DEFAULT_LOG_DIR = Path(os.getenv("NOVEL_LOG_DIR", str(DEFAULT_RUNTIME_DIR / "logs"))).expanduser()
DEFAULT_CACHE_DIR = Path(
    os.getenv(
        "NOVEL_CACHE_DIR",
        str(Path(os.getenv("XDG_CACHE_HOME", str(Path.home() / ".cache"))) / "novel_generation_v2"),
    )
).expanduser()

# 基于项目根目录加载 .env，避免依赖当前工作目录
load_dotenv(PROJECT_ROOT / ".env")


class Settings:
    """应用配置"""

    project_root: str = str(PROJECT_ROOT)
    runtime_dir: str = str(DEFAULT_RUNTIME_DIR)
    log_dir: str = str(DEFAULT_LOG_DIR)
    log_file: str = os.getenv("NOVEL_LOG_FILE", str(DEFAULT_LOG_DIR / "novel_generation.log"))
    cache_dir: str = str(DEFAULT_CACHE_DIR)
    cache_ttl_hours: int = int(os.getenv("NOVEL_CACHE_TTL_HOURS", "24"))
    llm_enable_cache: bool = _env_bool("NOVEL_ENABLE_CACHE", True)
    llm_timeout_seconds: int = int(os.getenv("NOVEL_LLM_TIMEOUT_SECONDS", "90"))
    state_history_keep_recent: int = int(os.getenv("NOVEL_STATE_HISTORY_KEEP", "10"))
    hook_max_prompt_hooks: int = int(os.getenv("NOVEL_HOOK_MAX_PROMPT_HOOKS", "2"))
    hook_max_desc_chars: int = int(os.getenv("NOVEL_HOOK_MAX_DESC_CHARS", "48"))
    state_brief_character_limit: int = int(os.getenv("NOVEL_STATE_BRIEF_CHARACTER_LIMIT", "4"))
    continuity_tail_chars: int = int(os.getenv("NOVEL_CONTINUITY_TAIL_CHARS", "240"))

    # API 配置
    foursapi_key: str = os.getenv("FOURSAPI_KEY", "")
    deepseek_api_key: str = os.getenv("DEEPSEEK_API_KEY", "")
    cherryin_api_key: str = os.getenv("CHERRYIN_API_KEY", "")
    local_api_url: str = os.getenv("LOCAL_API_URL", "http://127.0.0.1:1234/v1")

    # 生成参数
    draft_min_chars: int = 2200
    draft_max_chars: int = 2800
    draft_temperature: float = 0.78

    # 审核/评分字数宽容范围（比生成范围更宽松）
    review_min_chars: int = 2000
    review_max_chars: int = 3000

    # 审核参数
    free_review_max_rounds: int = 5
    free_review_min_rounds: int = 2
    free_review_early_exit_score: int = 95
    quality_check_max_rounds: int = 4
    chapter_review_pass_score: int = int(os.getenv("NOVEL_CHAPTER_REVIEW_PASS_SCORE", "85"))
    chapter_final_quality_score: int = int(os.getenv("NOVEL_CHAPTER_FINAL_QUALITY_SCORE", "76"))
    chapter_review_rounds: int = int(os.getenv("NOVEL_CHAPTER_REVIEW_ROUNDS", "1"))
    chapter_post_polish_rounds: int = int(os.getenv("NOVEL_CHAPTER_POST_POLISH_ROUNDS", "1"))
    chapter_rescue_attempts: int = int(os.getenv("NOVEL_CHAPTER_RESCUE_ATTEMPTS", "1"))
    chapter_targeted_redraft_score: int = int(os.getenv("NOVEL_CHAPTER_TARGETED_REDRAFT_SCORE", "60"))
    chapter_targeted_redraft_attempts: int = int(os.getenv("NOVEL_CHAPTER_TARGETED_REDRAFT_ATTEMPTS", "1"))
    chapter_fail_on_quality_gate: bool = _env_bool("NOVEL_CHAPTER_FAIL_ON_QUALITY_GATE", True)

    # 重试参数
    max_api_retries: int = 3
    backoff_base: int = 2

    # 延迟参数
    inter_chapter_delay: int = 2
    post_process_delay: int = 10

    # 状态管理
    last_chapter_tail_chars: int = 300
    min_safe_text_length: int = 120
    protagonist_name: str = os.getenv("NOVEL_PROTAGONIST_NAME", "洛烬")

    # 章节提纲生成参数
    chapter_review_threshold: int = 90
    chapters_per_unit: int = 8
    chapter_max_retries_l1: int = 5   # 第一层逐unit审查重试次数
    chapter_max_retries_l2: int = 3   # 第二层单卷压缩审查重试次数
    chapter_max_retries_l3: int = 3   # 第三层全局压缩审查重试次数


# 全局配置实例
settings = Settings()
