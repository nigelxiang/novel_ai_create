"""优化后的背景生成器"""
from typing import Dict, Any
from generators.base_generator import BaseGenerator
from core.llm_client import TaskType


class BackgroundGenerator(BaseGenerator):
    """世界观背景生成器"""

    def __init__(self, output_dir: str):
        super().__init__(output_dir, "background_generator")

    def get_system_prompt(self) -> str:
        return """你是一位专业的小说世界观设计师。

【核心原则】
1. 爽感优先：主要矛盾必须是具体的、可视化的屈辱场景
2. 力量体系清晰：等级表、职业对比、社会地位差异明确
3. 危机感强烈：当前时代危机要有紧迫性

【输出要求】
- 只输出合法 JSON，不要任何注释
- 所有字段必须填写，不能为空
- 描述要具体，避免抽象概念"""

    def build_user_prompt(self, context: Dict[str, Any]) -> str:
        return """请设计小说《身为低阶建造师，却修出旧日神明》的世界观背景。

## 核心设定
- 主角职业：低阶建造师（被轻视的职业）
- 核心冲突：低阶 vs 高阶的社会压迫
- 金手指：建筑核心系统（可召唤旧日神明建筑）

## 输出 JSON 格式
{
  "世界名称": "...",
  "主要矛盾或冲突": "具体的屈辱场景描述",
  "力量体系": {
    "等级表": [...],
    "职业对比": "低阶建造师 vs 高阶建造师的具体差距",
    "社会地位": "低阶建造师的生存困境"
  },
  "政治与经济体系": "...",
  "当前时代危机": "安全区收缩速度、诡异威胁等级",
  "世界运行规律": "旧日神明暗示",
  ...（其他字段）
}

请输出完整 JSON："""

    def get_output_filename(self) -> str:
        return "background.json"

    def get_task_type(self) -> TaskType:
        return TaskType.DRAFT  # 使用 DRAFT 任务类型

    def _review(self, content: Dict) -> tuple:
        """背景专用质检"""
        from core.critic_agent import CriticAgent
        critic = CriticAgent()
        return critic.review_background(content)
