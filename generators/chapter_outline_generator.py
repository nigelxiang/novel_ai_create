"""章节提纲生成器 - 逐unit生成，每unit固定8章，三层审查"""
import json
import os
from typing import Dict, Any, List, Optional, Tuple

from generators.base_generator import BaseGenerator
from core.llm_client import TaskType


class ChapterOutlineGenerator(BaseGenerator):
    """逐unit生成章节：72 units × 8章 = 576章，三层审查架构"""

    CHAPTERS_PER_UNIT = 8
    UNITS_PER_VOLUME = 8
    VOLUMES_TOTAL = 9
    REVIEW_THRESHOLD = 90
    MAX_RETRIES_L1 = 5   # 第一层：逐unit详细审查重试次数
    MAX_RETRIES_L2 = 3   # 第二层：单卷压缩审查重试次数
    MAX_RETRIES_L3 = 3   # 第三层：全局压缩审查重试次数

    VALID_PACING_TAGS = {"build-up", "escalation", "climax", "cooldown", "twist"}
    CHAPTER_FIELDS = [
        "chapter_num", "unit_num", "volume_num", "title",
        "opening_state", "closing_state", "plot_beats",
        "fun_point", "conflict", "character_actions",
        "closing_hook", "pacing_tag", "word_target"
    ]

    def __init__(self, output_dir: str):
        super().__init__(output_dir, "chapter_outline_generator")

    # ── 抽象方法实现（父类要求）──────────────────────────────────────

    def get_system_prompt(self) -> str:
        return """你是网文章节提纲设计师。

【核心原则】
1. 每个单元固定生成8个章节，不多不少
2. 第一卷第一单元（全局第1单元）的前3章遵守黄金三章：强冲突开篇→金手指登场→第一个大爽点
3. 每章必须包含全部13个字段，缺一不可

【13个字段定义】
1. chapter_num: 本章全局序号（整数，由prompt指定起始值）
2. unit_num: 所属单元全局序号（整数，1-72）
3. volume_num: 所属卷号（整数，1-9）
4. title: 章节标题（2-20字，具体生动）
5. opening_state: 本章开篇的场景或角色状态（必须与上一章closing_state衔接）
6. closing_state: 本章结尾的场景或角色状态（供下一章opening_state使用）
7. plot_beats: 情节节拍列表（3-5个具体事件，字符串数组）
8. fun_point: 本章最大爽点（具体描述，不得为空或敷衍）
9. conflict: 本章核心矛盾或冲突
10. character_actions: 主角及关键角色的行动与决策
11. closing_hook: 章尾悬念钩子（具体、新颖，不重复前章）
12. pacing_tag: 节奏标签，只能是: build-up/escalation/climax/cooldown/twist
13. word_target: 目标字数（整数，2000-3000之间）

【输出要求】
- 只输出合法JSON
- 格式: {"chapters": [...]}
- chapters数组必须包含恰好8个章节对象"""

    def build_user_prompt(self, context: Dict[str, Any]) -> str:
        """父类接口兼容，实际不走此路径"""
        return ""

    def get_output_filename(self) -> str:
        return "chapter_flat.json"

    def get_task_type(self) -> TaskType:
        return TaskType.DRAFT

    def _review(self, content):
        """父类接口兼容"""
        from core.critic_agent import CriticAgent
        return CriticAgent().review_chapters(content)

    # ── 主入口：覆盖父类 generate() ──────────────────────────────────

    def generate(self, context: Optional[Dict[str, Any]] = None, max_retries: int = 5) -> Optional[Dict]:
        context = context or {}
        output_file = os.path.join(self.output_dir, self.get_output_filename())

        if os.path.exists(output_file):
            self.logger.info(f"{self.get_output_filename()} 已存在，跳过生成")
            with open(output_file, 'r', encoding='utf-8') as f:
                return json.load(f)

        units_data = context.get("units", {}).get("units", [])
        if not units_data:
            self.logger.error("缺少 units 数据（context['units']['units']）")
            return None

        characters = context.get("characters", {})
        chars_summary = json.dumps(characters, ensure_ascii=False)[:500]

        # 按卷号分组
        volumes: Dict[int, List[Dict]] = {}
        for unit in units_data:
            vol_num = unit.get("卷号", 1)
            volumes.setdefault(vol_num, []).append(unit)

        # ── 阶段1：逐卷 → 逐unit 生成 + 第一层/第二层审查 ──────────
        all_chapters: List[Dict] = []
        volume_arc_summaries: List[str] = []

        for vol_num in sorted(volumes.keys()):
            vol_cache = self._get_volume_cache_path(vol_num)

            if os.path.exists(vol_cache):
                self.logger.info(f"第{vol_num}卷章节缓存已存在，直接加载")
                with open(vol_cache, 'r', encoding='utf-8') as f:
                    vol_data = json.load(f)
                all_chapters.extend(vol_data.get("chapters", []))
                volume_arc_summaries.append(vol_data.get("arc_summary", f"第{vol_num}卷弧线"))
                continue

            vol_units = sorted(volumes[vol_num], key=lambda u: u.get("单元号", 1))
            vol_chapters: List[Dict] = []
            prev_closing_state = ""

            for unit in vol_units:
                unit_in_vol = unit.get("单元号", 1)
                unit_global_num = (vol_num - 1) * self.UNITS_PER_VOLUME + unit_in_vol
                start_chapter_num = (unit_global_num - 1) * self.CHAPTERS_PER_UNIT + 1
                is_first_unit = (unit_global_num == 1)

                unit_cache = self._get_unit_cache_path(vol_num, unit_in_vol)
                if os.path.exists(unit_cache):
                    self.logger.info(f"  第{vol_num}卷第{unit_in_vol}单元缓存已存在，直接加载")
                    with open(unit_cache, 'r', encoding='utf-8') as f:
                        cached = json.load(f)
                    unit_chapters = cached.get("chapters", [])
                else:
                    self.logger.info(f"  生成第{vol_num}卷第{unit_in_vol}单元（全局第{unit_global_num}单元）...")
                    unit_chapters = self._layer1_review_loop(
                        unit, unit_global_num, vol_num, start_chapter_num,
                        prev_closing_state, chars_summary, is_first_unit
                    )
                    if not unit_chapters:
                        self.logger.error(f"第{vol_num}卷第{unit_in_vol}单元生成失败，中止")
                        return None
                    # 原子写入缓存
                    tmp_path = unit_cache + ".tmp"
                    with open(tmp_path, 'w', encoding='utf-8') as f:
                        json.dump({"chapters": unit_chapters}, f, ensure_ascii=False, indent=2)
                    os.rename(tmp_path, unit_cache)
                    self.logger.info(f"    ✅ 第{vol_num}卷第{unit_in_vol}单元已保存 → {os.path.basename(unit_cache)}")

                if unit_chapters:
                    prev_closing_state = str(unit_chapters[-1].get("closing_state", ""))
                vol_chapters.extend(unit_chapters)
                self.logger.info(f"    第{vol_num}卷第{unit_in_vol}单元完成，共{len(unit_chapters)}章")

            # ── 第二层：单卷压缩审查 ────────────────────────────────
            self.logger.info(f"开始第二层审查（第{vol_num}卷，共{len(vol_chapters)}章）...")
            vol_chapters, arc_summary = self._layer2_review_loop(vol_chapters, vol_num)
            volume_arc_summaries.append(arc_summary)

            tmp_path = vol_cache + ".tmp"
            with open(tmp_path, 'w', encoding='utf-8') as f:
                json.dump({"chapters": vol_chapters, "arc_summary": arc_summary}, f, ensure_ascii=False, indent=2)
            os.rename(tmp_path, vol_cache)
            self.logger.info(f"✅ 第{vol_num}卷已保存（共{len(vol_chapters)}章）→ {os.path.basename(vol_cache)}")

            all_chapters.extend(vol_chapters)

        # ── 阶段2：全局重新编号 ──────────────────────────────────────
        all_chapters = self._renumber_all(all_chapters)
        self.logger.info(f"全局重新编号完成，共{len(all_chapters)}章")

        # ── 阶段3：第三层全局压缩审查 ────────────────────────────────
        self.logger.info(f"开始第三层全局审查（共{len(all_chapters)}章，9卷）...")
        all_chapters = self._layer3_review_loop(all_chapters, volume_arc_summaries)

        # ── 保存最终文件 ──────────────────────────────────────────────
        merged = {"chapters": all_chapters}
        tmp_path = output_file + ".tmp"
        with open(tmp_path, 'w', encoding='utf-8') as f:
            json.dump(merged, f, ensure_ascii=False, indent=2)
        os.rename(tmp_path, output_file)
        self.logger.info(f"✅ {self.get_output_filename()} 生成完成，共{len(all_chapters)}章")
        return merged

    # ── 第一层：逐unit生成 + 详细审查 ────────────────────────────────

    def _layer1_review_loop(
        self, unit: Dict, unit_global_num: int, vol_num: int,
        start_chapter_num: int, prev_closing_state: str,
        chars_summary: str, is_first_unit: bool
    ) -> Optional[List[Dict]]:
        """第一层：生成8章 + 详细审查，最多重试 MAX_RETRIES_L1 次"""
        from core.critic_agent import CriticAgent
        critic = CriticAgent()

        best_chapters: Optional[List[Dict]] = None
        best_score = 0
        suggestion = ""

        for attempt in range(self.MAX_RETRIES_L1):
            self.logger.info(f"    第一层审查 尝试 {attempt + 1}/{self.MAX_RETRIES_L1}")

            user_prompt = self._build_unit_prompt(
                unit, unit_global_num, vol_num, start_chapter_num,
                prev_closing_state, chars_summary, is_first_unit, suggestion
            )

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
                self.logger.warning("    JSON 解析失败")
                suggestion = "上一次，JSON 解析失败，请直接输出能json.loads(result_text)的输出！！！"
                
                continue

            chapters = result_json.get("chapters", [])
            chapters = self._validate_and_fix_chapters(
                chapters, start_chapter_num, unit_global_num, vol_num
            )

            passed, score, suggestion = critic.review_chapters_single_unit(
                chapters, unit, unit_global_num, vol_num
            )
            self.logger.info(f"    第一层: {'✅通过' if passed else '❌未通过'}, 分数: {score}")
            print(f"    第一层审查意见: {suggestion}")

            if score > best_score:
                best_score = score
                best_chapters = chapters

            if passed:
                break

        return best_chapters

    def _build_unit_prompt(
        self, unit: Dict, unit_global_num: int, vol_num: int,
        start_chapter_num: int, prev_closing_state: str,
        chars_summary: str, is_first_unit: bool, suggestion: str = ""
    ) -> str:
        unit_summary = {
            "起": str(unit.get("起", ""))[:100],
            "承": str(unit.get("承", ""))[:100],
            "转": str(unit.get("转", ""))[:100],
            "合": str(unit.get("合", ""))[:100],
            "爽点1": str(unit.get("爽点1", ""))[:80],
            "爽点2": str(unit.get("爽点2", ""))[:80],
            "主角状态": str(unit.get("主角状态", ""))[:80],
            "反派动作": str(unit.get("反派动作", ""))[:80],
            "关键道具": str(unit.get("关键道具", ""))[:60],
            "伏笔": str(unit.get("伏笔", ""))[:60],
        }

        golden_hint = ""
        if is_first_unit:
            golden_hint = """
## ⚠️ 黄金三章要求（仅本单元适用）
- 第1章：强冲突开篇，立刻建立主角的困境和世界危机感
- 第2章：金手指/系统/觉醒登场，关键转折点
- 第3章：第一个大爽点，主角逆袭成功，让读者上钩"""

        prev_hint = ""
        if prev_closing_state:
            prev_hint = f"""
## 上一章结尾状态（本单元第1章 opening_state 必须与此衔接）
{prev_closing_state}"""

        suggestion_hint = ""
        if suggestion:
            suggestion_hint = f"""
## 【上次审查问题，请针对性修改】
{suggestion}"""

        end_num = start_chapter_num + self.CHAPTERS_PER_UNIT - 1
        return f"""为第{vol_num}卷第{unit.get('单元号', '?')}单元（全局第{unit_global_num}单元）生成恰好8个章节提纲。
{golden_hint}
{prev_hint}
## 单元大纲
{json.dumps(unit_summary, ensure_ascii=False)}

## 角色摘要
{chars_summary}

## 章节编号规则
- chapter_num 从 {start_chapter_num} 到 {end_num}（共8章，依次递增）
- unit_num 统一为 {unit_global_num}
- volume_num 统一为 {vol_num}
{suggestion_hint}

## 输出格式（共8章）
{{
  "chapters": [
    {{
      "chapter_num": {start_chapter_num},
      "unit_num": {unit_global_num},
      "volume_num": {vol_num},
      "title": "...",
      "opening_state": "...",
      "closing_state": "...",
      "plot_beats": ["具体事件1", "具体事件2", "具体事件3"],
      "fun_point": "...",
      "conflict": "...",
      "character_actions": "...",
      "closing_hook": "...",
      "pacing_tag": "build-up",
      "word_target": 2500
    }},
    ...（共8章，chapter_num依次递增至{end_num}）
  ]
}}"""

    # ── 第二层：单卷压缩审查 ──────────────────────────────────────────

    def _layer2_review_loop(
        self, vol_chapters: List[Dict], vol_num: int
    ) -> Tuple[List[Dict], str]:
        """第二层：单卷64章压缩审查，返回 (chapters, arc_summary)"""
        from core.critic_agent import CriticAgent
        critic = CriticAgent()

        best_chapters = vol_chapters
        best_score = 0
        arc_summary = f"第{vol_num}卷弧线"

        for attempt in range(self.MAX_RETRIES_L2):
            self.logger.info(f"  第二层审查（第{vol_num}卷）尝试 {attempt + 1}/{self.MAX_RETRIES_L2}")

            passed, score, suggestion, arc = critic.review_chapters_volume(best_chapters, vol_num)
            self.logger.info(f"  第二层: {'✅通过' if passed else '❌未通过'}, 分数: {score}")
            print(f"  第二层审查意见: {suggestion}")

            if arc:
                arc_summary = arc

            if score > best_score:
                best_score = score

            if passed:
                break

            if attempt < self.MAX_RETRIES_L2 - 1 and suggestion:
                fixed = self._fix_chapters_from_suggestion(best_chapters, suggestion, f"第{vol_num}卷")
                if fixed:
                    best_chapters = self._sort_chapters(fixed)

        return best_chapters, arc_summary

    # ── 第三层：全局压缩审查 ──────────────────────────────────────────

    def _layer3_review_loop(
        self, all_chapters: List[Dict], volume_arc_summaries: List[str]
    ) -> List[Dict]:
        """第三层：全书576章全局压缩审查"""
        from core.critic_agent import CriticAgent
        critic = CriticAgent()

        best_chapters = all_chapters
        best_score = 0

        for attempt in range(self.MAX_RETRIES_L3):
            self.logger.info(f"第三层全局审查 尝试 {attempt + 1}/{self.MAX_RETRIES_L3}")

            passed, score, suggestion = critic.review_chapters_merged(best_chapters, volume_arc_summaries)
            self.logger.info(f"第三层: {'✅通过' if passed else '❌未通过'}, 分数: {score}")
            print(f"第三层审查意见: {suggestion}")

            if score > best_score:
                best_score = score

            if passed:
                break

            if attempt < self.MAX_RETRIES_L3 - 1 and suggestion:
                fixed = self._fix_chapters_from_suggestion(best_chapters, suggestion, "全书")
                if fixed and len(fixed) > 0:
                    best_chapters = self._renumber_all(fixed)

        return best_chapters

    # ── 修复方法 ──────────────────────────────────────────────────────

    def _fix_chapters_from_suggestion(
        self, chapters: List[Dict], suggestion: str, scope: str
    ) -> Optional[List[Dict]]:
        """根据审查意见，让LLM对问题章节做局部修改"""
        summary = []
        for c in chapters:
            summary.append({
                "章": c.get("chapter_num"),
                "单元": c.get("unit_num"),
                "标题": c.get("title", ""),
                "爽点": str(c.get("fun_point", ""))[:40],
                "钩子": str(c.get("closing_hook", ""))[:40],
                "节奏": c.get("pacing_tag", ""),
            })

        user_prompt = f"""根据审查意见，对{scope}的章节提纲做局部修改，返回完整JSON。

【审查意见】
{suggestion}

【章节摘要（共{len(chapters)}章）】
{json.dumps(summary, ensure_ascii=False)}

【需修改章节完整数据（截取前4000字）】
{json.dumps(chapters, ensure_ascii=False)[:4000]}

只修改有问题的章节，其余保持不变。必须返回全部{len(chapters)}个章节。
输出：{{"chapters": [...]}}"""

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
            data = json.loads(result_text)
            return data.get("chapters", None)
        except json.JSONDecodeError:
            return None

    # ── 工具方法 ──────────────────────────────────────────────────────

    def _validate_and_fix_chapters(
        self, chapters: List[Dict], start_num: int, unit_num: int, vol_num: int
    ) -> List[Dict]:
        """验证并修复章节字段，强制编号正确，最多取8章"""
        fixed = []
        for i, c in enumerate(chapters[:self.CHAPTERS_PER_UNIT]):
            chapter = dict(c)
            chapter["chapter_num"] = start_num + i
            chapter["unit_num"] = unit_num
            chapter["volume_num"] = vol_num
            if not isinstance(chapter.get("plot_beats"), list):
                chapter["plot_beats"] = [str(chapter.get("plot_beats", "情节待补充"))]
            if chapter.get("pacing_tag") not in self.VALID_PACING_TAGS:
                chapter["pacing_tag"] = "build-up"
            wt = chapter.get("word_target", 2500)
            if not isinstance(wt, int) or wt < 1500 or wt > 4000:
                chapter["word_target"] = 2500
            for field in ["title", "opening_state", "closing_state", "fun_point",
                          "conflict", "character_actions", "closing_hook"]:
                if not chapter.get(field):
                    chapter[field] = f"{field}待补充"
            fixed.append(chapter)
        return fixed

    def _renumber_all(self, chapters: List[Dict]) -> List[Dict]:
        """按 volume_num/unit_num/chapter_num 排序后全局重新编号 1..N"""
        sorted_chapters = sorted(
            chapters,
            key=lambda c: (c.get("volume_num", 99), c.get("unit_num", 999), c.get("chapter_num", 9999))
        )
        for i, c in enumerate(sorted_chapters):
            c["chapter_num"] = i + 1
        return sorted_chapters

    def _sort_chapters(self, chapters: List[Dict]) -> List[Dict]:
        """按 unit_num/chapter_num 排序（不重编号）"""
        return sorted(chapters, key=lambda c: (c.get("unit_num", 999), c.get("chapter_num", 9999)))

    def _get_unit_cache_path(self, vol_num: int, unit_in_vol: int) -> str:
        return os.path.join(self.output_dir, f"chapters_vol_{vol_num}_unit_{unit_in_vol}.json")

    def _get_volume_cache_path(self, vol_num: int) -> str:
        return os.path.join(self.output_dir, f"chapters_vol_{vol_num}.json")
