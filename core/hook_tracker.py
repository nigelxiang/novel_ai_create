"""伏笔追踪器 - 防止长篇小说伏笔烂尾"""
from typing import Dict, List, Optional
import json
import logging
import os
import tempfile

from config.settings import settings


logger = logging.getLogger(__name__)


class HookTracker:
    """伏笔追踪器 - 自动识别未推进的伏笔"""

    def __init__(self, stale_threshold: int = 10):
        """
        Args:
            stale_threshold: 超过多少章未提及视为 stale
        """
        self.active_hooks: Dict[str, Dict] = {}
        self.stale_threshold = stale_threshold

    def register_hook(self, hook_id: str, description: str, chapter_num: int, priority: str = "MEDIUM"):
        """注册新伏笔"""
        self.active_hooks[hook_id] = {
            "description": description,
            "planted_at": chapter_num,
            "last_mentioned": chapter_num,
            "status": "active",
            "priority": priority
        }

    def update_hook(self, hook_id: str, chapter_num: int):
        """更新伏笔提及"""
        if hook_id in self.active_hooks:
            self.active_hooks[hook_id]["last_mentioned"] = chapter_num

    def resolve_hook(self, hook_id: str, chapter_num: int):
        """标记伏笔已回收"""
        if hook_id in self.active_hooks:
            self.active_hooks[hook_id]["status"] = "resolved"
            self.active_hooks[hook_id]["resolved_at"] = chapter_num

    def get_stale_hooks(self, current_chapter: int) -> List[Dict]:
        """获取超过阈值未推进的伏笔"""
        stale = []
        for hook_id, meta in self.active_hooks.items():
            if meta["status"] == "active":
                gap = current_chapter - meta["last_mentioned"]
                if gap >= self.stale_threshold:
                    stale.append({
                        "hook_id": hook_id,
                        "description": meta["description"],
                        "gap": gap,
                        "priority": "HIGH" if gap >= 20 else meta["priority"]
                    })
        return sorted(stale, key=lambda x: x["gap"], reverse=True)

    def inject_into_prompt(
        self,
        current_chapter: int,
        max_hooks: Optional[int] = None,
        max_desc_len: Optional[int] = None,
    ) -> str:
        """生成伏笔提醒文本，注入到 prompt"""
        stale = self.get_stale_hooks(current_chapter)
        if not stale:
            return ""

        hook_limit = max_hooks or settings.hook_max_prompt_hooks
        desc_limit = max_desc_len or settings.hook_max_desc_chars
        reminder = "\n【⚠️ 伏笔推进提醒】\n以下伏笔已超过 10 章未推进，本章应考虑推进其中至少 1 个：\n"
        for hook in stale[:hook_limit]:
            desc = hook["description"][:desc_limit]
            reminder += f"- {desc} (已 {hook['gap']} 章未提及，优先级: {hook['priority']})\n"
        return reminder

    def save(self, filepath: str):
        """保存到文件"""
        directory = os.path.dirname(filepath) or "."
        os.makedirs(directory, exist_ok=True)
        fd, temp_path = tempfile.mkstemp(prefix="hooks_", suffix=".json", dir=directory)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                json.dump(self.active_hooks, f, ensure_ascii=False, indent=2)
            os.replace(temp_path, filepath)
        finally:
            if os.path.exists(temp_path):
                os.remove(temp_path)

    def load(self, filepath: str) -> bool:
        """从文件加载"""
        try:
            with open(filepath, 'r', encoding='utf-8') as f:
                payload = json.load(f)
        except FileNotFoundError:
            return False
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("伏笔状态加载失败: %s", exc)
            self.active_hooks = {}
            return False

        if not isinstance(payload, dict):
            logger.warning("伏笔状态根节点不是对象，已忽略: %s", filepath)
            self.active_hooks = {}
            return False

        self.active_hooks = payload
        return True
