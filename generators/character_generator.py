"""优化后的角色生成器"""
from typing import Dict, Any
from generators.base_generator import BaseGenerator
from core.llm_client import TaskType


class CharacterGenerator(BaseGenerator):
    """主要人物生成器"""

    def __init__(self, output_dir: str):
        super().__init__(output_dir, "character_generator")

    def get_system_prompt(self) -> str:
        return """你是专业的角色设计师。

【核心原则】
1. 主角：杀伐果断，有3个具体屈辱经历
2. 反派：权力压制型 + 嘲讽竞争型
3. 盟友：独立目标，至少1个女性

[必须满足]
【审核标准】
1. 主角有3个具体屈辱经历
2. 反派嚣张具体 
3. 盟友有独立目标 
4. 角色关系网清晰 
【输出要求】
- 只输出合法 JSON
- 10个人物，每个17个字段"""

    def build_user_prompt(self, context: Dict[str, Any]) -> str:
        import json
        bg = context.get("background", {})
        plot = context.get("plot", {})

        return f"""设计10个主要人物。

## 背景
{json.dumps(bg, ensure_ascii=False)[:300]}

## 剧情
{json.dumps(plot, ensure_ascii=False)[:300]}

## 输出格式
{{
  "characters": [
    {{
      "姓名": "...",
      "职业": "...",
      "性格": "...",
      "关键场景": "...",
      ...（共17个字段）
    }}
  ]
}}"""

    def get_output_filename(self) -> str:
        return "characters.json"

    def get_task_type(self) -> TaskType:
        return TaskType.DRAFT

    def _review(self, content: Dict) -> tuple:
        """角色专用质检"""
        from core.critic_agent import CriticAgent
        critic = CriticAgent()
        return critic.review_characters(content)
