"""确定性验证器 - 零 LLM 成本的规则检查"""
import re
from typing import List, Tuple, Dict, Optional


class DeterministicValidator:
    """确定性验证器 - 使用代码规则检查，不依赖 LLM"""

    # 禁用词列表（AI腔）
    BANNED_WORDS = [
        # 明确的 AI 腔套话
        "交织", "羁绊", "见证", "洗礼", "命运的齿轮", "错综复杂",
        "弥漫着", "呈现出", "宿命", "裹挟", "诉说着",
        "深邃", "沧桑", "灵魂深处", "内心深处",
        "这便是", "正是因为", "油然而生",
        "与此同时", "在这一刻", "就在这时", "话音刚落",
        # 说教/总结腔
        "总而言之", "值得一提的是",
    ]

    # 总结性词汇（章末禁用）
    SUMMARY_WORDS = ["总之", "总而言之", "这就是", "这便是", "由此可见"]

    # 空洞钩子模式（章末禁用——零信息预感句，读者不会追读）
    HOLLOW_HOOK_PATTERNS = [
        "注定不会平静", "注定不平静", "注定不凡", "注定不简单",
        "这一夜注定", "某种预感", "某种感觉涌上",
        "预示着什么", "一切都变了", "一切将会改变",
        "新的篇章", "命运的转折点", "命运就此改变",
        "改变了他的命运", "悄然改变了一切",
    ]

    def __init__(self, min_chars: int = 2500, max_chars: int = 3500):
        self.min_chars = min_chars
        self.max_chars = max_chars

    def _extract_dialogues(self, text: str) -> List[str]:
        """提取正文中的对话内容，兼容中文/英文引号。"""
        patterns = [
            r'“([^”]{1,200})”',
            r'"([^"\n]{1,200})"',
            r'「([^」]{1,200})」',
            r'『([^』]{1,200})』',
        ]
        dialogues: List[str] = []
        for pattern in patterns:
            dialogues.extend(re.findall(pattern, text, re.DOTALL))
        return dialogues

    def _extract_last_sentence(self, text: str) -> str:
        """提取章末最后一句，便于检查钩子强度。"""
        if not text:
            return ""
        parts = [segment.strip() for segment in re.split(r'[\n。！？!?]', text) if segment.strip()]
        return parts[-1] if parts else text[-60:]

    def _has_opening_tension(self, text: str) -> bool:
        """判断开篇是否具备足够抓人的压迫感或冲突感。"""
        opening = text[:300]
        tension_words = [
            '冷笑', '怒', '杀', '血', '危险', '危机', '爆', '追', '逃', '拦', '压', '警报', '倒计时',
            '来不及', '糟了', '住手', '跪下', '滚', '断', '出手', '反杀', '威压', '黑影', '脚步声',
            '死斗', '筹码', '挑衅', '逼战', '巨手', '心跳', '掷', '砸', '绞肉机',
            '刀光', '剑影', '警告', '威胁', '沉默', '冷漠', '轻蔑', '不屑', '嘲讽', '对峙',
            '拔刀', '出剑', '攻击', '防御', '闪避', '撤退', '追击', '围攻', '包围',
            '震惊', '愣住', '倒吸', '哗然', '变色', '失声',
        ]
        punctuation_markers = ['？', '！', '?', '!']
        dialogue_early = '”' in opening or '”' in opening
        return any(marker in opening for marker in tension_words + punctuation_markers) or dialogue_early

    def _has_strong_ending_hook(self, text: str) -> bool:
        """判断章末是否具备番茄风格的追读钩子。"""
        closing = text[-200:]
        last_sentence = self._extract_last_sentence(closing)
        suspense_markers = [
            '却', '但', '然而', '下一秒', '忽然', '门外', '背后', '竟然', '没想到', '问题是', '真相',
            '代价', '声音', '脚步声', '黑影', '还没结束', '只剩', '如果', '直到', '可这时', '可偏偏',
            '突然', '猛然', '这时', '就在', '没想到', '不对', '等等', '危险',
            '盯', '注视', '凝视', '渗入', '转动', '响起',
            '睁开', '绑定', '吞噬', '入侵', '触碰', '蔓延', '破皮',
        ]
        punctuation_markers = ['？', '！', '?', '!', '——', '…']
        return any(marker in last_sentence for marker in suspense_markers + punctuation_markers)

    def validate(self, text: str, prev_text: str = "") -> Tuple[bool, List[str]]:
        """
        执行 15 维确定性检查 + 时间逻辑校验

        Args:
            text: 当前章节文本
            prev_text: 上一章节文本（用于时间逻辑校验，可选）

        Returns:
            (是否通过, 错误列表)
        """
        errors = []

        # 规则 1: 字数检查（超出上限500字以内不扣分，给自然段落收尾留余地）
        char_count = len(text)
        if char_count < self.min_chars and (self.min_chars - char_count) > 500:
            errors.append(f"字数不足: {char_count} < {self.min_chars}")
        elif char_count > self.max_chars + 500:
            errors.append(f"字数超出: {char_count} > {self.max_chars}")

        # 规则 2: 禁用词检查
        found_banned = []
        for word in self.BANNED_WORDS:
            if word in text:
                found_banned.append(word)
        if found_banned:
            errors.append(f"包含禁用词: {', '.join(found_banned[:5])}")

        # 规则 3: 段落长度检查
        paragraphs = [p for p in text.split('\n') if p.strip()]
        long_paras = [i for i, p in enumerate(paragraphs) if len(p) > 300]
        if long_paras:
            errors.append(f"存在 {len(long_paras)} 个超长段落（>300字）")

        # 规则 4: 对话占比检查（12%，按引号内字数/全文字数，实际含对话行占比约为此值的1.5倍）
        dialogues = self._extract_dialogues(text)
        dialogue_chars = sum(len(d) for d in dialogues)
        dialogue_ratio = dialogue_chars / char_count if char_count > 0 else 0
        if dialogue_ratio < 0.12:
            errors.append(f"对话占比过低: {dialogue_ratio:.1%} < 12%")

        # 规则 5: 章末钩子检查
        last_100 = text[-100:] if len(text) > 100 else text
        has_summary = any(word in last_100 for word in self.SUMMARY_WORDS)
        if has_summary:
            errors.append("章末是总结句，缺少悬念钩子")

        # 规则 6: 格式完整性检查
        if text.count('"') % 2 != 0 or text.count('“') != text.count('”'):
            errors.append("引号未闭合")

        # 规则 7: AI 残留检查
        ai_artifacts = ['[此处需扩写]', 'User:', 'Assistant:', 'Note:', '```']
        found_artifacts = [a for a in ai_artifacts if a in text]
        if found_artifacts:
            errors.append(f"包含 AI 残留: {', '.join(found_artifacts)}")

        # 规则 8: 截断检查
        if text.endswith('...') or text.endswith('……'):
            errors.append("文章疑似在半句话处截断")

        # 规则 9: 连续重复检查
        repeated = self._check_repetition(text)
        if repeated:
            errors.append(f"存在连续重复: {repeated}")

        # 规则 10: 开篇吸引力检查（合并前100字冲突词+前300字张力，只报一条）
        if not self._has_opening_tension(text):
            errors.append("开篇吸引力不足：前300字缺少危机、压迫、冲突或悬念")

        # 规则 11: 台词长度检查（放宽到 80 字，50 字太严）
        long_dialogues = [d for d in dialogues if len(d) > 80]
        if long_dialogues:
            errors.append(f"存在 {len(long_dialogues)} 个过长台词（>80字）")

        # 规则 12: 连续描写检查（超过300字无对话，跳过开篇第一段）
        parts = re.split(r'”[^”]*”|”[^”\n]*”|「[^」]*」|『[^』]*』', text)
        long_parts = [p for p in parts[1:] if len(p) > 300]  # parts[0]是开篇，豁免
        if long_parts:
            errors.append("存在超过300字的连续描写（非开篇）")

        # 规则 13: 爽点密度检查（每600字至少1个爽点关键词）
        coolness_words = [
            '震惊', '愣住', '脸色', '倒吸', '哗然', '突破', '碾压', '打脸', '吞噬', '同化', '绞碎', '反噬',
            '失声', '死寂', '炸裂', '共振', '抽搐', '砸穿', '撕裂', '崩塌', '炸开', '暴起', '骤缩',
            '剧颤', '惊呼', '变色', '蒙了', '懵了', '发抖', '冷笑', '嘲讽', '碾平', '断裂', '绷断',
            '血溅', '倒飞', '横扫', '痉挛', '喷血', '跌退', '崩飞', '炸裂', '刺穿',
        ]
        segments = [text[i:i+600] for i in range(0, len(text), 600)]
        low_coolness = [i for i, seg in enumerate(segments) if not any(w in seg for w in coolness_words)]
        if low_coolness:
            errors.append(f"爽点密度不足：第 {low_coolness[0]+1} 段（600字）缺少爽点")

        # 规则 14: 主角被动检查（连续500字主角无动作）
        action_words = ['他', '我', '洛烬', '出手', '冷笑', '抬手', '转身', '开口', '盯着', '弯腰', '捡起', '迈步', '咬牙', '压住', '撑住', '抓住', '按住', '挥手', '砌筑', '构筑', '搭起', '踏入']
        segments_500 = [text[i:i+500] for i in range(0, len(text), 500)]
        passive = [i for i, seg in enumerate(segments_500) if sum(seg.count(w) for w in action_words) < 3]
        if passive:
            errors.append(f"主角过于被动：第 {passive[0]+1} 段（500字）主角动作不足")

        # 规则 15: 情绪词滥用检查
        emotion_overuse = ['非常', '十分', '极其', '无比', '异常']
        overuse_count = sum(text.count(w) for w in emotion_overuse)
        if overuse_count > 5:
            errors.append(f"情绪词滥用: 出现 {overuse_count} 次")

        # 规则 15.5: 章末钩子强度检查
        if not self._has_strong_ending_hook(text):
            errors.append("章末钩子强度不足：最后一句缺少明确悬念或追读驱动")

        # 规则 15.6: 空洞钩子检测（预感型/命运型总结句，零信息量）
        last_sentence = self._extract_last_sentence(text[-200:] if len(text) > 200 else text)
        hollow_hit = next((p for p in self.HOLLOW_HOOK_PATTERNS if p in last_sentence), None)
        if hollow_hit:
            errors.append(f"章末钩子空洞：含「{hollow_hit}」等预感型/命运型总结句，读者不会追读，必须改为具体悬念")

        # 新增：时间逻辑校验（需要 prev_text）
        if prev_text:
            err = self._check_time_anchor_repeat(text, prev_text)
            if err:
                errors.append(err)

            err = self._check_night_transition(text, prev_text)
            if err:
                errors.append(err)

        return len(errors) == 0, errors

    def score_text(self, text: str, prev_text: str = "") -> Tuple[int, List[str]]:
        """返回规则分数与错误列表。"""
        passed, errors = self.validate(text, prev_text)
        if passed:
            return 100, errors

        return self.score_from_errors(errors), errors

    def score_from_errors(self, errors: List[str]) -> int:
        """根据错误列表计算规则分数。"""
        if not errors:
            return 100

        severe_markers = ["字数", "引号", "AI 残留", "截断", "时间逻辑", "开篇吸引力", "章末钩子", "爽点密度"]
        score = 100
        for error in errors:
            penalty = 6
            if any(marker in error for marker in severe_markers):
                penalty = 10
            score -= penalty
        return max(score, 0)

    def _check_time_anchor_repeat(self, text: str, prev_text: str) -> Optional[str]:
        """规则 16：检测时间锚点是否与上章重复（倒计时未推进）"""
        countdown_pattern = r'D[-−](\d+)|末世第(\d+)[天日]|第(\d+)[天日]'

        current_times = re.findall(countdown_pattern, text)
        prev_times = re.findall(countdown_pattern, prev_text) if prev_text else []

        if current_times and prev_times:
            def extract_num(matches):
                nums = []
                for m in matches:
                    for v in m:
                        if v:
                            nums.append(int(v))
                return min(nums) if nums else None

            curr_min = extract_num(current_times)
            prev_min = extract_num(prev_times)

            if curr_min is not None and prev_min is not None:
                if curr_min == prev_min:
                    return f"⚠️ 时间逻辑：倒计时 D-{curr_min} 与上章相同，未推进"
                if curr_min > prev_min:
                    return f"⚠️ 时间逻辑：倒计时从 D-{prev_min} 倒退到 D-{curr_min}"

        return None

    def _check_night_transition(self, text: str, prev_text: str) -> Optional[str]:
        """规则 17：检测跨夜/跨日时是否有过渡描写"""
        time_markers = {
            "morning": ["清晨", "黎明", "天亮", "早上", "早晨"],
            "evening": ["黄昏", "傍晚", "日落", "夕阳"],
            "night": ["深夜", "夜里", "午夜", "黑夜"],
            "noon": ["正午", "中午", "午时"],
        }

        def detect_period(t: str):
            for period, markers in time_markers.items():
                for m in markers:
                    if m in t:
                        return period
            return None

        prev_period = detect_period(prev_text[-200:]) if prev_text else None
        curr_period = detect_period(text[:200])

        big_jumps = [
            ("evening", "morning"), ("night", "morning"),
            ("morning", "night"), ("noon", "night"),
        ]

        if prev_period and curr_period:
            if (prev_period, curr_period) in big_jumps:
                transition_words = ["次日", "翌日", "第二天", "一夜", "入夜", "天色"]
                has_transition = any(w in text[:300] for w in transition_words)
                if not has_transition:
                    return f"⚠️ 时间逻辑：从{prev_period}跳到{curr_period}，缺少时间过渡描写"

        return None

    def _check_time_paradox(self, text: str) -> Optional[str]:
        """规则 18：检测章节内的明显时间悖论（简化版，仅记录不报错）"""
        return None

    def _check_repetition(self, text: str, threshold: int = 3) -> str:
        """检查连续重复的短语"""
        sentences = [sentence.strip() for sentence in re.split(r'[。！？]', text) if sentence.strip()]
        for i in range(len(sentences) - threshold):
            window = sentences[i:i+threshold]
            normalized_window = [re.sub(r'[\W_—…-]+', '', item) for item in window]
            if all(len(item) <= 2 for item in normalized_window):
                continue
            if len(set(window)) < threshold:  # 有重复
                return window[0][:20] + "..."
        return ""

    def get_metrics(self, text: str) -> Dict:
        """获取文本指标（用于监控）"""
        char_count = len(text)
        paragraphs = [p for p in text.split('\n') if p.strip()]
        dialogues = self._extract_dialogues(text)
        dialogue_chars = sum(len(d) for d in dialogues)

        return {
            "char_count": char_count,
            "paragraph_count": len(paragraphs),
            "dialogue_ratio": dialogue_chars / char_count if char_count > 0 else 0,
            "avg_paragraph_length": char_count / len(paragraphs) if paragraphs else 0,
            "banned_word_count": sum(1 for w in self.BANNED_WORDS if w in text)
        }
