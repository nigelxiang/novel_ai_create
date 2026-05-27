"""
重构后的章节生成器 - 集成所有优化模块

主要改进：
1. 使用 Pydantic Schema 验证状态
2. 使用 StateManager 管理状态（JSON Delta）
3. 使用 DeterministicValidator 零成本质检
4. 使用 SmartLLMClient 智能路由
5. 使用 HookTracker 追踪伏笔
6. 使用 StructuredLogger 结构化日志
"""
import json
import os
import re
import tempfile
import time
from typing import Dict, List, Optional

from schemas.state_schemas import ChapterState, ChapterOutline, CharacterState
from core.state_manager import StateManager
from core.sqlite_state_store import SQLiteStateStore
from core.validator import DeterministicValidator
from core.llm_client import SmartLLMClient, TaskType
from core.hook_tracker import HookTracker
from utils.logger import StructuredLogger
from config.settings import settings

class QualityGateHardFail(Exception):
    """二次联合裁决未通过，需立即终止整批章节生成。"""

# 初始化全局组件
logger = StructuredLogger("chapter_generator")
validator = DeterministicValidator(settings.draft_min_chars, settings.draft_max_chars)
review_validator = DeterministicValidator(settings.review_min_chars, settings.review_max_chars)
llm_client = SmartLLMClient()
hook_tracker = HookTracker()
REVIEW_PASS_SCORE = settings.chapter_review_pass_score
FINAL_QUALITY_PASS_SCORE = settings.chapter_final_quality_score
TERMINAL_FIX_ATTEMPTS = 1
RESCUE_ATTEMPTS = settings.chapter_rescue_attempts

class ChapterGenerator:
    """章节生成器 - 重构版"""

    def __init__(self, chapter_dir: str, status_dir: str):
        self.chapter_dir = chapter_dir
        self.status_dir = status_dir
        self.state_manager = StateManager(history_limit=settings.state_history_keep_recent)
        self.hook_tracker = HookTracker()
        self.current_state_path = os.path.join(self.status_dir, "current_state.json")
        self.hooks_path = os.path.join(self.status_dir, "hooks.json")
        self.state_db_path = os.path.join(self.status_dir, "character_state.sqlite3")
        self.raw_state_dir = os.path.join(self.status_dir, "state_extract_raw")
        self.state_store = SQLiteStateStore(self.state_db_path)
        os.makedirs(self.raw_state_dir, exist_ok=True)
        self._load_runtime_state()

    def _json_dumps(self, payload: Dict) -> str:
        """使用紧凑 JSON，减少提示词 token。"""
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))

    def _atomic_write_text(self, target_path: str, content: str) -> None:
        """原子写入文本文件，避免半写入状态。"""
        directory = os.path.dirname(target_path) or "."
        os.makedirs(directory, exist_ok=True)
        fd, temp_path = tempfile.mkstemp(prefix="tmp_", suffix=".tmp", dir=directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(content)
            os.replace(temp_path, target_path)
        finally:
            if os.path.exists(temp_path):
                os.remove(temp_path)

    def _atomic_dump_json(self, target_path: str, payload: Dict) -> None:
        self._atomic_write_text(target_path, json.dumps(payload, ensure_ascii=False, indent=2))

    def _quarantine_runtime_file(self, path: str, reason: str) -> None:
        """隔离损坏的运行时文件，避免后续启动持续失败。"""
        if not os.path.exists(path):
            return
        suffix = f".corrupt.{int(time.time())}"
        target_path = f"{path}{suffix}"
        try:
            os.replace(path, target_path)
            logger.warning(f"运行时文件已隔离: {path} -> {target_path}，原因: {reason}")
        except OSError as exc:
            logger.warning(f"运行时文件隔离失败: {path}，原因: {reason}，错误: {exc}")

    def _dedupe_strings(self, values: List[str]) -> List[str]:
        ordered: List[str] = []
        seen = set()
        for value in values:
            normalized = str(value).strip()
            if not normalized or normalized in seen:
                continue
            seen.add(normalized)
            ordered.append(normalized)
        return ordered

    def _normalize_text(self, text: str) -> str:
        return re.sub(r"\s+", "", text or "")

    def _build_revision_feedback(self, critique_data: Dict, requirement: str = "") -> str:
        """把审核结果压缩成最小必要反馈，避免上下文膨胀。"""
        payload = {
            "pass": bool(critique_data.get("pass", False)),
            "score": int(critique_data.get("score", 0) or 0),
            "issues": self._dedupe_issues(list(critique_data.get("issues", []) or []))[:3],
            "must_fix_steps": self._dedupe_issues(list(critique_data.get("must_fix_steps", []) or []))[:3],
            "suggestion": str(critique_data.get("suggestion", "") or "").strip(),
        }
        if requirement:
            payload["requirement"] = requirement
        return self._json_dumps(payload)

    def _merge_character_record(self, existing: Dict, incoming: Dict) -> Dict:
        merged = dict(existing)
        for key, value in incoming.items():
            if value in (None, "", [], {}):
                continue
            merged[key] = value
        return merged

    def _save_rejected_chapter(self, chapter_num: int, text: str, errors: List[str]) -> None:
        """保存未通过质量门槛的章节草稿，便于排查。"""
        rejected_path = os.path.join(self.status_dir, f"chapter_{chapter_num}_rejected.txt")
        payload = "\n".join([
            "[quality_gate_failed]",
            *errors,
            "",
            text,
        ])
        self._atomic_write_text(rejected_path, payload)
        logger.warning(f"第 {chapter_num} 章未通过质量门槛，草稿已保存到: {rejected_path}")

    def _build_state_brief(self, state: Dict, relevant_names: Optional[List[str]] = None) -> str:
        """构建紧凑角色状态摘要，兼顾连续性和 token 控制。

        Args:
            state: 当前全局角色状态
            relevant_names: 本章大纲中出现的角色名列表，优先排在摘要前面
        """
        lines: List[str] = []
        world_time = str(state.get("world_time", "") or "").strip()
        if world_time:
            lines.append(f"世界时间:{world_time}")

        characters = list(state.get("characters", []) or [])
        if relevant_names:
            # 大纲中出现的角色优先排到前面，其余靠后
            relevant_set = set(relevant_names)
            characters = sorted(
                characters,
                key=lambda c: (isinstance(c, dict) and c.get("name", "") not in relevant_set)
            )
        characters = characters[:settings.state_brief_character_limit]
        for character in characters:
            if not isinstance(character, dict):
                continue
            name = str(character.get("name", "") or "未知角色")
            fragments = [
                str(character.get("location_now", "") or "位置未明"),
                str(character.get("hp_body_state", "") or "状态未明"),
                str(character.get("quest_status", "") or ""),
                str(character.get("relation_social", "") or ""),
            ]
            compact = " | ".join(part for part in fragments if part)
            lines.append(f"- {name}: {compact}")

        hooks = self._dedupe_strings(list(state.get("active_hooks", []) or []))[:2]
        if hooks:
            lines.append("活跃伏笔:" + "；".join(hooks))

        return "\n".join(lines).strip() or "无明确状态变化"

    def _build_outline_brief(self, outline: Dict) -> str:
        """把章节大纲压成更适合模型执行的摘要。"""
        beats = outline.get("plot_beats", []) or []
        beat_lines = [f"{idx}. {beat}" for idx, beat in enumerate(beats[:5], 1)]
        lines = [
            f"标题:{outline.get('title', '')}",
            f"核心冲突:{outline.get('conflict', '')}",
            f"爽点:{outline.get('fun_point', '')}",
            f"关键行动:{outline.get('character_actions', '')}",
            f"章末目标:{outline.get('closing_hook', '')}",
            f"节奏标签:{outline.get('pacing_tag', '')}",
            "情节节拍:",
            *beat_lines,
        ]
        return "\n".join(lines)

    def _build_opening_crisis_template(self, outline: Dict, continuity_brief: str) -> str:
        """前300字危机模板，强化番茄开篇吸引力。"""
        return "\n".join(
            [
                "前300字危机模板：",
                f"1. 第一段直接承接上一章余波或本章 opening_state：{outline.get('opening_state', '')}",
                f"2. 第二段必须把对手挑衅、赌注、代价或危机压到主角脸上：{outline.get('conflict', '')}",
                f"3. 第三段前主角必须立刻做动作或决定，不能旁观：{outline.get('character_actions', '')}",
                f"4. 若发生时间/地点切换，前三段内必须用一句话交代如何从上一场景抵达当前场景。",
                f"5. 第300字前必须出现一个可见爽点或危机升级：{outline.get('fun_point', '')}",
                f"6. 所有开篇动作必须服从连续性摘要：{continuity_brief}",
            ]
        )

    def _build_opening_bridge(self, last_tail: str, outline: Dict) -> str:
        """强制把上一章尾部危机接到本章前两段。"""
        tail_excerpt = (last_tail or "").strip()
        tail_excerpt = tail_excerpt[-180:] if tail_excerpt else "（无上一章尾部，按本章 opening_state 直接起笔）"
        return "\n".join(
            [
                "开篇承接硬模板：",
                f"1. 前两段必须先处理上一章尾部危机余波，而不是直接切到新场景：{tail_excerpt}",
                f"2. 只有主角做出应对/撤离/接战决定后，才能自然进入本章开局事件：{outline.get('opening_state', '')}",
                "3. 禁止一上来直接写‘次日黄昏’‘死斗场’‘观众席’，除非前面已经明确写完过渡。",
                "4. 过渡必须落地到动作，不要用抽象总结句带过。",
            ]
        )

    def _draft_max_tokens(self, outline: Dict) -> int:
        target_chars = int(outline.get("word_target") or settings.draft_min_chars)
        # 中文每字约 1.5-2 token，乘以 2 保证模型不会在达到字数目标前被截断
        return min(8192, max(settings.draft_min_chars, target_chars) * 2)

    def _build_scene_blueprint(self, outline: Dict, continuity_brief: str, must_fix_steps: Optional[List[str]] = None) -> str:
        """把章节压成执行型场景骨架，减少模型跑偏。"""
        must_fix = self._dedupe_issues(list(must_fix_steps or []))[:3]
        lines = [
            "场景骨架：",
            f"1. 开篇承接上一章余波，并立刻落下本章开局事件：{outline.get('opening_state', '')}",
            "2. 如果时间或地点变化，先写过渡，再进入新场景，不能直接报幕跳切。",
            f"3. 中段按大纲推进核心对抗：{'；'.join((outline.get('plot_beats', []) or [])[:4])}",
            f"4. 主角必须主动掌控节奏：{outline.get('character_actions', '')}",
            f"5. 反应链必须写出来：敌方失衡、观众变脸、局势翻面，然后落到章末钩子：{outline.get('closing_hook', '')}",
            f"6. 全文都不能违反连续性摘要：{continuity_brief}",
        ]
        if must_fix:
            lines.append("7. 定向重写时优先修这几项：" + "；".join(must_fix))
        return "\n".join(lines)

    def _get_pacing_skill(self, pacing_tag: str) -> str:
        """根据节奏标签返回对应的写法技法指令（头部男频作者经验编码）。"""
        skills = {
            "climax": (
                "【决战/高潮写法】\n"
                "- 打脸四步必须完整：敌方傲慢行为（具体）→ 主角冷静应对 → 打脸慢镜头（3-5句放大通常半句带过的瞬间）→ 三层反应（当事人崩溃+旁观者哑声+一个有地位的人色变）\n"
                "- 第4层反应是最常见缺失项，必须补写，否则爽点减半\n"
                "- 爽点必须用慢镜头放大，节奏：出手→对手失衡→细节特写→全场反应\n"
                "- 推荐章末钩子：危机叠加型或能力觉醒前夜型"
            ),
            "escalation": (
                "【升级/压迫写法】\n"
                "- 每个情节节拍必须比上一个更狠：威胁升级、赌注升级、代价升级\n"
                "- 主角始终主动掌控节奏，连续被动不能超过300字\n"
                "- 每400字插入一句「局势判断句」：主角用≤20字评估形势（不是分析，是决定）\n"
                "- 推荐章末钩子：被迫选择型或危机叠加型"
            ),
            "twist": (
                "【翻转/揭秘写法】\n"
                "- 信息差锁定：主角发现关键情报后，先行动/应对200字，再让读者和主角同时知晓，制造参与感\n"
                "- 前半章埋看似普通的细节，后半章全部引爆为伏笔，让读者回想「原来如此」\n"
                "- 揭晓瞬间用慢镜头放大主角或敌方的神情/动作细节\n"
                "- 推荐章末钩子：信息反转型（「直到看清那枚徽记，他才意识到自己的判断，全错了。」）"
            ),
            "build-up": (
                "【铺垫/蓄力写法】\n"
                "- 允许节奏慢，但每个场景段落必须埋下一个「可见威胁信号」（环境异动/对话暗示/行为细节任选一）\n"
                "- 主角的每个行动都要暗示能力或局势正在积累，不能写废动作\n"
                "- 不强制要求爽点，但必须有一个让读者憋着的「悬而未决的危险」贯穿全章\n"
                "- 推荐章末钩子：悬念型（「他看清了那张脸，脚步骤然停住。」）"
            ),
            "cooldown": (
                "【缓和/沉淀写法】\n"
                "- 核心任务是推进关系/情报/角色内心，不是制造新对抗\n"
                "- 次级情绪写法：胜利后不高兴而是冷算代价；休息时不放松而是暗中观察；获得好处时立刻意识到代价\n"
                "- 对话质量高于动作叙述：用对白推进而非旁白总结，台词必须有信息量\n"
                "- 推荐章末钩子：悬念型，为下一章积压埋雷"
            ),
        }
        return skills.get(pacing_tag, "")

    def _get_chapter_skill(self, outline: Dict) -> str:
        """根据大纲 fun_point/conflict 字段检测章节内容类型，返回对应技法提示。"""
        fun_point = str(outline.get("fun_point", "") or "")
        conflict = str(outline.get("conflict", "") or "")
        combined = fun_point + conflict

        # 按优先级匹配，取第一个命中
        if any(kw in fun_point for kw in ["系统", "蓝图", "构筑", "激活", "觉醒", "首次", "初次", "金手指", "绑定"]):
            return (
                "【金手指/系统首秀技法】\n"
                "- 首次使用：感官轰炸（声/光/痛/热至少2种）+ 慢镜头3-5句 + 周围人/环境愣住\n"
                "- 第二次：主角已熟练，展示学习曲线，暗示更大潜力但不全透\n"
                "- 第三次+：在出乎意料的场景战术活用，让读者惊呼「原来还能这样用」\n"
                "- 永远不能写「他使用了能力，击败了对手」——过程即爽点，怎么用比结果更重要"
            )

        if any(kw in fun_point for kw in ["反杀", "碾压", "打脸", "压制", "吊打", "秒杀", "逆转"]):
            return (
                "【反杀/碾压技法】\n"
                "- 爽点之前必须先让对手显得强/傲慢，赌注/代价越明确越好\n"
                "- 反杀瞬间用慢镜头：主角动作（一句）→ 对手表情变化（一句）→ 结果特写（一句）→ 全场三层反应\n"
                "- 反杀后主角冷静离场或说一句简短的话，不做英雄演讲"
            )

        if any(kw in fun_point for kw in ["揭露", "情报", "真相", "秘密", "身份", "内幕"]):
            return (
                "【情报/真相揭露技法】\n"
                "- 揭晓前先让读者和主角一起「以为是X」，憋住至少100字\n"
                "- 揭晓瞬间用特写：关键物件/文字/声音的细节描写，一句话震撼\n"
                "- 揭晓后主角内心只有一句话（≤15字），然后立刻做决定，不分析"
            )

        if any(kw in combined for kw in ["言语", "博弈", "审讯", "谈判", "口舌", "话语"]):
            return (
                "【言语博弈技法】\n"
                "- 主角台词极简：每次开口≤20字，不解释逻辑，用短句和沉默制造压迫\n"
                "- 对手台词可以长，越详细傲慢越好，为主角的简短反击铺垫落差\n"
                "- 博弈节奏：对手长篇大论→主角一句话击破→对手愣住→主角沉默等待"
            )

        return ""

    def _build_structural_redraft_critique(self, score: int, errors: List[str]) -> Dict:
        """把确定性失败项转成定向重写任务卡。"""
        must_fix = self._dedupe_issues(list(errors or []))[:4]
        return {
            "pass": False,
            "score": score,
            "issues": must_fix,
            "must_fix_steps": must_fix,
            "suggestion": "这些问题属于结构性失败，不要局部修补，按连续性与大纲重写关键场景。",
        }

    def _should_force_structural_redraft(self, score: int, errors: List[str]) -> bool:
        structural_markers = [
            "字数不足",
            "开篇吸引力不足",
            "存在超过200字的连续描写",
            "爽点密度不足",
            "主角过于被动",
            "章末钩子",
            "时间逻辑",
        ]
        structural_hits = sum(1 for error in errors if any(marker in error for marker in structural_markers))
        return score <= settings.chapter_targeted_redraft_score or structural_hits >= 3

    def _build_targeted_redraft_brief(self, critique_data: Dict, extra_feedback: str = "") -> str:
        """把低分审核压成重写任务卡，供重新 draft 使用。"""
        lines = ["本次不是局部修补，而是定向重写。必须优先完成以下事项："]
        must_fix_steps = self._dedupe_issues(list(critique_data.get("must_fix_steps", []) or []))
        issues = self._dedupe_issues(list(critique_data.get("issues", []) or []))
        for idx, item in enumerate((must_fix_steps or issues)[:4], 1):
            lines.append(f"{idx}. {item}")
        suggestion = str(critique_data.get("suggestion", "") or "").strip()
        if suggestion:
            lines.append(f"重写导向: {suggestion}")
        if extra_feedback:
            lines.append(extra_feedback)
        lines.append("重写原则: 删掉旧稿里拖沓、弱冲突、弱钩子的结构，按大纲重新组织。")
        return "\n".join(lines)

    def _should_trigger_targeted_redraft(self, critique_data: Dict) -> bool:
        score = int(critique_data.get("score", 0) or 0)
        return score < settings.chapter_targeted_redraft_score

    def _build_continuity_brief(self, outline: Dict, state: Dict, last_tail: str) -> str:
        """构建章节衔接约束，提升上下章连续性。"""
        tail = (last_tail or "").strip()
        tail = tail[-settings.continuity_tail_chars:] if tail else "（本章为第一章）"
        parts = [
            f"上一章尾部:{tail}",
            f"本章开篇状态:{outline.get('opening_state', '')}",
            f"本章结尾目标:{outline.get('closing_state', '')}",
            "连续性硬约束: 开篇必须承接上一章危机或情绪；人物位置、伤势、任务与关系不能无理由跳变；若跨场景或跨时段，前300字内必须交代；章末钩子要自然托举下一章。",
            f"角色状态摘要:\n{self._build_state_brief(state, self._names_in_outline(outline))}",
        ]
        return "\n".join(parts)

    def _preflight_check(self) -> None:
        """在批处理前做最小运行检查，尽早暴露 Ubuntu 部署问题。"""
        required_tasks = [
            TaskType.DRAFT,
            TaskType.REVIEW_STRICT,
            TaskType.POLISH,
            TaskType.STATE_EXTRACT,
            TaskType.STATE_UPDATE,
            TaskType.QUALITY_CHECK,
        ]
        if settings.chapter_fail_on_quality_gate:
            required_tasks.append(TaskType.LLM_SCORE)
        for task_type in required_tasks:
            llm_client.ensure_task_available(task_type)
        # 提前触发 prompts.yaml 加载，尽早暴露文件缺失问题
        from config.prompt_loader import get_prompt
        get_prompt("draft_system_prompt")
        get_prompt("polish_system_prompt")
        os.makedirs(self.chapter_dir, exist_ok=True)
        os.makedirs(self.status_dir, exist_ok=True)
        os.makedirs(self.raw_state_dir, exist_ok=True)

    def _load_runtime_state(self):
        """加载上次运行的状态与伏笔追踪。"""
        self.hook_tracker = HookTracker()
        latest_state = self.state_store.load_latest_state()
        if latest_state:
            self.state_manager = StateManager(latest_state, history_limit=settings.state_history_keep_recent)
            logger.info(f"已从 SQLite 加载角色状态: {self.state_db_path}")
        elif os.path.exists(self.current_state_path):
            try:
                self.state_manager.load_json(self.current_state_path)
                logger.info(f"已从 JSON 加载角色状态: {self.current_state_path}")
            except (OSError, json.JSONDecodeError, ValueError) as exc:
                self._quarantine_runtime_file(self.current_state_path, str(exc))
                self.state_manager = StateManager(history_limit=settings.state_history_keep_recent)
        if os.path.exists(self.hooks_path):
            if self.hook_tracker.load(self.hooks_path):
                logger.info(f"已加载伏笔状态: {self.hooks_path}")
            else:
                self._quarantine_runtime_file(self.hooks_path, "伏笔状态文件损坏")

    def _extract_character_names(self, outline: ChapterOutline) -> List[str]:
        """根据大纲内容从当前状态中筛出相关角色。"""
        current_state = self.state_manager.get_state()
        known_names = []
        for character in current_state.get("characters", []):
            if isinstance(character, dict) and character.get("name"):
                known_names.append(character["name"])

        text_parts = [
            outline.title,
            outline.opening_state,
            outline.closing_state,
            outline.fun_point,
            outline.conflict,
            outline.character_actions,
            outline.closing_hook,
            " ".join(outline.plot_beats),
        ]
        merged_text = "\n".join(part for part in text_parts if part)

        matched = [name for name in known_names if name in merged_text]
        protagonist = settings.protagonist_name
        if protagonist and protagonist in merged_text and protagonist not in matched:
            matched.insert(0, protagonist)
        return matched

    def _log_review_feedback(self, stage: str, round_idx: int, critique_data: Dict) -> None:
        """打印/记录审核修改意见，便于人工排查和下一轮修改复用。"""
        score = int(critique_data.get("score", 0) or 0)
        passed = critique_data.get("pass", False)
        issues = critique_data.get("issues", []) or []
        suggestion = critique_data.get("suggestion", "") or ""

        logger.info(f"[{stage} 第 {round_idx} 轮] score={score} pass={passed}")
        if issues:
            for idx, issue in enumerate(issues, 1):
                logger.info(f"[{stage} 第 {round_idx} 轮] 修改意见 {idx}: {issue}")
        if suggestion:
            logger.info(f"[{stage} 第 {round_idx} 轮] 总体建议: {suggestion}")

    def _normalize_review_result(self, critique_data: Dict) -> Dict:
        """统一审核结果口径：score <= 88 一律视为未通过。"""
        normalized = dict(critique_data)
        score = int(normalized.get("score", 0) or 0)
        normalized["score"] = score
        normalized["must_fix_steps"] = self._dedupe_issues(list(normalized.get("must_fix_steps", []) or []))
        normalized["pass"] = (
            bool(normalized.get("pass", False))
            and score >= REVIEW_PASS_SCORE
            and not normalized["must_fix_steps"]
        )
        return normalized

    def _log_deterministic_errors(self, chapter_num: int, errors: List[str]) -> None:
        """记录确定性验证问题。"""
        for idx, error in enumerate(errors, 1):
            logger.warning(f"[第 {chapter_num} 章 确定性问题 {idx}] {error}")

    def _format_deterministic_feedback(self, errors: List[str]) -> str:
        """把确定性验证错误转成修改提示词。"""
        lines = ["以下问题来自终审硬规则，请一次性完成修复，不要只做局部润色："]
        for idx, error in enumerate(errors, 1):
            lines.append(f"{idx}. {error}")
        lines.extend(
            [
                "修复原则：",
                "- 优先修复逻辑、开篇冲突、对话占比、长段描写、爽点和章末钩子",
                "- 保持大纲事实、角色状态与上下章衔接一致",
                "- 如果大纲决定本章天然对白偏少，可保留偏低对白，但必须让冲突、信息推进和主角动作足够强",
                "- 输出时直接给出完整修订版正文，不要解释",
            ]
        )
        return "\n".join(lines)

    def _names_in_outline(self, outline: Dict) -> List[str]:
        """从大纲字段文本中提取已知角色名，用于 state_brief 排序。"""
        outline_text = " ".join(filter(None, [
            outline.get("title", ""),
            outline.get("opening_state", ""),
            outline.get("closing_state", ""),
            outline.get("conflict", ""),
            outline.get("character_actions", ""),
            " ".join(outline.get("plot_beats", []) or []),
        ]))
        current_state = self.state_manager.get_state()
        known_names = [
            c["name"] for c in current_state.get("characters", [])
            if isinstance(c, dict) and c.get("name")
        ]
        return [name for name in known_names if name in outline_text]

    def _dedupe_issues(self, issues: List[str]) -> List[str]:
        """去重并清理审核意见，避免日志和提示词无限套娃。"""
        cleaned: List[str] = []
        seen = set()
        for issue in issues:
            issue = str(issue).strip()
            if not issue:
                continue
            if issue not in seen:
                seen.add(issue)
                cleaned.append(issue)
        return cleaned

    def _compact_feedback_summary(self, critique_data: Dict) -> str:
        """把上轮反馈压缩成简短摘要，供下一轮继续修复。"""
        issues = self._dedupe_issues(list(critique_data.get("issues", []) or []))
        suggestion = str(critique_data.get("suggestion", "") or "").strip()
        lines = []
        for idx, issue in enumerate(issues[:5], 1):
            lines.append(f"{idx}. {issue}")
        if suggestion:
            lines.append(f"总体建议: {suggestion}")
        return "\n".join(lines).strip()

    def _score_with_outline(self, text: str, outline: Dict, prev_text: str = "") -> tuple[int, List[str]]:
        """结合大纲对确定性规则做有限豁免后再计分。使用宽容字数范围（review_validator）。"""
        _, errors = review_validator.validate(text, prev_text)
        filtered_errors = self._filter_errors_by_outline(errors, outline)
        return review_validator.score_from_errors(filtered_errors), filtered_errors

    def _filter_errors_by_outline(self, errors: List[str], outline: Dict) -> List[str]:
        """根据章节大纲对少量规则做有限放宽。"""
        filtered: List[str] = []
        outline_text = "\n".join(
            [
                outline.get("title", ""),
                outline.get("opening_state", ""),
                outline.get("closing_state", ""),
                outline.get("conflict", ""),
                outline.get("character_actions", ""),
                " ".join(outline.get("plot_beats", []) or []),
            ]
        )
        sparse_dialogue_keywords = ["潜入", "独行", "追踪", "逃亡", "观察", "监视", "探索", "构筑", "解析", "埋伏", "闭关", "守夜"]
        sparse_dialogue_allowed = (
            outline.get("pacing_tag") in {"build-up", "cooldown"}
            or any(keyword in outline_text for keyword in sparse_dialogue_keywords)
        )

        # 纯武斗/肉搏/追逃场景：动作叙述密度高，对话天然偏少，豁免对话占比检查
        physical_combat_keywords = ["武斗", "肉搏", "追逃", "单人闯关", "独斗", "单打", "对决", "厮杀", "搏斗", "格斗"]
        physical_combat_allowed = any(keyword in outline_text for keyword in physical_combat_keywords)

        for error in errors:
            if error.startswith("对话占比过低") and (sparse_dialogue_allowed or physical_combat_allowed):
                logger.info(f"[规则放宽] 根据大纲豁免本章低对话占比: {error}")
                continue
            filtered.append(error)
        return filtered

    def _extract_state_delta(self, chapter_num: int, outline: Dict, chapter_text: str) -> Dict:
        """从正文中提取本章状态增量。"""
        current_state = self.state_manager.get_state()
        system_prompt = """你是长篇网文状态追踪器。你要从章节正文中提取"本章结束时"的角色状态增量。

要求：
1. 只输出 JSON 对象，不要解释。
2. characters 必须是数组，每个角色包含：
   name, hp_body_state, location_now, relation_social
   可选字段：inventory_change, wealth_resources, quest_status, knowledge_secret, time_flow
3. 只提取本章明确发生变化或被明确确认的状态，不要臆造。
4. world_time 用一句短语概括当前时间/阶段，没有就输出 null。
5. active_hooks 只保留本章新出现或被再次强化、后续必须追踪的伏笔。
"""
        user_prompt = f"""请提取第 {chapter_num} 章结束时的状态增量。

【当前角色状态】
    {self._json_dumps(current_state)}

【章节大纲】
    {self._json_dumps(outline)}

【章节正文】
{chapter_text}

输出格式：
{{
  "chapter_num": {chapter_num},
  "characters": [
    {{
      "name": "角色名",
      "hp_body_state": "当前生理状态",
      "location_now": "当前位置",
      "inventory_change": "物品变化",
      "wealth_resources": "资源变化",
      "quest_status": "任务状态",
      "knowledge_secret": "新增情报",
      "relation_social": "关系变化",
      "time_flow": "时间流逝"
    }}
  ],
  "world_time": "当前世界时间",
  "active_hooks": ["需要继续追踪的伏笔1"]
}}

严格要求：只输出一个 JSON 对象。不要输出 markdown 代码块。不要输出任何解释文字。第一个字符必须是 {{，最后一个字符必须是 }}。
"""
        result = llm_client.call(
            TaskType.STATE_EXTRACT,
            system_prompt,
            user_prompt,
            json_mode=True
        )
        if not result or not result.strip():
            fallback = self._fallback_state_delta(chapter_num, outline, chapter_text)
            logger.warning(f"第 {chapter_num} 章状态提取返回空内容，已使用兜底状态")
            return fallback

        try:
            raw = self._parse_state_json(result)
            chapter_state = ChapterState(**raw)
            return chapter_state.to_dict()
        except Exception as exc:
            self._save_raw_state_response(chapter_num, result, str(exc))
            repaired = self._repair_state_json(chapter_num, result, outline)
            if repaired:
                return repaired

            fallback = self._fallback_state_delta(chapter_num, outline, chapter_text)
            logger.warning(f"第 {chapter_num} 章状态提取失败，已使用兜底状态: {exc}")
            return fallback

    def _parse_state_json(self, raw_text: str) -> Dict:
        """尽量从模型输出中提取 JSON，按层次降级容错。"""
        text = raw_text.strip()
        # 去掉 markdown 代码块包装
        if text.startswith("```"):
            text = re.sub(r"^```(?:json)?\s*", "", text)
            text = re.sub(r"\s*```$", "", text)
            text = text.strip()

        # 第一层：直接解析
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pass

        # 第二层：扫描找第一个合法 JSON 对象（处理前缀垃圾文字）
        decoder = json.JSONDecoder()
        for idx, char in enumerate(text):
            if char != "{":
                continue
            try:
                candidate, _ = decoder.raw_decode(text[idx:])
            except json.JSONDecodeError:
                continue
            if isinstance(candidate, dict):
                return candidate

        # 第三层：修复 LLM 常见输出缺陷后再解析
        # - Python 风格布尔/None -> JSON 标准
        # - 尾随逗号（,} 或 ,]）
        fixed = text
        fixed = re.sub(r"\bTrue\b", "true", fixed)
        fixed = re.sub(r"\bFalse\b", "false", fixed)
        fixed = re.sub(r"\bNone\b", "null", fixed)
        fixed = re.sub(r",(\s*[}\]])", r"\1", fixed)
        try:
            return json.loads(fixed)
        except json.JSONDecodeError:
            pass

        raise json.JSONDecodeError("No valid JSON object found", text, 0)

    def _save_raw_state_response(self, chapter_num: int, raw_text: str, error: str) -> None:
        """保存状态提取原始返回，便于排查。"""
        raw_path = os.path.join(self.raw_state_dir, f"chapter_{chapter_num}_raw.txt")
        self._atomic_write_text(raw_path, f"[parse_error] {error}\n\n{raw_text}")
        logger.warning(f"第 {chapter_num} 章状态提取原始返回已保存: {raw_path}")

    def _repair_state_json(self, chapter_num: int, raw_text: str, outline: Dict) -> Dict:
        """对非标准 JSON 再做一次修复。"""
        system_prompt = "你是 JSON 修复器。把输入整理成合法 JSON，对字段缺失时补 null 或空数组。只输出 JSON。"
        user_prompt = f"""请把下面的状态提取结果修复为合法 JSON。

【目标章节】
{chapter_num}

【章节大纲】
{self._json_dumps(outline)}

【原始返回】
{raw_text}

输出格式：
{{
  "chapter_num": {chapter_num},
  "characters": [],
  "world_time": null,
  "active_hooks": []
}}
"""
        repaired_text = llm_client.call(
            TaskType.STATE_UPDATE,
            system_prompt,
            user_prompt,
            json_mode=True
        )
        if not repaired_text or not repaired_text.strip():
            return {}
        try:
            raw = self._parse_state_json(repaired_text)
            chapter_state = ChapterState(**raw)
            logger.info(f"第 {chapter_num} 章状态提取已通过二次修复恢复")
            return chapter_state.to_dict()
        except Exception as exc:
            logger.warning(
                f"第 {chapter_num} 章状态修复仍失败: {exc} | "
                f"原始返回前200字: {raw_text[:200]!r}"
            )
            return {}

    def _fallback_state_delta(self, chapter_num: int, outline: Dict, chapter_text: str) -> Dict:
        """模型状态提取失败时，基于大纲和正文构造最小可用状态。

        遍历所有已知角色，对在正文中出现的角色构造最小条目；
        主角额外推断 hp_body_state。
        """
        merged_text = "\n".join(
            [
                outline.get("opening_state", ""),
                outline.get("closing_state", ""),
                outline.get("character_actions", ""),
                outline.get("closing_hook", ""),
                chapter_text[-1200:],
            ]
        )
        characters = []
        location_fallback = outline.get("closing_state") or outline.get("opening_state") or "当前场景"
        protagonist = settings.protagonist_name

        # 遍历所有已知角色（上限与 state_brief 一致，避免状态对象过大）
        known_chars = self.state_manager.get_state().get("characters", []) or []
        seen_names: set = set()
        for char in known_chars[:settings.state_brief_character_limit]:
            if not isinstance(char, dict):
                continue
            name = str(char.get("name", "") or "").strip()
            if not name or name not in merged_text or name in seen_names:
                continue
            seen_names.add(name)

            if name == protagonist:
                hp_state = "体力消耗明显，仍保持战斗能力"
                if any(token in merged_text for token in ["渗血", "咳血", "伤", "灼", "疲", "脱力"]):
                    hp_state = "负伤并伴随明显体力消耗，仍能继续行动"
                relation = outline.get("conflict") or "与敌对势力冲突继续升级"
                knowledge = outline.get("closing_hook") or outline.get("fun_point")
                characters.append({
                    "name": name,
                    "hp_body_state": hp_state,
                    "location_now": location_fallback[:120],
                    "quest_status": outline.get("character_actions", "")[:120] or None,
                    "knowledge_secret": knowledge[:120] if knowledge else None,
                    "relation_social": relation[:120],
                    "time_flow": "本章结束时",
                })
            else:
                characters.append({
                    "name": name,
                    "hp_body_state": "状态未明",
                    "location_now": location_fallback[:120],
                    "relation_social": "关系未明",
                })

        # 若已知角色全部未在正文出现，保底加入主角（若有配置）
        if not characters and protagonist:
            characters.append({
                "name": protagonist,
                "hp_body_state": "状态未明",
                "location_now": location_fallback[:120],
                "relation_social": "状态未明",
            })

        active_hooks = []
        hook = outline.get("closing_hook", "").strip()
        if hook:
            active_hooks.append(hook[:80])

        payload = {
            "chapter_num": chapter_num,
            "characters": characters,
            "world_time": "本章结束时",
            "active_hooks": active_hooks,
        }
        try:
            return ChapterState(**payload).to_dict()
        except Exception as exc:
            logger.warning(f"第 {chapter_num} 章兜底状态构造失败: {exc}")
            return {}

    def _merge_characters_by_name(self, characters: List[Dict]) -> List[Dict]:
        """按角色名覆盖合并，避免状态列表不断重复追加。"""
        merged: Dict[str, Dict] = {}
        unnamed: List[Dict] = []
        for item in characters:
            if not isinstance(item, dict):
                continue
            name = item.get("name")
            if not name:
                unnamed.append(item)
                continue
            if name in merged:
                logger.warning(f"检测到重复角色状态，已合并字段: {name}")
                merged[name] = self._merge_character_record(merged[name], item)
            else:
                merged[name] = item
        return list(merged.values()) + unnamed

    def _save_runtime_state(self, chapter_num: int, chapter_state: Dict):
        """持久化最新状态。"""
        if not chapter_state:
            return

        current_state = self.state_manager.get_state()
        merged_state = dict(current_state)
        if "characters" in merged_state:
            merged_state["characters"] = self._merge_characters_by_name(merged_state["characters"])
        merged_state["active_hooks"] = self._dedupe_strings(list(merged_state.get("active_hooks", []) or []))
        self.state_manager._state = merged_state
        self.state_manager.clear_old_history(settings.state_history_keep_recent)

        chapter_state_path = os.path.join(self.status_dir, f"chapter_{chapter_num}_state.json")
        self.state_store.save_chapter_state(chapter_num, merged_state)
        self._atomic_dump_json(chapter_state_path, merged_state)
        self._atomic_dump_json(self.current_state_path, merged_state)
        self.hook_tracker.save(self.hooks_path)
        logger.info(f"第 {chapter_num} 章角色状态已更新 -> {chapter_state_path} / {self.state_db_path}")

    def update_state_after_chapter(self, chapter_num: int, outline: Dict, chapter_text: str):
        """章节完成后提取并更新状态。"""
        print(f"[状态更新] 第 {chapter_num} 章状态提取 → AI: DeepSeek (deepseek-chat)")
        state_delta = self._extract_state_delta(chapter_num, outline, chapter_text)
        if not state_delta:
            logger.warning(f"第 {chapter_num} 章未产出有效状态增量，保留原状态")
            return

        active_hooks = self._dedupe_strings(list(state_delta.get("active_hooks", []) or []))
        state_delta["active_hooks"] = active_hooks
        for hook in active_hooks:
            hook_id = hook.strip()
            if not hook_id:
                continue
            if hook_id in self.hook_tracker.active_hooks:
                self.hook_tracker.update_hook(hook_id, chapter_num)
            else:
                self.hook_tracker.register_hook(hook_id, hook_id, chapter_num)

        self.state_manager.apply_delta(state_delta)
        self._save_runtime_state(chapter_num, state_delta)

    def generate_chapter(
        self,
        chapter_num: int,
        chapter_outline: Dict,
        prev_chapter_text: Optional[str] = None
    ) -> Optional[str]:
        """
        生成单个章节

        Args:
            chapter_num: 章节序号
            chapter_outline: 章节大纲（dict）
            prev_chapter_text: 上一章文本（用于衔接）

        Returns:
            生成的章节文本，失败返回 None
        """
        logger.log_generation(chapter_num, "start")
        print(f"\n{'='*60}")
        print(f"[第 {chapter_num} 章] 开始生成")
        print(f"{'='*60}")

        # 1. 验证大纲格式
        print(f"[步骤 1/8] 验证大纲格式 → 纯 Python")
        try:
            outline = ChapterOutline(**chapter_outline)
        except Exception as e:
            logger.error(f"章节 {chapter_num} 大纲格式错误: {e}")
            return None

        # 2. 准备上下文
        print(f"[步骤 2/8] 准备上下文（角色状态/连续性/伏笔）→ 纯 Python")
        last_chapter_tail = ""
        if prev_chapter_text:
            last_chapter_tail = prev_chapter_text[-settings.last_chapter_tail_chars:]

        character_names = self._extract_character_names(outline)
        relevant_state = self.state_manager.get_relevant_state(character_names)
        outline_data = outline.dict()
        continuity_brief = self._build_continuity_brief(outline_data, relevant_state, last_chapter_tail)
        hook_reminder = self.hook_tracker.inject_into_prompt(chapter_num)

        # 3. 生成初稿 (DRAFT × 1)
        print(f"[步骤 3/8] 生成初稿 → AI: Qwen (qwen3.5-plus)")
        logger.info(f"[第 {chapter_num} 章] 生成初稿...")
        draft_text = self._generate_draft(
            outline_data,
            relevant_state,
            last_chapter_tail,
            hook_reminder,
            continuity_brief,
        )

        if not draft_text:
            logger.error(f"第 {chapter_num} 章初稿生成失败")
            return None

        # 4. 确定性检查（零成本）
        print(f"[步骤 4/8] 确定性质检（字数/格式/重复）→ 纯 Python（零成本）")
        draft_score, errors = self._score_with_outline(draft_text, outline_data, prev_chapter_text or "")
        self._log_deterministic_errors(chapter_num, errors)
        print(f"         确定性得分: {draft_score}")

        # 4a. 初稿得分极低时，定向重写一次（DRAFT × 1，可选）
        if draft_score < settings.chapter_targeted_redraft_score:
            print(f"[步骤 4a] 得分 {draft_score} 过低，定向重写 → AI: Qwen (qwen3.5-plus)")
            logger.warning(f"[第 {chapter_num} 章] 初稿确定性分 {draft_score} 过低，触发定向重写")
            redrafted = self._targeted_redraft(
                outline_data,
                relevant_state,
                continuity_brief,
                self._build_structural_redraft_critique(draft_score, errors),
            )
            if redrafted:
                draft_text = redrafted
                draft_score, errors = self._score_with_outline(draft_text, outline_data, prev_chapter_text or "")
                self._log_deterministic_errors(chapter_num, errors)

        # 5. 一次性全面升级：逻辑修复 + 润色 (POLISH × 1)
        print(f"[步骤 5/8] 全面升级（逻辑修复+润色）→ AI: Gemini (gemini-3.1-pro-preview-nothinking)")
        logger.info(f"[第 {chapter_num} 章] 全面升级（逻辑修复+润色）...")
        final_text = self._polish_and_fix(draft_text, errors, outline_data, continuity_brief)

        # 6. 终审确定性检查（零成本）
        print(f"[步骤 6/8] 终审确定性检查 → 纯 Python（零成本）")
        final_score, final_errors = self._score_with_outline(final_text, outline_data, prev_chapter_text or "")
        metrics = validator.get_metrics(final_text)
        logger.log_quality(chapter_num, final_score, final_errors)
        logger.debug(f"[第 {chapter_num} 章] metrics={self._json_dumps(metrics)}")
        print(f"         终审得分: {final_score}")

        # 7. 仍不达标时，再一次修复（POLISH × 1，可选）
        if final_score < FINAL_QUALITY_PASS_SCORE:
            print(f"[步骤 7/8] 终审分 {final_score} 未达标，第二次修复 → AI: Gemini (gemini-3.1-pro-preview-nothinking)")
            logger.warning(f"[第 {chapter_num} 章] 终审分 {final_score}，触发第二次修复...")
            self._log_deterministic_errors(chapter_num, final_errors)
            rescued = self._polish_and_fix(final_text, final_errors, outline_data, continuity_brief)
            rescued_score, rescued_errors = self._score_with_outline(rescued, outline_data, prev_chapter_text or "")
            if rescued_score >= final_score:
                final_text = rescued
                final_score = rescued_score
                final_errors = rescued_errors
            logger.log_quality(chapter_num, final_score, final_errors)

        # 8. 质量门禁：确定性分仍不达标时，启用 LLM 二次裁决 + 终极润色 + 重新联合裁决
        if final_score < FINAL_QUALITY_PASS_SCORE and settings.chapter_fail_on_quality_gate:
            print(f"[步骤 8/8] 质量门禁触发 — LLM 初次裁决 → AI: Grok (grok-4-fast-non-reasoning)")
            logger.warning(
                f"[第 {chapter_num} 章] 确定性分 {final_score} 未达阈值 {FINAL_QUALITY_PASS_SCORE}，启动 LLM 二次裁决..."
            )
            llm_score, llm_errors, llm_threshold = self._llm_score_chapter(
                chapter_num, final_text, outline_data, final_score, final_errors
            )
            combined_score = max(final_score, llm_score)
            logger.info(
                f"[第 {chapter_num} 章] 综合评分: 确定性={final_score}, LLM={llm_score}, 综合={combined_score}, LLM建议阈值={llm_threshold}"
            )
            if combined_score >= llm_threshold:
                print(f"[步骤 8/8] LLM 初次裁决通过 → 终极润色 → AI: Gemini (gemini-3.1-pro-preview-nothinking)")
                logger.info(f"[第 {chapter_num} 章] LLM 初次裁决通过（{combined_score} >= {llm_threshold}），触发终极润色...")
            else:
                print(f"[步骤 8/8] LLM 初次裁决未通过 → 终极润色后重新裁决 → AI: Gemini (gemini-3.1-pro-preview-nothinking)")
                logger.warning(f"[第 {chapter_num} 章] LLM 初次裁决未通过（{combined_score} < {llm_threshold}），仍触发终极润色后重新裁决...")

            # 无论初次裁决结果如何，都执行一次终极润色
            all_errors = self._dedupe_issues(final_errors + llm_errors)
            polished_text = self._polish_and_fix(final_text, all_errors, outline_data, continuity_brief)

            # 润色后重新确定性评分
            post_det_score, post_det_errors = self._score_with_outline(polished_text, outline_data, prev_chapter_text or "")

            # 润色后再次 LLM 联合裁决
            print(f"[步骤 8/8] 终极润色后二次 LLM 联合裁决 → AI: Grok (grok-4-fast-non-reasoning)")
            logger.info(f"[第 {chapter_num} 章] 终极润色后启动二次 LLM 联合裁决...")
            post_llm_score, post_llm_errors, post_llm_threshold = self._llm_score_chapter(
                chapter_num, polished_text, outline_data, post_det_score, post_det_errors
            )
            post_combined = max(post_det_score, post_llm_score)
            logger.info(
                f"[第 {chapter_num} 章] 润色后联合评分: 确定性={post_det_score}, LLM={post_llm_score}, 综合={post_combined}, LLM建议阈值={post_llm_threshold}"
            )

            if post_combined >= post_llm_threshold:
                logger.info(f"[第 {chapter_num} 章] 二次联合裁决通过（{post_combined} >= {post_llm_threshold}），接受润色版本")
                final_text = polished_text
                final_score = post_combined
                final_errors = post_det_errors
                logger.log_quality(chapter_num, final_score, final_errors)
            else:
                logger.warning(
                    f"[第 {chapter_num} 章] 二次联合裁决仍不通过（{post_combined} < {post_llm_threshold}），章节作废"
                )
                self._save_rejected_chapter(chapter_num, polished_text, post_det_errors + post_llm_errors)
                logger.error(f"第 {chapter_num} 章未通过最终质量门槛，本次生成作废，终止批量生成。")
                raise QualityGateHardFail(
                    f"第 {chapter_num} 章二次联合裁决未通过（综合分 {post_combined} < LLM建议阈值 {post_llm_threshold}），终止后续章节生成"
                )

        logger.log_generation(chapter_num, "complete", word_count=len(final_text))
        print(f"[第 {chapter_num} 章] 生成完成，字数: {len(final_text)}，最终得分: {final_score}")
        print(f"{'='*60}\n")
        return final_text

    def _generate_draft(
        self,
        outline: Dict,
        state: Dict,
        last_tail: str,
        hook_reminder: str,
        continuity_brief: str,
        must_fix_steps: Optional[List[str]] = None,
        rewrite_brief: str = "",
    ) -> Optional[str]:
        """生成初稿"""
        system_prompt = self._get_draft_system_prompt()
        state_brief = self._build_state_brief(state, self._names_in_outline(outline))
        outline_brief = self._build_outline_brief(outline)
        opening_template = self._build_opening_crisis_template(outline, continuity_brief)
        opening_bridge = self._build_opening_bridge(last_tail, outline)
        scene_blueprint = self._build_scene_blueprint(outline, continuity_brief, must_fix_steps)
        target_chars = int(outline.get("word_target") or settings.draft_min_chars)
        must_fix_lines = "\n".join(
            f"- {item}" for item in self._dedupe_issues(list(must_fix_steps or []))[:4]
        ) or "- 无，按大纲直接输出最优版本"

        # 本章写法技法：pacing_tag 差异化指令 + 内容类型技法
        pacing_tag = str(outline.get("pacing_tag", "") or "")
        pacing_skill = self._get_pacing_skill(pacing_tag)
        chapter_skill = self._get_chapter_skill(outline)
        skill_lines = []
        if pacing_skill:
            skill_lines.append(pacing_skill)
        if chapter_skill:
            skill_lines.append(chapter_skill)
        skill_section = "\n\n".join(skill_lines) if skill_lines else "按大纲直接输出最强版本。"

        user_prompt = f"""请根据以下章节大纲，扩写为完整的网文章节正文。

{hook_reminder}

## 开篇承接硬模板
{opening_bridge}

## 连续性摘要
{continuity_brief}

## 本次必须修复
{must_fix_lines}

## 定向重写说明
{rewrite_brief or '首稿模式：按大纲直接写最强版本。'}

## 前300字危机模板
{opening_template}

## 场景执行骨架
{scene_blueprint}

## 角色状态摘要
{state_brief}

## 章节大纲摘要
{outline_brief}

## 本章写法技法
{skill_section}

## 上一章尾部原文（可选参考）
{last_tail if last_tail else '（本章为第一章或采用连续性摘要代替）'}

## 输出要求
- 目标字数：至少 {max(settings.draft_min_chars, target_chars)} 字，最多 {settings.draft_max_chars} 字
- 对话占比目标 ≥ 20%：每个冲突/博弈场景必须有至少2-3轮台词交锋，不能只用叙述带过
- 每段不超过3行，动作段与对话段交替
- 第一屏不能先铺背景，必须先落冲突、挑衅、赌注或危机余波
- 若跨时段/跨地点，必须先写过渡句，再进入新场景
- 全文控制在 6 到 8 个短场景内，每个场景只保留最强动作、反应和推进
- 中段至少完成一次"主角主动出手 -> 对手失衡 -> 围观者反应"的反应链
- 如果目标字数装不下，优先保住开篇危机、核心冲突、关键爽点和章末钩子，删掉解释性描写
- 最后一句话必须是钩子
- 仅输出小说正文，不要任何说明
"""

        return llm_client.call(
            TaskType.DRAFT,
            system_prompt,
            user_prompt,
            temperature=settings.draft_temperature,
            max_tokens=self._draft_max_tokens(outline),
        )

    def _targeted_redraft(
        self,
        outline: Dict,
        state: Dict,
        continuity_brief: str,
        critique_data: Dict,
        extra_feedback: str = "",
    ) -> Optional[str]:
        """当审核分数过低时，直接按 must_fix_steps 重新起草。"""
        best_text: Optional[str] = None
        for attempt in range(settings.chapter_targeted_redraft_attempts):
            logger.info(f"[定向重写] 尝试 {attempt + 1}/{settings.chapter_targeted_redraft_attempts}")
            redraft_text = self._generate_draft(
                outline,
                state,
                last_tail="",
                hook_reminder="",
                continuity_brief=continuity_brief,
                must_fix_steps=list(critique_data.get("must_fix_steps", []) or []),
                rewrite_brief=self._build_targeted_redraft_brief(critique_data, extra_feedback),
            )
            if redraft_text:
                best_text = redraft_text
                break
        return best_text

    def _polish_and_fix(
        self,
        text: str,
        errors: List[str],
        outline: Dict,
        continuity_brief: str,
    ) -> str:
        """一次性全面升级：确定性错误修复 + 逻辑修复 + 文风润色。
        替代原来的 review_strict → quality_check → polish 链，节省 2-3 次模型调用。
        """
        system_prompt = self._get_polish_system_prompt()
        error_section = ""
        if errors:
            error_lines = "\n".join(f"{i + 1}. {e}" for i, e in enumerate(errors[:8]))
            error_section = f"""
═══════════════════════════════
【确定性问题——必须全部修复，不得遗漏】
═══════════════════════════════
{error_lines}
"""
        char_count = len(text)
        if char_count < settings.draft_min_chars:
            length_instruction = f"⚠️ 字数要求：原文仅 {char_count} 字，不足最低要求 {settings.draft_min_chars} 字。必须通过补写动作细节、对话交锋、反应链来扩写到 {settings.draft_min_chars}-{settings.draft_max_chars} 字范围内，不得省略。"
        elif char_count > settings.draft_max_chars:
            length_instruction = f"⚠️ 字数要求：原文 {char_count} 字，超出上限 {settings.draft_max_chars} 字。请删减冗余描写、空转段落，控制在 {settings.draft_min_chars}-{settings.draft_max_chars} 字范围内。"
        else:
            length_instruction = f"字数要求：原文 {char_count} 字，保持在 {settings.draft_min_chars}-{settings.draft_max_chars} 字范围内。"

        user_prompt = f"""请按系统指令对本章执行"一次性全面升级"：先修逻辑结构，再做文风润色，在同一次输出中完成。

{length_instruction}
{error_section}
═══════════════════════════════
【连续性硬约束——改写不得违反以下任何一条】
═══════════════════════════════
{continuity_brief if continuity_brief else "无额外连续性约束。"}

═══════════════════════════════
【章节大纲（用于检查情节一致性）】
═══════════════════════════════
{self._json_dumps(outline)}

═══════════════════════════════
【改稿完成后自查清单】
═══════════════════════════════
□ 确定性问题列表是否逐条修复？
□ 角色位置/伤势/关系是否与连续性约束一致？
□ 因果逻辑是否完整，没有无理由的跳跃？
□ 章末最后一句是否为具体的悬念/危机信号？
□ 每个爽点是否有反应链？
□ 是否存在禁用词或AI腔句式？

═══════════════════════════════
【待改稿章节正文】
═══════════════════════════════
{text}"""

        polished = llm_client.call(
            TaskType.POLISH,
            system_prompt,
            user_prompt,
            temperature=0.15,
            max_tokens=settings.draft_max_chars * 2,
        )

        return polished if polished and len(polished) > max(100, len(text) * 0.6) else text

    def _llm_score_chapter(self, chapter_num: int, text: str, outline: Dict, det_score: int, det_errors: List[str]) -> tuple[int, List[str], int]:
        """用 Grok 对章节进行综合评分，返回 (llm_score, llm_errors)。
        仅在确定性评分未通过时调用，作为二次裁决。
        """
        det_errors_text = "\n".join(f"- {e}" for e in det_errors) or "无"
        system_prompt = """你是番茄小说平台的资深编辑，负责对网文章节进行综合质量评分。

评分维度（满分100）：
1. 开篇吸引力（20分）：前300字是否有压迫/冲突/危机，是否立刻抓住读者
2. 情节推进（20分）：节拍是否清晰，因果是否成立，主角是否主动
3. 爽点与反应链（20分）：爽点是否够劲，是否有对手失衡+围观反应
4. 对话质量（15分）：对话是否推进剧情，是否有情绪和信息量，非水对白
5. 章末钩子（15分）：最后是否有具体悬念/危机/反转，能否驱动追读
6. 文风与可读性（10分）：是否口语化，段落是否短，是否有AI腔

输出格式（只输出JSON，不解释）：
{
  "score": 85,
  "issues": ["问题1", "问题2"],
  "pass_threshold": 76
}

其中 pass_threshold 是你认为本文应该使用的通过阈值（结合文章内容给出，范围60-85）。
如果文章整体可读性强、故事流畅、有追读感，即使有细节瑕疵也应给出较低阈值（60-70）。
如果文章存在明显的逻辑断裂、平淡无聊、完全没有钩子，给出较高阈值（75-85）。"""

        user_prompt = f"""请对以下第 {chapter_num} 章进行综合评分。

【确定性规则已检测到的问题（供参考，不必全部采纳）】
{det_errors_text}
确定性评分：{det_score}/100

【章节大纲（用于判断情节是否达成）】
{self._json_dumps(outline)}

【章节正文】
{text}"""

        result = llm_client.call(
            TaskType.LLM_SCORE,
            system_prompt,
            user_prompt,
            json_mode=True,
            max_tokens=512,
            use_cache=False,
        )
        if not result:
            logger.warning(f"[第 {chapter_num} 章] LLM 评分返回空，跳过二次裁决")
            return det_score, det_errors, FINAL_QUALITY_PASS_SCORE

        try:
            data = self._parse_state_json(result)
            llm_score = int(data.get("score", det_score) or det_score)
            llm_errors = [str(e) for e in (data.get("issues") or [])]
            llm_threshold = int(data.get("pass_threshold", FINAL_QUALITY_PASS_SCORE) or FINAL_QUALITY_PASS_SCORE)
            logger.info(f"[第 {chapter_num} 章] LLM评分={llm_score}，LLM建议阈值={llm_threshold}，确定性分={det_score}")
            # 返回 LLM 分数和 LLM 建议的通过阈值（编码进 llm_errors[0] 供调用方读取）
            return llm_score, llm_errors, llm_threshold
        except Exception as exc:
            logger.warning(f"[第 {chapter_num} 章] LLM 评分解析失败: {exc}")
            return det_score, det_errors, FINAL_QUALITY_PASS_SCORE

    def _get_draft_system_prompt(self) -> str:
        from config.prompt_loader import get_prompt
        return get_prompt("draft_system_prompt")

    def _get_draft_system_prompt_INLINE_BACKUP(self) -> str:
        """已迁移到 config/prompts.yaml，此方法保留供紧急回退用。"""
        return """你是专门为番茄小说写爆款网文的资深作者。你的目标是写出让读者停不下来的章节。

【番茄网文铁律】
1. 开篇即钩：第一段必须有冲突、挑衅、危机或追问，不能先铺背景
2. 爽点密度：每600字≥1个爽点（对手失衡/反应链/局势翻转）
3. 对话主导：对话占比 ≥ 20%，对白必须带推进和情绪，不要水对白
4. 短段落：每段≤3行，动作段和对话段交替出现
5. 章末钩子：最后一句必须是具体的悬念/危机/即将发生的事，驱动读者点下一章

【主角台词极简法则】（E5：头部作者核心写法）
- 主角开口：短句优先（≤20字），不解释逻辑，用行动而非语言表态
- 对手/反派开口：允许长台词，越详细傲慢越好，为主角的简短反击铺垫落差
- 主角绝不在对抗中高声解释战术或喊出自己的逻辑，保留信息差到行动发生后
- 弱写：「洛烬冷声道："你以为你赢了，但你不知道我早就——"」
- 强写：「洛烬没说话，只抬起了右手。」
- 每个冲突场景至少2-3轮台词交锋：动作+短台词+对手反应，嘲讽/要挟/谈判比礼貌对话更出彩

【番茄吸引力要求】
- 前300字必须出现：压迫、冲突、危机、嘲讽、倒计时、反杀机会中的至少一种
- 主角必须主动做决定，不能长时间被动旁观（连续500字内主角要有动作/决定/开口）
- 每个情节节拍都要有明确推进，不允许空转解释
- 爽点必须写完整四步：敌方轻视/傲慢（具体行为）→主角冷静应对→打脸慢镜头（3-5句，放大通常半句带过的瞬间）→三层反应（当事人崩溃+旁观者哑声+一个有地位的人色变）。漏掉第4层是爽感减半的最常见原因。
- 每个爽点/胜利后，主角必须有反直觉的次级情绪：胜利→冷算下一步代价；屈辱→记下细节而非愤怒；获得能力→立刻意识到随之而来的麻烦。高手写完爽点立刻埋代价。

【能力/系统展示法则】（E6：系统文专用）
- 能力首秀：感官轰炸（声/光/痛/热至少2种）+ 慢镜头3-5句 + 周围人/环境愣住
- 二次使用：展示学习曲线，主角熟练调用，暗示更大潜力但不全透
- 三次+：出乎意料的战术活用，让读者惊呼「原来还能这样用」
- 永远不能写「他使用了能力，击败了对手」——怎么用才是爽点，结果是最后才说的

【禁止】
- AI腔词汇：交织、羁绊、见证、洗礼、命运的齿轮、油然而生等
- 文青腔：深邃、沧桑、灵魂深处等
- 说教腔：首先、其次、总而言之等
- 连续3段以上纯叙述，中间没有任何对话或短反应
- 内心戏超过连续2句（每500字最多1句纯内心独白，其余全部行动化）
- 主角在紧张场景中长篇分析局势：改为一个决定+一句话交代逻辑
- 场景过渡用「不知不觉」「时间悄然流逝」「就这样」等空洞时间词，改用物理动作触发：「他走出仓房，才注意到天已经彻底黑了。」
"""

    def _get_polish_system_prompt(self) -> str:
        from config.prompt_loader import get_prompt
        return get_prompt("polish_system_prompt")

    def _get_polish_system_prompt_INLINE_BACKUP(self) -> str:
        """已迁移到 config/prompts.yaml，此方法保留供紧急回退用。"""
        return """你是番茄小说平台的终审改稿编辑。你的任务是对一篇已完成的网文章节做"一次性全面升级"：先修逻辑和结构缺陷，再做文风润色。两件事在同一次输出里完成，不要分开。

你不是在写新稿，而是在改稿。不得增删核心情节、不得改变角色立场、不得修改世界观设定。

═══════════════════════════════
【第一优先级：逻辑与结构修复】（先于一切文风改写执行）
═══════════════════════════════

■ 连续性硬修复
- 检查角色位置、伤势、任务、关系是否与"连续性约束"一致，如有矛盾必须改正
- 检查时间线是否合理：如果跨时段/跨地点，前300字内必须有过渡句
- 检查上一章尾部危机是否在本章开篇被承接，若开头直接跳切到新场景必须补过渡

■ 因果链修复
- 检查每个情节节拍的因果是否成立：A发生→为什么会导致B？如果逻辑跳跃必须补一句桥接
- 检查主角的行动是否有明确动机支撑，不允许"主角突然做了X但没有任何理由"
- 检查对手/障碍是否有合理反应，不允许对手失衡没有原因

■ 情节节奏修复
- 检查是否有超过300字的场景空转（写了但没有推进剧情、没有冲突升级、没有信息传递）
- 如果存在空转段落，压缩为2-3句或直接删除，用更强的动作/冲突替代
- 检查主角是否全程被动旁观超过400字，如果是，改写为主角主动介入或做出决定

■ 硬性错误修复（来自系统传入的【确定性问题】列表）
- 如果用户消息中包含"确定性问题"列表，必须逐条修复，不得遗漏
- 这些是规则判定的硬错误，优先级高于主观改写判断

═══════════════════════════════
【第二优先级：文风润色】（逻辑修复完成后执行）
═══════════════════════════════

■ P0 - 章末钩子（最高优先级）
- 最后一句必须是具体的悬念/危机/反转信号，包含"谁+做了什么/发现了什么/即将面对什么"
- 五种钩子模板（根据章节节奏择优）：
  · 悬念型（build-up）：「他看清了那张脸，脚步骤然停住。」
  · 危机叠加型（climax/escalation）：「就在这时，门外响起了不该在这里出现的脚步声。」
  · 能力觉醒前夜型（twist）：「蓝图界面悄然弹出，洛烬的瞳孔骤然收缩。」
  · 信息反转型（twist）：「直到看清那枚徽记，他才意识到自己的判断，全错了。」
  · 被迫选择型（escalation/cooldown）：「对面的人收起了笑意：'你现在只有两个选择。'」
- 空洞钩子必须删除重写：「这一夜注定不平静」「某种预感」「命运改变了什么」「一切都变了」→ 这些是零信息句，读者不会追读
- 弱钩子："这一夜，注定不会平静。" ← 禁止，空洞无信息
- 强钩子："门外的脚步声停了——但门把手，正在缓缓转动。"

■ P1 - 爽点反应链补写（E2：打脸四步完整格式）
- 爽点四步检查，缺任何一步都必须补写：
  1. 敌方轻视/傲慢（具体行为，不能只写「不屑一顾」这种空洞描述）
  2. 主角冷静应对（不急不缓，掌控节奏，不喊口号）
  3. 打脸慢镜头（3-5句放大通常半句带过的瞬间——出手→对手失衡→细节特写）
  4. 三层反应：当事人崩溃/愣住 → 旁观者哑声/死寂 → 一个有地位的人色变/皱眉（第4层是最常见缺失项）
- 弱写法："他一拳击飞了对手。"
- 强写法："拳风撕开空气，陈峰的身体像断线风筝一样砸穿擂台边栏。全场死寂了半秒——然后哗然。裁判的手都在抖。台上那名看台贵宾缓缓放下了茶盏。"
- 原文有爽点但缺第3、4步的，补1-3句即可，不要大段扩写

■ P2 - 开篇冲击力
- 第一段必须落在动作/冲突/危机/情绪冲击上，不能先铺背景
- 开篇三段内读者必须知道"本章核心矛盾是什么"

■ P3 - 对话提速
- 单条台词不超过40字；超过的拆成"动作+短台词+动作"的节奏
- 对话之间必须夹带微动作，不允许三句以上纯台词连排
- 不推进剧情的水对白直接删掉

■ P4 - 段落节奏
- 每段不超过3行（约90字）
- 动作段落和对话段落交替出现
- 超过200字的连续描写必须拆开

■ P5 - 去AI腔与口语化
- 禁止词汇：交织、羁绊、见证、洗礼、命运的齿轮、错综复杂、深邃、沧桑、
  灵魂深处、油然而生、与此同时、在这一刻、话音刚落、不禁、令人、宛如、
  仿佛（连续出现3次以上）、某种、弥漫着、呈现出、轰然、悄然、裹挟、诉说着
- 禁止在章末总结主角品质或插入哲理感悟
- 叙述语言贴近网文读者习惯，短句为主

═══════════════════════════════
【改写纪律】
═══════════════════════════════
1. 不得改变任何剧情事实（谁赢谁输、谁在哪里、谁受何伤、时间线、因果）
2. 不得增加原文没有的情节、角色、设定
3. 字数目标在用户消息中指定，必须达到；若原文字数不足，必须通过扩写情节细节、动作反应、场景描写来补足
4. 连续性约束（在用户消息中提供）是硬性限制
5. 直接输出改写后的完整正文，不要任何解释或标记"""

def process_chapters_batch(
    start: int,
    end: int,
    chapter_json_path: str,
    chapter_dir: str,
    status_dir: str
):
    """批量处理章节"""
    with open(chapter_json_path, 'r', encoding='utf-8') as f:
        chapters = json.load(f)

    if isinstance(chapters, dict) and "chapters" in chapters:
        chapters = chapters["chapters"]
    if not isinstance(chapters, list):
        raise ValueError(f"章节大纲格式不正确: {chapter_json_path}")
    if start < 1 or end < start:
        raise ValueError(f"章节范围无效: start={start}, end={end}。要求 start >= 1 且 end >= start")

    chapters = sorted(chapters, key=lambda item: item["chapter_num"])

    generator = ChapterGenerator(chapter_dir, status_dir)
    generator._preflight_check()

    selected_chapters = [
        item for item in chapters
        if isinstance(item, dict) and start <= int(item.get("chapter_num", 0) or 0) <= end
    ]
    if not selected_chapters:
        logger.warning(f"未找到章节号位于 {start}-{end} 的大纲，跳过批处理")
        return

    for outline in selected_chapters:
        chapter_num = outline["chapter_num"]

        logger.info(f"\n{'='*50}")
        logger.info(f"正在处理第 {chapter_num} 章")

        save_path = os.path.join(chapter_dir, f"chapter_{chapter_num}.txt")
        if os.path.exists(save_path):
            logger.info(f"第 {chapter_num} 章已存在，跳过生成")
            chapter_state = generator.state_store.load_chapter_state(chapter_num)
            if chapter_state:
                generator.state_manager = StateManager(chapter_state, history_limit=settings.state_history_keep_recent)
                logger.info(f"已从 SQLite 同步第 {chapter_num} 章状态")
            else:
                state_path = os.path.join(status_dir, f"chapter_{chapter_num}_state.json")
                if os.path.exists(state_path):
                    try:
                        generator.state_manager.load_json(state_path)
                        logger.info(f"已从 JSON 同步第 {chapter_num} 章状态")
                    except (OSError, json.JSONDecodeError, ValueError) as exc:
                        generator._quarantine_runtime_file(state_path, str(exc))
                        generator.state_manager = StateManager(history_limit=settings.state_history_keep_recent)
                        logger.warning(f"第 {chapter_num} 章 JSON 状态损坏，已回退为空状态: {exc}")
            time.sleep(settings.inter_chapter_delay)
            continue

        # 读取上一章
        prev_text = None
        prev_chapter_num = chapter_num - 1
        if prev_chapter_num >= 1:
            prev_path = os.path.join(chapter_dir, f"chapter_{prev_chapter_num}.txt")
            if os.path.exists(prev_path):
                with open(prev_path, 'r', encoding='utf-8') as f:
                    prev_text = f.read()

        # 生成章节
        try:
            text = generator.generate_chapter(chapter_num, outline, prev_text)
        except QualityGateHardFail as exc:
            logger.error(f"[批量生成终止] {exc}")
            break

        if text:
            # 保存
            generator._atomic_write_text(save_path, text)
            logger.info(f"第 {chapter_num} 章已保存")
            generator.update_state_after_chapter(chapter_num, outline, text)

        time.sleep(settings.inter_chapter_delay)

if __name__ == "__main__":
    import sys

    if len(sys.argv) < 3:
        print("用法: python chapter_generator_v2.py <start> <end>")
        sys.exit(1)

    start = int(sys.argv[1])
    end = int(sys.argv[2])

    script_dir = os.path.dirname(os.path.abspath(__file__))
    json_dir = os.path.join(script_dir, "json_file")
    chapter_json = os.path.join(json_dir, "chapter_all.json")
    chapter_dir = os.path.join(json_dir, "chapter_text")
    status_dir = os.path.join(json_dir, "chapter_status")

    os.makedirs(chapter_dir, exist_ok=True)
    os.makedirs(status_dir, exist_ok=True)

    process_chapters_batch(start, end, chapter_json, chapter_dir, status_dir)
