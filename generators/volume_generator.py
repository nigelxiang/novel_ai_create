"""优化后的卷大纲生成器"""
from typing import Dict, Any
from generators.base_generator import BaseGenerator
from core.llm_client import TaskType


class VolumeGenerator(BaseGenerator):
    """9卷大纲生成器"""

    def __init__(self, output_dir: str):
        super().__init__(output_dir, "volume_generator")

    def get_system_prompt(self) -> str:
        return """你是网文大纲设计师。

【核心原则】
1. 第1-3卷：底层逆袭，密集爽感
2. 第4-6卷：更大威胁，爽感+悬念
3. 第7-9卷：旧日神明真相，史诗级爽感

【输出要求】
- 只输出合法 JSON
- 9卷，每卷19个字段"""

    def build_user_prompt(self, context: Dict[str, Any]) -> str:
        import json
        return f"""设计9卷大纲。

## 上下文
{json.dumps(context, ensure_ascii=False)[:500]}

## 输出格式
{{
  "volumes": [
    {{
      "卷号": 1,
      "opening_pressure": "...",
      "key_events": ["事件1", "事件2", "事件3"],
      "volume_climax": "...",
      ...（共19个字段）
    }}
  ]
}}"""

    def get_output_filename(self) -> str:
        return "volumes_9.json"

    def get_task_type(self) -> TaskType:
        return TaskType.DRAFT

    def _review(self, content):
        from core.critic_agent import CriticAgent
        return CriticAgent().review_volumes(content)
