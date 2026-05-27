"""质检Agent - 为前置生成提供质量检查"""
from typing import Dict, Tuple
import json
import re
from core.llm_client import SmartLLMClient, TaskType


def _parse_json_safe(text: str) -> Dict:
    """解析JSON，兼容模型返回 markdown 代码块的情况"""
    stripped = (text or "").strip()
    if not stripped:
        raise ValueError("响应为空，无法提取 JSON")

    candidates = [stripped]
    candidates.extend(match.group(1).strip() for match in re.finditer(r"```(?:json)?\s*([\s\S]+?)\s*```", stripped))
    decoder = json.JSONDecoder()

    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass

        for idx, char in enumerate(candidate):
            if char != "{":
                continue
            try:
                parsed, _ = decoder.raw_decode(candidate[idx:])
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict):
                return parsed

    raise ValueError(f"无法从响应中提取JSON: {stripped[:200]}")


class CriticAgent:
    """质检Agent - 针对不同生成步骤的质检"""

    def __init__(self):
        self.llm_client = SmartLLMClient()

    def review_background(self, content: Dict) -> Tuple[bool, int, str]:
        """
        审核背景生成

        Returns:
            (是否通过, 分数, 修改意见)
        """
        system_prompt = """你是番茄小说编辑，审核世界观背景。只输出JSON。

【审核标准】
1. 主要矛盾必须具体（有场景、有对话、有画面）- 30分
2. 力量体系清晰（等级表、职业对比明确）- 25分
3. 危机感强烈（紧迫性、威胁等级）- 20分
4. 金手指设定合理 - 15分
5. JSON格式完整 - 10分

【评分规则】
- 80分以上：通过
- 60-79分：需修改
- 60分以下：重写"""

        user_prompt = f"""审核以下背景设定。

【待审内容】
{json.dumps(content, ensure_ascii=False)[:800]}

输出JSON：
{{
  "pass": true/false,
  "score": 60,
  "issues": ["问题1", "问题2"],
  "suggestion": "修改建议（简短）"
}}"""

        result = self.llm_client.call(
            TaskType.REVIEW_FREE,
            system_prompt,
            user_prompt,
            json_mode=True
        )

        if not result:
            return False, 0, "审核失败"

        try:
            data = _parse_json_safe(result)
            score = data.get("score", 0)
            suggestion = data.get("suggestion", "")
            # 强制按分数判断（80分以上通过）
            passed = score >= 80
            return passed, score, suggestion
        except:
            return False, 0, "JSON解析失败"

    def review_plot(self, content: Dict) -> Tuple[bool, int, str]:
        """审核剧情设计"""
        system_prompt = """你是番茄小说编辑，审核剧情设计。只输出JSON。

【审核标准】
1. 主线目标清晰，每阶段有爽点 - 35分
2. 支线完整（嘲讽→资源→碾压）- 30分
3. 暗线有悬念，揭示有冲击力 - 25分
4. JSON格式完整 - 10分

【评分规则】
- 93分以上：通过
- 60-92分：需修改
- 60分以下：重写

"""


        user_prompt = f"""审核剧情设计。

【待审内容】
{json.dumps(content, ensure_ascii=False)[:800]}

输出JSON：
{{
  "pass": true/false,
  "score": 60,
  "issues": ["问题1", "问题2"],
  "suggestion": "建议修改"
}}"""

        result = self.llm_client.call(TaskType.REVIEW_FREE, system_prompt, user_prompt, json_mode=True)
        if not result:
            return False, 0, "审核失败"
        try:
            data = _parse_json_safe(result)
            score = data.get("score", 0)
            suggestion = data.get("suggestion", "")
            # 强制按分数判断（93分以上通过）
            passed = score >= 93

            return passed, score, suggestion
        except:
            return False, 0, "JSON解析失败"

    def review_characters(self, content: Dict) -> Tuple[bool, int, str]:
        """审核角色设计"""
        system_prompt = """你是番茄小说编辑，审核角色设计。只输出JSON。

【审核标准】
1. 主角有3个具体屈辱经历 - 30分
2. 反派嚣张具体 - 25分
3. 盟友有独立目标 - 20分
4. 角色关系网清晰 - 15分
5. JSON格式完整 - 10分

【评分规则】


- 90分以上：通过
- 60-89分：需修改
- 60分以下：重写

"""

        user_prompt = f"""审核角色设计。

【待审内容】
{json.dumps(content, ensure_ascii=False)[:800]}

输出JSON：
{{
  "pass": true/false,
  "score": 60,
  "issues": ["问题1", "问题2"],
  "suggestion": "建议修改(能有针对性地指出问题所在，创造性地提出修改建议)"
}}"""

        result = self.llm_client.call(TaskType.REVIEW_FREE, system_prompt, user_prompt, json_mode=True)
        if not result:
            return False, 0, "审核失败"
        try:
            data = _parse_json_safe(result)
            score = data.get("score", 0)
            suggestion = data.get("suggestion", "")
            # 强制按分数判断（90分以上通过）
            passed = score >= 90
            return passed, score, suggestion
        except:
            return False, 0, "JSON解析失败"

    def review_building_cores(self, content: Dict) -> Tuple[bool, int, str]:
        """审核建筑核心设计"""
        system_prompt = """你是游戏系统设计师兼番茄小说编辑，审核建筑核心设定。只输出JSON。

【审核标准】
1. 数量正确：生态8、防御8、功能9、能源8，共33个 - 30分
2. 稀有度分布：常见12、稀有14、传说7 - 25分
3. 传说级≥3个与旧日神明相关 - 20分
4. 每个核心能力描述具体、有爽感 - 15分
5. JSON格式完整，每核心12个字段 - 10分

【评分规则】
- 85分以上：通过
- 60-84分：需修改
- 60分以下：重写"""

        user_prompt = f"""审核建筑核心设定。

【待审内容】
{json.dumps(content, ensure_ascii=False)[:1200]}

输出JSON：
{{
  "pass": true/false,
  "score": 60,
  "issues": ["问题1", "问题2"],
  "suggestion": "建议修改，需要针对性指出核心数量、稀有度分布、传说级核心设定等方面的问题，能创造性地提出修改建议。意见能明显提升核心设定的合理性和爽感。"
}}"""

        result = self.llm_client.call(TaskType.REVIEW_FREE, system_prompt, user_prompt, json_mode=True)
        if not result:
            return False, 0, "审核失败"
        try:
            data = _parse_json_safe(result)
            score = data.get("score", 0)
            suggestion = data.get("suggestion", "")
            passed = score >= 85
            return passed, score, suggestion
        except:
            return False, 0, "JSON解析失败"

    def review_volumes(self, content: Dict) -> Tuple[bool, int, str]:
        """审核9卷大纲，重点检查卷间连贯性"""
        volumes = content.get("volumes", [])
        # 构建相邻卷摘要用于连贯性检查
        adjacency_pairs = []
        for i in range(len(volumes) - 1):
            v_cur = volumes[i]
            v_next = volumes[i + 1]
            adjacency_pairs.append({
                "当前卷": f"第{v_cur.get('卷号', i+1)}卷 高潮: {str(v_cur.get('volume_climax', ''))[:80]}",
                "下一卷": f"第{v_next.get('卷号', i+2)}卷 开篇压力: {str(v_next.get('opening_pressure', ''))[:80]}"
            })

        system_prompt = """你是番茄小说编辑，审核9卷大纲。只输出JSON。

【审核标准】
1. 卷间连贯性：每卷结尾与下一卷开篇自然衔接，无断层 - 35分
2. 整体节奏：1-3卷底层逆袭→4-6卷更大威胁→7-9卷旧日神明真相 - 30分
3. 每卷有明确高潮和爽点 - 20分
4. JSON格式完整，每卷19个字段 - 15分

【评分规则】
- 88分以上：通过
- 60-87分：需修改
- 60分以下：重写"""

        user_prompt = f"""审核9卷大纲连贯性。

【相邻卷衔接摘要】
{json.dumps(adjacency_pairs, ensure_ascii=False)}

【完整大纲（截取）】
{json.dumps(content, ensure_ascii=False)[:1000]}

输出JSON：
{{
  "pass": true/false,
  "score": 60,
  "issues": ["问题1（指明哪两卷之间断层）", "问题2"],
  "suggestion": "建议修改（指出具体断层位置和修改方向，创造性给出具体的修改意见）"
}}"""

        result = self.llm_client.call(TaskType.REVIEW_FREE, system_prompt, user_prompt, json_mode=True)
        if not result:
            return False, 0, "审核失败"
        try:
            data = _parse_json_safe(result)
            score = data.get("score", 0)
            suggestion = data.get("suggestion", "")
            passed = score >= 88
            return passed, score, suggestion
        except:
            return False, 0, "JSON解析失败"

    def review_units_single_volume(self, content: Dict, vol_num: int) -> Tuple[bool, int, str]:
        """审核单卷8个单元，检查卷内连贯性"""
        units = content.get("units", [])
        adjacency_issues = []
        for i in range(len(units) - 1):
            u_cur = units[i]
            u_next = units[i + 1]
            adjacency_issues.append({
                "类型": "单元衔接",
                "当前": f"第{u_cur.get('单元号')}单元 合: {str(u_cur.get('合', ''))[:60]}",
                "下一": f"第{u_next.get('单元号')}单元 起: {str(u_next.get('起', ''))[:60]}"
            })

        system_prompt = """你是番茄小说编辑，审核单卷单元设计。只输出JSON。

【审核标准】
1. 单元间连贯性：每单元"合"与下一单元"起"自然衔接 - 35分
2. 每单元起承转合完整，≥2个爽点 - 30分
3. 第一卷第一单元遵守黄金三章节奏（仅第1卷适用）- 20分
4. JSON格式完整，共8个单元每个13个字段 - 15分

【评分规则】
- 85分以上：通过
- 60-84分：需修改
- 60分以下：重写"""

        user_prompt = f"""审核第{vol_num}卷单元连贯性。

【关键衔接点摘要】
{json.dumps(adjacency_issues, ensure_ascii=False)}

【单元数量】共{len(units)}个

输出JSON：
{{
  "pass": true/false,
  "score": 60,
  "issues": ["问题1（指明哪个单元断层）", "问题2"],
  "suggestion": "建议修改（指出具体断层位置和修改方向，创造性给出具体的修改意见）"
}}"""

        result = self.llm_client.call(TaskType.REVIEW_FREE, system_prompt, user_prompt, json_mode=True)
        if not result:
            return False, 0, "审核失败"
        try:
            data = _parse_json_safe(result)
            score = data.get("score", 0)
            suggestion = data.get("suggestion", "")
            passed = score >= 85
            return passed, score, suggestion
        except:
            return False, 0, "JSON解析失败"

    def review_units(self, content: Dict) -> Tuple[bool, int, str]:
        """审核72单元，重点检查单元间连贯性"""
        units = content.get("units", [])
        # 抽取相邻单元的衔接点（卷末→卷首 + 单元内相邻）
        adjacency_issues = []
        for i in range(len(units) - 1):
            u_cur = units[i]
            u_next = units[i + 1]
            # 重点检查卷边界
            if u_cur.get("单元号") == 8 and u_next.get("单元号") == 1:
                adjacency_issues.append({
                    "类型": "卷边界",
                    "当前": f"第{u_cur.get('卷号')}卷第8单元 合: {str(u_cur.get('合', ''))[:60]}",
                    "下一": f"第{u_next.get('卷号')}卷第1单元 起: {str(u_next.get('起', ''))[:60]}"
                })
            elif i % 8 == 0 or i % 4 == 0:  # 采样检查
                adjacency_issues.append({
                    "类型": "单元衔接",
                    "当前": f"第{u_cur.get('卷号')}卷第{u_cur.get('单元号')}单元 合: {str(u_cur.get('合', ''))[:50]}",
                    "下一": f"第{u_next.get('卷号')}卷第{u_next.get('单元号')}单元 起: {str(u_next.get('起', ''))[:50]}"
                })

        system_prompt = """你是番茄小说编辑，审核72单元设计。只输出JSON。

【审核标准】
1. 单元间连贯性：每单元"合"与下一单元"起"自然衔接，尤其卷边界 - 35分
2. 每单元起承转合完整，≥2个爽点 - 30分
3. 第一卷第一单元遵守黄金三章节奏 - 20分
4. JSON格式完整，共72个单元每个13个字段 - 15分

【评分规则】
- 85分以上：通过
- 60-84分：需修改
- 60分以下：重写"""

        user_prompt = f"""审核72单元连贯性。

【关键衔接点摘要】
{json.dumps(adjacency_issues, ensure_ascii=False)}

【单元数量】共{len(units)}个

输出JSON：
{{
  "pass": true/false,
  "score": 60,
  "issues": ["问题1（指明哪个单元断层）", "问题2"],
  "suggestion": "建议修改（指出具体断层位置和修改方向，创造性给出具体的修改意见）"
}}"""

        result = self.llm_client.call(TaskType.REVIEW_FREE, system_prompt, user_prompt, json_mode=True)
        if not result:
            return False, 0, "审核失败"
        try:
            data = _parse_json_safe(result)
            score = data.get("score", 0)
            suggestion = data.get("suggestion", "")
            passed = score >= 85
            return passed, score, suggestion
        except:
            return False, 0, "JSON解析失败"

    def review_chapters(self, content: Dict) -> Tuple[bool, int, str]:
        """审核章节提纲，重点检查章节间连贯性"""
        chapters = content.get("chapters", [])
        # 抽取相邻章节的衔接点
        adjacency_pairs = []
        for i in range(len(chapters) - 1):
            c_cur = chapters[i]
            c_next = chapters[i + 1]
            # 每隔几章采样，避免 prompt 过长
            if i < 5 or i % 9 == 0 or i % 9 == 8:
                adjacency_pairs.append({
                    "当前章": f"第{c_cur.get('chapter_num')}章《{c_cur.get('title', '')}》结尾状态: {str(c_cur.get('opening_state', ''))[:60]}",
                    "下一章": f"第{c_next.get('chapter_num')}章《{c_next.get('title', '')}》开篇状态: {str(c_next.get('opening_state', ''))[:60]}"
                })

        system_prompt = """你是番茄小说编辑，审核章节提纲。只输出JSON。

【审核标准】
1. 章节间连贯性：每章结尾状态与下一章开篇状态自然衔接，无跳跃 - 40分
2. 黄金三章（第1-3章）：强冲突开篇、金手指登场、第一个爽点 - 25分
3. 每章有明确情节节拍(plot_beats)和钩子 - 20分
4. JSON格式完整，每章11个字段 - 15分

【评分规则】
- 85分以上：通过
- 60-84分：需修改
- 60分以下：重写"""

        user_prompt = f"""审核章节提纲连贯性。

【关键章节衔接摘要】
{json.dumps(adjacency_pairs, ensure_ascii=False)}

【章节总数】共{len(chapters)}章

输出JSON：
{{
  "pass": true/false,
  "score": 60,
  "issues": ["问题1（指明第几章到第几章断层）", "问题2"],
  "suggestion": "建议修改（指出具体断层位置和修改方向，创造性给出具体的修改意见）"
}}"""

        result = self.llm_client.call(TaskType.REVIEW_FREE, system_prompt, user_prompt, json_mode=True)
        if not result:
            return False, 0, "审核失败"
        try:
            data = _parse_json_safe(result)
            score = data.get("score", 0)
            suggestion = data.get("suggestion", "")
            passed = score >= 85
            return passed, score, suggestion
        except:
            return False, 0, "JSON解析失败"

    def review_chapters_single_unit(self, chapters: list, unit_data: Dict, unit_global_num: int = 1, vol_num: int = 1) -> Tuple[bool, int, str]:
        """第一层：审核单unit生成的8个章节（阈值90分）"""
        # Build closing_state → opening_state transition chain
        transitions = []
        for i in range(len(chapters) - 1):
            c_cur = chapters[i]
            c_next = chapters[i + 1]
            transitions.append({
                "当前": f"第{c_cur.get('chapter_num')}章《{c_cur.get('title','')}》 closing: {str(c_cur.get('closing_state',''))[:60]}",
                "下一": f"第{c_next.get('chapter_num')}章《{c_next.get('title','')}》 opening: {str(c_next.get('opening_state',''))[:60]}"
            })

        unit_summary = {
            "起": str(unit_data.get("起", ""))[:80],
            "承": str(unit_data.get("承", ""))[:80],
            "转": str(unit_data.get("转", ""))[:80],
            "合": str(unit_data.get("合", ""))[:80],
            "爽点1": str(unit_data.get("爽点1", ""))[:60],
            "爽点2": str(unit_data.get("爽点2", ""))[:60],
        }

        fun_points = [str(c.get("fun_point", ""))[:40] for c in chapters]
        hooks = [str(c.get("closing_hook", ""))[:40] for c in chapters]
        pacing_tags = [c.get("pacing_tag", "") for c in chapters]
        is_golden = (unit_global_num == 1)
        golden_note = "【本单元适用黄金三章】第1-3章必须：强冲突→金手指登场→第一大爽点" if is_golden else "【非第一单元，黄金三章维度自动满分10分】"

        system_prompt = """你是番茄小说编辑，审核单元章节提纲（第一层详细审查）。只输出JSON。

【10个评分维度，合计100分】
1. 衔接链（closing_state→opening_state 7个转折）- 15分
2. 起承转合覆盖（章节体现单元四部分结构）- 15分
3. 爽点落实（爽点1/爽点2各有具体章节体现）- 15分
4. 章尾钩子质量与多样性（不重复、有悬念）- 10分
5. 冲突逐步升级（章1→章6冲突递进）- 10分
6. 主角主动性（非被动旁观，每章有行动）- 10分
7. 情节节拍完整（每章3-5个具体节拍）- 5分
8. 黄金三章执行（仅第1单元，否则10分满）- 10分
9. 节奏标签分布（无连续2+章相同pacing_tag）- 5分
10. 字数目标合理（2000-3000区间）- 5分

【评分规则】
- 90分以上：通过
- 60-89分：需修改
- 60分以下：重写"""

        user_prompt = f"""审核第{vol_num}卷（全局第{unit_global_num}单元）的8章提纲。

{golden_note}

【单元大纲】
{json.dumps(unit_summary, ensure_ascii=False)}

【章节衔接摘要（全部7个转折）】
{json.dumps(transitions, ensure_ascii=False)}

【爽点列表（共{len(fun_points)}章）】
{json.dumps(fun_points, ensure_ascii=False)}

【钩子列表】
{json.dumps(hooks, ensure_ascii=False)}

【节奏标签序列】
{json.dumps(pacing_tags, ensure_ascii=False)}

【章节数量】{len(chapters)}章（标准：8章）

输出JSON：
{{
  "pass": true/false,
  "score": 90,
  "issues": ["问题1（指明第几章）", "问题2"],
  "suggestion": "具体修改建议，指明章号和修改方向"
}}"""

        result = self.llm_client.call(TaskType.REVIEW_FREE, system_prompt, user_prompt, json_mode=True)
        if not result:
            return False, 0, "审核失败"
        try:
            data = _parse_json_safe(result)
            score = data.get("score", 0)
            # 章节数量不对时强制降分
            if len(chapters) != 8:
                score = min(score, 60)
            suggestion = data.get("suggestion", "")
            passed = score >= 90
            return passed, score, suggestion
        except Exception as e:
            print(f"[第一层审查JSON解析失败] {e}\n原始响应前500字: {result[:500]}")
            return False, 0, f"JSON解析失败: {e}"

    def review_chapters_volume(self, chapters: list, vol_num: int) -> Tuple[bool, int, str, str]:
        """第二层：单卷章节压缩审查（阈值90分），返回(passed, score, suggestion, arc_summary)"""
        # Identify unit boundary chapters (last of unit N + first of unit N+1)
        boundary_chapter_nums = set()
        for i in range(len(chapters) - 1):
            if chapters[i].get("unit_num") != chapters[i + 1].get("unit_num"):
                boundary_chapter_nums.add(chapters[i].get("chapter_num"))
                boundary_chapter_nums.add(chapters[i + 1].get("chapter_num"))

        boundary_full = []
        compressed = []
        for c in chapters:
            if c.get("chapter_num") in boundary_chapter_nums:
                boundary_full.append({
                    "chapter_num": c.get("chapter_num"),
                    "unit_num": c.get("unit_num"),
                    "title": c.get("title", ""),
                    "closing_state": str(c.get("closing_state", ""))[:80],
                    "opening_state": str(c.get("opening_state", ""))[:80],
                    "fun_point": str(c.get("fun_point", ""))[:60],
                    "closing_hook": str(c.get("closing_hook", ""))[:60],
                    "pacing_tag": c.get("pacing_tag", ""),
                })
            else:
                compressed.append({
                    "章": c.get("chapter_num"),
                    "爽": str(c.get("fun_point", ""))[:50],
                    "钩": str(c.get("closing_hook", ""))[:40],
                    "节": c.get("pacing_tag", ""),
                })

        system_prompt = """你是番茄小说编辑，审核单卷章节提纲（第二层压缩审查）。只输出JSON。

【6个评分维度，合计100分】
1. 单元边界衔接（共7个边界closing_state→opening_state）- 25分
2. 爽点密度与分布（每8章≥2个大爽点，无10章以上空白期）- 20分
3. 节奏韵律（无连续3+章相同pacing_tag）- 20分
4. 角色弧线推进（unit1→unit8主角状态有明显变化）- 15分
5. 冲突升级弧（卷内冲突unit1→unit6-7有明显升级）- 10分
6. 钩子多样性（无3个以上主题相同的钩子）- 10分

【评分规则】
- 90分以上：通过
- 60-89分：需修改
- 60分以下：重写"""

        user_prompt = f"""审核第{vol_num}卷章节提纲（共{len(chapters)}章，约8个单元）。

【单元边界衔接（全量数据，共{len(boundary_full)}章）】
{json.dumps(boundary_full, ensure_ascii=False)}

【非边界章节摘要（共{len(compressed)}章）】
{json.dumps(compressed, ensure_ascii=False)}

输出JSON：
{{
  "pass": true/false,
  "score": 90,
  "issues": ["问题1（指明具体章节或单元号）", "问题2"],
  "suggestion": "具体修改建议",
  "volume_arc_summary": "一句话概括本卷核心弧线（主角从XXX到XXX，核心事件为XXX）"
}}"""

        result = self.llm_client.call(TaskType.REVIEW_FREE, system_prompt, user_prompt, json_mode=True)
        if not result:
            return False, 0, "审核失败", ""
        try:
            data = _parse_json_safe(result)
            score = data.get("score", 0)
            suggestion = data.get("suggestion", "")
            arc_summary = data.get("volume_arc_summary", f"第{vol_num}卷弧线摘要缺失")
            passed = score >= 90
            return passed, score, suggestion, arc_summary
        except Exception as e:
            print(f"[第二层审查JSON解析失败] {e}\n原始响应前500字: {result[:500]}")
            return False, 0, f"JSON解析失败: {e}", ""

    def review_chapters_merged(self, all_chapters: list, volume_arc_summaries: list) -> Tuple[bool, int, str]:
        """第三层：全局压缩审查（阈值90分）"""
        # Volume boundary chapters (last of volume V + first of volume V+1)
        vol_chapters: Dict[int, list] = {}
        for c in all_chapters:
            v = c.get("volume_num", 1)
            vol_chapters.setdefault(v, []).append(c)

        boundary_pairs = []
        for v in range(1, 9):
            if v in vol_chapters and (v + 1) in vol_chapters:
                last_ch = vol_chapters[v][-1]
                first_next = vol_chapters[v + 1][0]
                boundary_pairs.append({
                    "卷边界": f"第{v}卷→第{v+1}卷",
                    "结尾状态": str(last_ch.get("closing_state", ""))[:80],
                    "开篇状态": str(first_next.get("opening_state", ""))[:80],
                    "钩子": str(last_ch.get("closing_hook", ""))[:60],
                })

        # Sample every 4th chapter
        sampled = []
        for i in range(0, len(all_chapters), 4):
            c = all_chapters[i]
            sampled.append({
                "章": c.get("chapter_num"),
                "卷": c.get("volume_num"),
                "爽点": str(c.get("fun_point", ""))[:50],
                "节奏": c.get("pacing_tag", ""),
            })

        system_prompt = """你是番茄小说总编辑，审核全书章节提纲（第三层全局压缩审查）。只输出JSON。

【5个评分维度，合计100分】
1. 卷边界衔接（共8个跨卷边界）- 25分
2. 主角成长曲线（底层→巅峰进程清晰，无突兀跳变）- 25分
3. 全局爽点曲线（后卷爽点强度≥前卷，末3卷有史诗级爽点）- 20分
4. 伏笔呼应（早期伏笔在后期有对应回收）- 15分
5. 三幕节奏（1-3卷底层逆袭、4-6卷更大威胁、7-9卷终极真相）- 15分

【评分规则】
- 90分以上：通过
- 60-89分：需修改
- 60分以下：重写"""

        user_prompt = f"""审核全书章节提纲（共{len(all_chapters)}章，9卷）。

【9卷弧线摘要】
{json.dumps(volume_arc_summaries, ensure_ascii=False)}

【卷边界衔接（共{len(boundary_pairs)}个）】
{json.dumps(boundary_pairs, ensure_ascii=False)}

【全书爽点与节奏采样（每4章取1章，共约{len(sampled)}条）】
{json.dumps(sampled, ensure_ascii=False)}

输出JSON：
{{
  "pass": true/false,
  "score": 90,
  "issues": ["问题1（指明卷号或章节范围）", "问题2"],
  "suggestion": "具体修改建议，指明问题所在卷和修改方向"
}}"""

        result = self.llm_client.call(TaskType.REVIEW_FREE, system_prompt, user_prompt, json_mode=True)
        if not result:
            return False, 0, "审核失败"
        try:
            data = _parse_json_safe(result)
            score = data.get("score", 0)
            suggestion = data.get("suggestion", "")
            passed = score >= 90
            return passed, score, suggestion
        except Exception as e:
            print(f"[第三层审查JSON解析失败] {e}\n原始响应前500字: {result[:500]}")
            return False, 0, f"JSON解析失败: {e}"

    def review_chapters_batch(self, chapters: list, batch_num: int) -> Tuple[bool, int, str]:
        """每8个unit后的批次质检（保留向后兼容）"""
        chapter_count = len(chapters)
        sample = []
        for i in range(0, len(chapters), max(1, len(chapters) // 20)):
            c = chapters[i]
            sample.append({
                "章": c.get("chapter_num"),
                "标题": c.get("title", ""),
                "爽点": str(c.get("fun_point", ""))[:50],
                "钩子": str(c.get("closing_hook", ""))[:50],
            })

        boundary_pairs = []
        for i in range(len(chapters) - 1):
            c_cur = chapters[i]
            c_next = chapters[i + 1]
            if c_cur.get("unit_num") != c_next.get("unit_num"):
                boundary_pairs.append({
                    "unit边界": f"第{c_cur.get('chapter_num')}章→第{c_next.get('chapter_num')}章",
                    "钩子": str(c_cur.get("closing_hook", ""))[:60],
                    "开篇": str(c_next.get("opening_state", ""))[:60],
                })

        system_prompt = """你是番茄小说编辑，审核批次章节提纲。只输出JSON。

【审核标准】
1. 节奏起伏：不能连续超过3章平淡 - 30分
2. 爽点密度：每8章至少2个明确大爽点 - 30分
3. unit边界衔接自然 - 25分
4. 整体连贯性 - 15分

【评分规则】- 83分以上：通过"""

        user_prompt = f"""审核第{batch_num}批次章节（共{chapter_count}章）。

【采样摘要】{json.dumps(sample, ensure_ascii=False)}
【边界衔接】{json.dumps(boundary_pairs[:8], ensure_ascii=False)}

输出JSON：{{"pass": true/false, "score": 60, "issues": [], "suggestion": ""}}"""

        result = self.llm_client.call(TaskType.REVIEW_FREE, system_prompt, user_prompt, json_mode=True)
        if not result:
            return False, 0, "审核失败"
        try:
            data = _parse_json_safe(result)
            score = data.get("score", 0)
            suggestion = data.get("suggestion", "")
            passed = score >= 83
            return passed, score, suggestion
        except:
            return False, 0, "JSON解析失败"

    def review_generic(self, content: Dict, step_name: str) -> Tuple[bool, int, str]:
        """通用审核（其他步骤）"""
        system_prompt = f"""你是番茄小说编辑，审核{step_name}。只输出JSON。

【审核标准】
1. 内容完整性 - 40分
2. 符合爽文特征 - 30分
3. 逻辑合理性 - 20分
4. JSON格式完整 - 10分


【评分规则】
- 90分以上：通过
- 60-89分：需修改
- 60分以下：重写
"""

        user_prompt = f"""审核{step_name}。

【待审内容】
{json.dumps(content, ensure_ascii=False)[:800]}

输出JSON：
{{
  "pass": true/false,
  "score": 60,
  "issues": ["问题1", "问题2"],
  "suggestion": "建议修改，能创造性地提出修改建议。意见能明显提升核心设定的合理性和爽感。"
}}"""

        result = self.llm_client.call(TaskType.REVIEW_FREE, system_prompt, user_prompt, json_mode=True)
        if not result:
            return False, 0, "审核失败"
        try:
            data = _parse_json_safe(result)
            score = data.get("score", 0)
            suggestion = data.get("suggestion", "")
            # 强制按分数判断（90分以上通过）
            passed = score >= 90
            return passed, score, suggestion
        except:
            return False, 0, "JSON解析失败"
