"""优化后的剧情生成器"""
from typing import Dict, Any
from generators.base_generator import BaseGenerator
from core.llm_client import TaskType


class PlotGenerator(BaseGenerator):
    """故事线索生成器 - 三线剧情设计"""

    def __init__(self, output_dir: str):
        super().__init__(output_dir, "plot_generator")

    def get_system_prompt(self) -> str:
        return """你是专业的网文剧情设计师。

【核心原则】
1. 主线：5-6个阶段，每阶段2个爽点，终极目标清晰
2. 支线：完整的"被嘲讽→获得资源→反手碾压"循环
3. 暗线：揭示旧日神明真相，每次揭示产生世界级影响

【输出要求】
- 只输出合法 JSON
- 主线/支线/暗线结构清晰
- 每条线索都有具体场景"""

    def build_user_prompt(self, context: Dict[str, Any]) -> str:
        background = context.get("background", {})
        return f"""基于世界观设计三线剧情。

## 世界观背景
{self._format_context(background)}

## 输出 JSON 格式
{{
  "主线": [
    {{"阶段": "第一阶段", "目标": "...", "爽点": ["爽点1", "爽点2"]}},
    ...
  ],
  "支线": [
    {{"名称": "支线1", "起因": "...", "过程": "...", "结果": "..."}}
  ],
  "暗线": [
    {{"线索": "暗线1", "揭示时机": "...", "影响": "..."}}
  ]
}}

请输出完整 JSON："""

    def get_output_filename(self) -> str:
        return "plot.json"

    def get_task_type(self) -> TaskType:
        return TaskType.DRAFT

    def _review(self, content: Dict) -> tuple:
        """剧情专用质检"""
        from core.critic_agent import CriticAgent
        critic = CriticAgent()
        return critic.review_plot(content)

    def _format_context(self, data: Dict) -> str:
        """格式化上下文数据"""
        import json
        return json.dumps(data, ensure_ascii=False, indent=2)
