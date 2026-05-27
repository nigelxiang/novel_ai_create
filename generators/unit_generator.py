"""单元生成器 - 逐卷生成，每卷8个单元，共72个"""
import json
import os
from typing import Dict, Any, List, Optional

from generators.base_generator import BaseGenerator
from core.llm_client import TaskType


class UnitGenerator(BaseGenerator):
    """逐卷生成单元：9卷×8单元=72单元"""

    UNITS_PER_VOLUME = 8

    def __init__(self, output_dir: str):
        super().__init__(output_dir, "unit_generator")

    # ── 抽象方法实现（父类要求）──────────────────────────────────────

    def get_system_prompt(self) -> str:
        return """你是网文单元设计师。

【核心原则】
1. 每单元起承转合：危机→机缘→爆发→震惊
2. 每单元≥2个爽点
3. 第一卷第一单元遵守黄金三章

【输出要求】
- 只输出合法 JSON
- 每次只生成1卷的8个单元"""

    def build_user_prompt(self, context: Dict[str, Any]) -> str:
        """父类接口兼容，实际不走此路径"""
        return ""

    def get_output_filename(self) -> str:
        return "units_9x8.json"

    def get_task_type(self) -> TaskType:
        return TaskType.DRAFT

    def _review(self, content):
        from core.critic_agent import CriticAgent
        return CriticAgent().review_units(content)

    # ── 主入口：覆盖父类 generate() ──────────────────────────────────

    def generate(self, context: Optional[Dict[str, Any]] = None, max_retries: int = 5) -> Optional[Dict]:
        context = context or {}
        output_file = os.path.join(self.output_dir, self.get_output_filename())

        # 最终文件已存在则直接返回
        if os.path.exists(output_file):
            self.logger.info(f"{self.get_output_filename()} 已存在，跳过生成")
            with open(output_file, 'r', encoding='utf-8') as f:
                return json.load(f)
        print(context)
        print("开始生成单元文件...")
        # print(context.get("volumes_9", {}))

        # import time
        # time.sleep(1000)  # 短暂等待，确保前置文件写
        volumes = context.get("volumes", {}).get("volumes", [])

        if not volumes:
            self.logger.error("缺少 volumes 数据")
            return None

        # ── 阶段1：逐卷生成 ──────────────────────────────────────────
        all_units: List[Dict] = []
        prev_last_unit: Optional[Dict] = None  # 上一卷最后一个单元，用于衔接

        for vol in volumes:
            vol_num = vol["卷号"]
            print(f"开始生成第{vol_num}卷单元...")
            print(vol)

            cache_file = os.path.join(self.output_dir, f"units_vol_{vol_num}.json")

            if os.path.exists(cache_file):
                self.logger.info(f"  第{vol_num}卷单元已存在，直接加载")
                with open(cache_file, 'r', encoding='utf-8') as f:
                    vol_data = json.load(f)
                vol_units = vol_data.get("units", [])
            else:
                vol_units = self._generate_single_volume(vol, prev_last_unit, max_retries)
                if not vol_units:
                    self.logger.error(f"第{vol_num}卷单元生成失败，中止")
                    return None
                with open(cache_file, 'w', encoding='utf-8') as f:
                    json.dump({"units": vol_units}, f, ensure_ascii=False, indent=2)
                self.logger.info(f"  ✅ 第{vol_num}卷单元已保存 → units_vol_{vol_num}.json")


            print(f"第{vol_num}卷单元生成完成，共{len(vol_units)}个单元")
            print(vol_units)
            all_units.extend(vol_units)
            prev_last_unit = vol_units[-1] if vol_units else None
        # ── 阶段2：合并 ──────────────────────────────────────────────
        merged = {"units": all_units}
        self.logger.info(f"合并完成，共 {len(all_units)} 个单元")

        # ── 阶段3：合并后整体质检+修改 ───────────────────────────────
        merged = self._review_and_fix_merged(merged, max_retries=3)

        # ── 保存最终文件 ──────────────────────────────────────────────
        with open(output_file, 'w', encoding='utf-8') as f:
            json.dump(merged, f, ensure_ascii=False, indent=2)
        self.logger.info(f"✅ {self.get_output_filename()} 生成完成")
        return merged

    # ── 私有方法 ──────────────────────────────────────────────────────

    def _build_volume_prompt(self, vol: Dict, prev_last_unit: Optional[Dict]) -> str:
        vol_num = vol["卷号"]
        prev_hint = ""
        if prev_last_unit:
            prev_hint = f"\n## 上一卷最后一个单元的‘合’（用于衔接）\n{prev_last_unit.get('合', '')}\n"

        return f"""为第{vol_num}卷生成{self.UNITS_PER_VOLUME}个单元。
{prev_hint}
## 本卷大纲
{json.dumps(vol, ensure_ascii=False)}

## 输出格式
{{
  "units": [
    {{
      "卷号": {vol_num},
      "单元号": 1,
      "起": "...",
      "承": "...",
      "转": "...",
      "合": "...",
      "爽点1": "...",
      "爽点2": "...",
      "主角状态": "...",
      "反派动作": "...",
      "关键道具": "...",
      "伏笔": "...",
      "字数目标": 8000
    }},
    ...（共{self.UNITS_PER_VOLUME}个单元）
  ]
}}"""

    def _generate_single_volume(self, vol: Dict, prev_last_unit: Optional[Dict], max_retries: int) -> Optional[List[Dict]]:
        """生成单卷的8个单元（带逐卷质检重试）"""
        from core.critic_agent import CriticAgent
        critic = CriticAgent()
        vol_num = vol["卷号"]

        best_units = None
        best_score = 0
        suggestion = ""

        for attempt in range(max_retries):
            self.logger.info(f"  第{vol_num}卷 尝试 {attempt + 1}/{max_retries}")

            user_prompt = self._build_volume_prompt(vol, prev_last_unit)
            if attempt > 0 and suggestion:
                user_prompt += f"\n\n【上次质检问题】\n{suggestion}\n请针对性修改。"

            result_text = self.llm_client.call(
                self.get_task_type(),
                self.get_system_prompt(),
                user_prompt,
                json_mode=True,
                max_retries=1
            )
            if not result_text:
                continue

            try:
                result_json = json.loads(result_text)
            except json.JSONDecodeError:
                self.logger.warning(f"  第{vol_num}卷 JSON解析失败")
                continue

            passed, score, suggestion = critic.review_units_single_volume(result_json, vol_num)
            self.logger.info(f"  第{vol_num}卷质检: {'✅通过' if passed else '❌未通过'}, 分数: {score}")
            print(f"  第{vol_num}卷质检意见: {suggestion}")
            if score > best_score:
                best_score = score
                best_units = result_json.get("units", [])

            if passed:
                break

        return best_units

    def _review_and_fix_merged(self, merged: Dict, max_retries: int) -> Dict:
        """对合并后的72个单元进行整体质检，不通过则让LLM局部修改"""
        from core.critic_agent import CriticAgent
        critic = CriticAgent()

        best_merged = merged
        best_score = 0

        for attempt in range(max_retries):
            self.logger.info(f"  整体质检 尝试 {attempt + 1}/{max_retries}")

            passed, score, suggestion = critic.review_units(best_merged)
            self.logger.info(f"  整体质检: {'✅通过' if passed else '❌未通过'}, 分数: {score}")

            if score > best_score:
                best_score = score

            if passed:
                break

            if attempt < max_retries - 1 and suggestion:
                fixed = self._fix_merged_units(best_merged, suggestion)
                if fixed:
                    best_merged = fixed

        return best_merged

    def _fix_merged_units(self, merged: Dict, suggestion: str) -> Optional[Dict]:
        """根据质检意见，让LLM对72个单元做局部修改"""
        units_summary = []
        for u in merged.get("units", []):
            units_summary.append({
                "卷号": u.get("卷号"),
                "单元号": u.get("单元号"),
                "合": u.get("合", "")[:60],
                "起": u.get("起", "")[:60]
            })

        user_prompt = f"""根据质检意见，对以下72个单元做局部修改，返回完整修改后的JSON。

【质检意见】
{suggestion}

【当前单元摘要（卷号/单元号/合/起）】
{json.dumps(units_summary, ensure_ascii=False)}

【完整单元数据】
{json.dumps(merged, ensure_ascii=False)[:6000]}

只修改有问题的单元，其余保持不变。输出完整JSON：
{{"units": [...]}}"""

        result_text = self.llm_client.call(
            self.get_task_type(),
            self.get_system_prompt(),
            user_prompt,
            json_mode=True,
            max_retries=1
        )
        if not result_text:
            return None
        try:
            return json.loads(result_text)
        except json.JSONDecodeError:
            return None
