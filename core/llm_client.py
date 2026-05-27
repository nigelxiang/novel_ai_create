"""智能 LLM 客户端 - 统一调用接口 + 自动路由"""
from openai import OpenAI
from enum import Enum
from typing import Optional, Dict, Any
import os
import time
import logging

from config.settings import settings

logger = logging.getLogger(__name__)


class TaskType(Enum):
    """任务类型枚举"""
    DRAFT = "draft"                    # 初稿生成
    REVIEW_FREE = "review_free"        # 免费审核
    REVIEW_STRICT = "review_strict"    # 严格审核
    POLISH = "polish"                  # 润色
    STATE_EXTRACT = "state_extract"    # 状态提取
    STATE_UPDATE = "state_update"      # 状态更新
    QUALITY_CHECK = "quality_check"    # 质检
    LLM_SCORE = "llm_score"           # LLM 综合评分（用于最终质量门禁二次裁决）
    RELEASE_PROCESSOR = "release_processor"  # 发布内容处理（如生成发布文案、提取发布标签等）



class SmartLLMClient:
    """智能 LLM 客户端 - 根据任务类型自动选择最优模型"""

    # 模型路由配置：(provider, model, temperature)
    MODEL_ROUTING = {
        TaskType.DRAFT: ("yunwu_claude", "claude-sonnet-4-6", 0.78),
        TaskType.REVIEW_FREE: ("yuunwu_grok", "grok-4-20-non-reasoning", 0.15),
    
        TaskType.REVIEW_STRICT: ("yunwu_gemini", "gemini-3-flash-preview", 0.15),
        TaskType.POLISH: ("yunwu_gemini", "gemini-3.1-pro-preview-nothinking", 0.15),
        TaskType.STATE_EXTRACT: ("deepseek", "deepseek-chat", 0.0),
        TaskType.STATE_UPDATE: ("deepseek", "deepseek-chat", 0.0),
        TaskType.QUALITY_CHECK: ("deepseek", "deepseek-chat", 0.2),
        TaskType.LLM_SCORE: ("yuunwu_grok", "grok-4-20-non-reasoning", 0.0),
        TaskType.RELEASE_PROCESSOR: ("deepseek", "deepseek-v4-flash", 0.05),
    }

    FALLBACK_ROUTING = {
        TaskType.DRAFT: [
            ("yunwu_gemini", "gemini-3-flash-preview", 0.75),
            ("deepseek", "deepseek-chat", 0.72),
        ],
        TaskType.POLISH: [
            ("yunwu_gemini", "gemini-3.1-pro-preview-nothinking", 0.15),

            ("deepseek", "deepseek-chat", 0.15),
            ("4sapi", "gemini-3-flash-preview", 0.15),
        ],
        TaskType.REVIEW_STRICT: [
            ("deepseek", "deepseek-chat", 0.2),
            ("4sapi", "gemini-3-flash-preview", 0.15),
        ],
        TaskType.LLM_SCORE: [
            ("deepseek", "deepseek-chat", 0.0),
        ],
        TaskType.RELEASE_PROCESSOR: [
            ("yunwu_gemini", "gemini-3-flash-preview", 0.05),
        ],

    }

    def __init__(self, enable_cache: bool | None = None):
        self._clients: Dict[str, OpenAI] = {}
        self._disabled_providers: set[str] = set()
        self.enable_cache = settings.llm_enable_cache if enable_cache is None else enable_cache
        self.request_timeout = settings.llm_timeout_seconds

        if self.enable_cache:
            from core.cache import GenerationCache
            self.cache = GenerationCache()

    def _require_env(self, key: str, provider: str) -> str:
        value = os.environ.get(key, "").strip()
        if not value:
            raise RuntimeError(f"provider={provider} 缺少环境变量 {key}")
        return value

    def _provider_config(self, provider: str) -> Dict[str, str]:
        configs = {
            "yuunwu_grok":{
                "api_key":self._require_env("yunwu_grok", provider),
                "base_url":"https://yunwu.ai/v1",
            },
            "yunwu_claude":{
                "api_key":self._require_env("yunwu_claude", provider),
                "base_url":"https://yunwu.ai/v1",
            },
            "yunwu_gemini":{
                "api_key":self._require_env("YUNWU_gemini", provider),
                "base_url":"https://yunwu.ai/v1",
          },

            "4sapi": {
                "api_key": self._require_env("FOURSAPI_KEY", provider),
                "base_url": "https://4sapi.com/v1",
            },
            "deepseek": {
                "api_key": self._require_env("DEEPSEEK_API_KEY", provider),
                "base_url": "https://api.deepseek.com",
            },
            "cherryin": {
                "api_key": self._require_env("CHERRYIN_API_KEY", provider),
                "base_url": "https://open.cherryin.ai/v1",
            },
            "local": {
                "api_key": "local-no-key",
                "base_url": os.environ.get("LOCAL_API_URL", "http://127.0.0.1:1234/v1").strip(),
            },
            "qwen": {
                "api_key": self._require_env("QWEN_API_KEY", provider),
                #"base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
                "base_url": "https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
            },
        }
        if provider not in configs:
            raise ValueError(f"未知 provider: {provider}")

        config = configs[provider]
        if not config["base_url"]:
            raise RuntimeError(f"provider={provider} 缺少 base_url 配置")
        return config

    def _get_client(self, provider: str) -> OpenAI:
        """获取或创建客户端实例"""
        if provider not in self._clients:
            self._clients[provider] = self._make_client(provider)
        return self._clients[provider]

    def _disable_provider(self, provider: str, reason: str) -> None:
        if provider in self._disabled_providers:
            return
        self._disabled_providers.add(provider)
        self._clients.pop(provider, None)
        logger.error("provider=%s 已熔断，原因: %s", provider, reason)

    def _routing_candidates(self, task_type: TaskType, temperature: Optional[float]) -> list[tuple[str, str, float]]:
        primary_provider, primary_model, default_temp = self.MODEL_ROUTING[task_type]
        effective_temp = default_temp if temperature is None else temperature
        candidates = []
        if primary_provider not in self._disabled_providers:
            candidates.append((primary_provider, primary_model, effective_temp))
        for provider, model, fallback_temp in self.FALLBACK_ROUTING.get(task_type, []):
            if provider in self._disabled_providers:
                continue
            candidates.append((provider, model, fallback_temp if temperature is None else temperature))
        return candidates

    def ensure_task_available(self, task_type: TaskType) -> None:
        """确认一个任务至少有一个可用 provider 配置。"""
        last_error = None
        for provider, _, _ in self._routing_candidates(task_type, None):
            try:
                self._provider_config(provider)
                return
            except Exception as exc:
                last_error = exc
        if last_error:
            raise RuntimeError(f"task={task_type.value} 没有可用 provider: {last_error}")

    def _make_client(self, provider: str) -> OpenAI:
        """创建 OpenAI 客户端"""
        config = self._provider_config(provider)
        return OpenAI(**config, timeout=self.request_timeout)

    def _build_cache_model_id(
        self,
        provider: str,
        model: str,
        task_type: TaskType,
        json_mode: bool,
        max_tokens: Optional[int],
    ) -> str:
        """为缓存构造稳定且足够细粒度的模型标识。"""
        response_mode = "json" if json_mode else "text"
        token_budget = max_tokens if max_tokens is not None else "default"
        return f"{provider}:{model}:{task_type.value}:{response_mode}:{token_budget}"

    def call(
        self,
        task_type: TaskType,
        system_prompt: str,
        user_prompt: str,
        temperature: Optional[float] = None,
        json_mode: bool = False,
        max_tokens: Optional[int] = None,
        max_retries: int = 3,
        use_cache: bool = True,
    ) -> Optional[str]:
        """
        智能调用 LLM

        Args:
            task_type: 任务类型（自动选择模型）
            system_prompt: 系统提示词
            user_prompt: 用户提示词
            temperature: 温度（None 则使用默认值）
            json_mode: 是否启用 JSON 模式
            max_tokens: 最大 token 数
            max_retries: 最大重试次数

        Returns:
            模型输出文本，失败返回 None
        """
        cache_prompt = f"{system_prompt}\n\n{user_prompt}"
        last_exc = None

        for candidate_idx, (provider, model, temp) in enumerate(self._routing_candidates(task_type, temperature), start=1):
            if candidate_idx > 1:
                print(f"  ↩ 切换备用: {provider} / {model}")
            cache_model_id = self._build_cache_model_id(provider, model, task_type, json_mode, max_tokens)
            try:
                client = self._get_client(provider)
            except Exception as exc:
                last_exc = exc
                logger.warning(
                    "[%s] provider init failed task=%s candidate=%s: %s",
                    model,
                    task_type.value,
                    candidate_idx,
                    exc,
                )
                continue

            if self.enable_cache and use_cache:
                cached = self.cache.get(cache_prompt, cache_model_id)
                if cached:
                    logger.info(
                        "[%s] cache hit task=%s prompt_chars=%s cache_ns=%s",
                        model,
                        task_type.value,
                        len(cache_prompt),
                        cache_model_id,
                    )
                    return cached
            logger.info("[%s] using provider=%s model=%s task=%s", model, provider, model, task_type.value)
            logger.info(f"using provider={provider} model={model} for task={task_type.value} with temp={temp} json_mode={json_mode} max_tokens={max_tokens}")
            kwargs = {
                "model": model,
                "temperature": temp,
                "timeout": self.request_timeout,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            }

            if json_mode:
                kwargs["response_format"] = {"type": "json_object"}
            if max_tokens:
                kwargs["max_tokens"] = max_tokens

            for attempt in range(max_retries):
                try:
                    attempt_str = f" (重试 {attempt+1}/{max_retries})" if attempt > 0 else ""
                    print(f"  → 调用 AI: {provider} / {model}  任务: {task_type.value}{attempt_str}")
                    logger.info(
                        "[%s] request task=%s prompt_chars=%s attempt=%s candidate=%s",
                        model,
                        task_type.value,
                        len(cache_prompt),
                        attempt + 1,
                        candidate_idx,
                    )
                    response = client.chat.completions.create(**kwargs)
                    choices = getattr(response, "choices", None) or []
                    if not choices or not getattr(choices[0], "message", None):
                        raise RuntimeError(f"[{model}] 返回空 choices，无法解析模型输出")

                    result = choices[0].message.content
                    if not isinstance(result, str) or not result.strip():
                        raise RuntimeError(f"[{model}] 返回空文本或非字符串内容")

                    if self.enable_cache and use_cache:
                        self.cache.set(cache_prompt, cache_model_id, result)

                    logger.info(
                        "[%s] response task=%s result_chars=%s candidate=%s",
                        model,
                        task_type.value,
                        len(result or ""),
                        candidate_idx,
                    )
                    print(f"  ✓ {model} 返回 {len(result or '')} 字符")

                    return result
                except Exception as e:
                    last_exc = e
                    err_str = str(e).lower()
                    auth_markers = ["401", "invalid_api_key", "api key not valid", "incorrect api key", "authentication"]
                    if any(k in err_str for k in auth_markers):
                        self._disable_provider(provider, str(e))
                        logger.error(f"[{model}] 不可重试认证错误，切换候选模型: {e}")
                        break
                    if any(k in err_str for k in ["400", "invalid_request"]):
                        logger.error(f"[{model}] 不可重试错误，切换候选模型: {e}")
                        break
                    wait = 2 ** attempt
                    logger.warning(f"[{model}] 第 {attempt+1}/{max_retries} 次调用失败: {e}，{wait}s 后重试")
                    time.sleep(wait)

            logger.warning("[%s] task=%s 候选模型失败，尝试下一个候选", model, task_type.value)

        logger.error(f"task={task_type.value} 所有候选模型均失败，最后错误: {last_exc}")
        return None


# 全局单例
_client = SmartLLMClient()


def call_llm(
    task_type: TaskType,
    system_prompt: str,
    user_prompt: str,
    **kwargs
) -> Optional[str]:
    """便捷函数 - 调用全局客户端"""
    return _client.call(task_type, system_prompt, user_prompt, **kwargs)
