"""优化后的建筑核心生成器"""
from typing import Dict, Any
from generators.base_generator import BaseGenerator
from core.llm_client import TaskType


class BuildingCoreGenerator(BaseGenerator):
    """附属契约生成器 - 金手指系统"""

    def __init__(self, output_dir: str):
        super().__init__(output_dir, "building_core_generator")

    def get_system_prompt(self) -> str:
        return """你是游戏系统设计师。

【核心原则】
1. 33个建筑核心：生态8个、防御8个、功能9个、能源8个
2. 稀有度：常见12个、稀有14个、传说7个
3. 传说级≥3个与旧日神明相关

【输出要求】
- 只输出合法 JSON
- 每个核心12个字段"""

    def build_user_prompt(self, context: Dict[str, Any]) -> str:
        import json
        bg = context.get("background", {})

        return f"""设计33个建筑核心。

## 背景
{json.dumps(bg, ensure_ascii=False)[:300]}

## 输出格式
{{
  "building_cores": [
    {{
      "名称": "...",
      "类型": "生态/防御/功能/能源",
      "稀有度": "常见/稀有/传说",
      "能力": "...",
      ...（共12个字段）
    }}
  ]
}}"""

    def get_output_filename(self) -> str:
        return "building_cores.json"

    def get_task_type(self) -> TaskType:
        return TaskType.DRAFT

    def _review(self, content):
        from core.critic_agent import CriticAgent
        return CriticAgent().review_building_cores(content)
