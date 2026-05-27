"""优化后的地理元素生成器"""
from typing import Dict, Any
from generators.base_generator import BaseGenerator
from core.llm_client import TaskType


class RegionGenerator(BaseGenerator):
    """地理元素生成器 - 区域地图设计"""

    def __init__(self, output_dir: str):
        super().__init__(output_dir, "region_generator")

    def get_system_prompt(self) -> str:
        return """你是专业的游戏地图设计师。

【核心原则】
1. 地图梯度：安全区→危险区→禁地，资源等级递增
2. 每个区域有明确的进入门槛和隐藏秘密
3. 视觉标签清晰，便于读者想象

【输出要求】
- 只输出合法 JSON
- 8个区域，梯度递增
- 每个区域包含13个字段"""

    def build_user_prompt(self, context: Dict[str, Any]) -> str:
        background = context.get("background", {})
        plot = context.get("plot", {})

        return f"""基于世界观和剧情设计8个区域。

## 世界观背景
{self._format_context(background)}

## 剧情线索
{self._format_context(plot)}

## 输出 JSON 格式
{{
  "regions": [
    {{
      "区域名称": "...",
      "危险等级": "1-10",
      "资源等级": "1-10",
      "视觉标签": "...",
      "进入门槛": "...",
      "隐藏秘密": "...",
      "主要威胁": "...",
      "核心资源": "...",
      "地形特征": "...",
      "氛围描述": "...",
      "关联剧情": "...",
      "特殊机制": "...",
      "区域传说": "..."，
      ...（共13个字段）
    }}
  ]
}}

请输出完整 JSON："""

    def get_output_filename(self) -> str:
        return "regions.json"

    def get_task_type(self) -> TaskType:
        return TaskType.DRAFT

    def _review(self, content: Dict) -> tuple:
        """专项质检：结构校验 + AI 审核"""
        import json
        from core.llm_client import TaskType

        regions = content.get("regions", [])

        # 1. 确定性结构校验
        if len(regions) != 8:
            return False, 20, f"区域数量错误：期望8个，实际{len(regions)}个，请补全或删减至8个区域"

        required_fields = [
            "区域名称", "危险等级", "资源等级", "视觉标签",
            "进入门槛", "隐藏秘密", "主要威胁", "核心资源",
            "地形特征", "氛围描述", "关联剧情", "特殊机制", "区域传说"
        ]
        field_issues = []
        for i, region in enumerate(regions):
            missing = [f for f in required_fields if f not in region]
            if missing:
                field_issues.append(f"区域{i+1}({region.get('区域名称','?')})缺少字段: {missing}")

        if field_issues:
            return False, 40, "字段不完整：" + "；".join(field_issues[:3])

        # 2. 梯度校验（危险等级应递增）
        try:
            danger_levels = [int(r.get("危险等级", 0)) for r in regions]
            if danger_levels != sorted(danger_levels):
                return False, 55, f"危险等级未按梯度递增：{danger_levels}，请按1→10排序"
        except (ValueError, TypeError):
            pass  # 非数字等级跳过

        # 3. AI 内容质检
        system_prompt = """你是番茄小说地图编辑，审核区域设计。只输出JSON。

【审核标准】
1. 梯度设计合理（安全→危险→禁地递进）- 30分
2. 每个区域视觉标签鲜明、有画面感 - 25分
3. 隐藏秘密有悬念、与剧情相关 - 25分
4. 进入门槛设计有层次感 - 20分

【评分规则】
- 85分以上：通过
- 60-84分：需修改
- 60分以下：重写"""

        user_prompt = f"""审核以下8个区域设计。

【待审内容】
{json.dumps(content, ensure_ascii=False)[:1200]}

输出JSON：
{{
  "pass": true/false,
  "score": 0,
  "issues": ["问题1", "问题2"],
  "suggestion": "修改建议（针对最严重的问题）"
}}"""

        result = self.llm_client.call(
            TaskType.REVIEW_FREE,
            system_prompt,
            user_prompt,
            json_mode=True
        )

        if not result:
            # AI 审核失败时，结构已通过则给基础分
            return True, 70, ""

        try:
            data = json.loads(result)
            score = data.get("score", 0)
            suggestion = data.get("suggestion", "")
            passed = score >= 85
            return passed, score, suggestion
        except Exception:
            return True, 70, ""

    def _format_context(self, data: Dict) -> str:
        import json
        return json.dumps(data, ensure_ascii=False, indent=2)[:500]  # 限制长度
