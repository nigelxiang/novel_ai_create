"""发布前统稿层。

处理已经生成好的章节正文，输出独立的发布版正文、标题 manifest 和发布版状态。

第一版约束：
1. 保持章节数量不变。
2. 不回写原始 chapter_text / chapter_status。
3. 只做边界微调、标题强化、尾钩强化。
4. 为发布版单独生成状态文件与 SQLite 状态库。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import tempfile
from dataclasses import dataclass
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

from chapter_generator_v2 import ChapterGenerator
from config.settings import settings
from core.hook_tracker import HookTracker
from core.llm_client import SmartLLMClient, TaskType
from core.sqlite_state_store import SQLiteStateStore
from core.state_manager import StateManager
from utils.logger import StructuredLogger


REPEATED_HOOK_SUFFIXES = [
    "下一刻，局势再次翻面，更大的真相与危机已经同时逼近。",
    "更大的真相与危机已经同时逼近。",
]

WEAK_TITLE_TOKENS = {
    "开始", "继续", "变化", "异动", "变故", "风波", "对峙", "抉择", "准备", "余波", "危机"
}

ACTION_HINTS = (
    "抬", "压", "砸", "冲", "扑", "扯", "拧", "退", "躲", "斩", "按", "抓", "踹", "喝", "盯", "开口", "决定"
)


def _atomic_write_text(target_path: Path, content: str) -> None:
    directory = target_path.parent
    directory.mkdir(parents=True, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(prefix="release_", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.replace(temp_path, target_path)
    finally:
        if os.path.exists(temp_path):
            os.remove(temp_path)


def _atomic_dump_json(target_path: Path, payload: Dict[str, Any]) -> None:
    _atomic_write_text(target_path, json.dumps(payload, ensure_ascii=False, indent=2))


def _normalize_text(text: str) -> str:
    return re.sub(r"\s+", "", text or "")


def _text_changed(left: str, right: str) -> bool:
    return _normalize_text(left) != _normalize_text(right)


def _coerce_int(value: Any) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _snapshot_hooks_up_to_chapter(payload: Dict[str, Any], chapter_limit: int) -> Dict[str, Dict[str, Any]]:
    """按章节上限截断 Hook 快照，避免中途重跑时带入未来状态。"""
    snapshot: Dict[str, Dict[str, Any]] = {}
    for hook_id, raw_meta in (payload or {}).items():
        if not isinstance(raw_meta, dict):
            continue

        planted_at = _coerce_int(raw_meta.get("planted_at"))
        if planted_at is None or planted_at > chapter_limit:
            continue

        meta = dict(raw_meta)
        last_mentioned = _coerce_int(meta.get("last_mentioned")) or planted_at
        meta["last_mentioned"] = min(last_mentioned, chapter_limit)

        resolved_at = _coerce_int(meta.get("resolved_at"))
        if resolved_at is not None and resolved_at <= chapter_limit:
            meta["resolved_at"] = resolved_at
            meta["status"] = "resolved"
        else:
            meta.pop("resolved_at", None)
            meta["status"] = "active"

        snapshot[str(hook_id)] = meta

    return snapshot


def _compute_changed_fields(
    source_title: str,
    release_title: str,
    source_text: str,
    release_text: str,
    hinted_fields: Iterable[str],
) -> List[str]:
    """以最终落盘结果为准，重新计算真正生效的字段变更。"""
    actual = {field for field in hinted_fields if field not in {"title", "text", "hook"}}
    if (source_title or "").strip() != (release_title or "").strip():
        actual.add("title")
    if _text_changed(source_text, release_text):
        actual.add("text")
        if "hook" in hinted_fields:
            actual.add("hook")
    return sorted(actual)


def _parse_json_object(raw_text: str) -> Dict[str, Any]:
    text = (raw_text or "").strip()
    if not text:
        raise json.JSONDecodeError("empty response", text, 0)

    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?", "", text).strip()
        text = re.sub(r"```$", "", text).strip()

    try:
        payload = json.loads(text)
        if isinstance(payload, dict):
            return payload
    except json.JSONDecodeError:
        pass

    decoder = json.JSONDecoder()
    for index, char in enumerate(text):
        if char != "{":
            continue
        try:
            payload, _ = decoder.raw_decode(text[index:])
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict):
            return payload

    raise json.JSONDecodeError("no valid json object", text, 0)


@dataclass(frozen=True)
class ReleasePaths:
    project_root: Path
    json_dir: Path
    chapter_json_path: Path
    source_chapter_dir: Path
    source_status_dir: Path
    release_chapter_dir: Path
    release_status_dir: Path
    manifest_path: Path

    @classmethod
    def default(cls, project_root: Optional[Path] = None) -> "ReleasePaths":
        root = project_root or Path(__file__).resolve().parent
        json_dir = root / "json_file"
        return cls(
            project_root=root,
            json_dir=json_dir,
            chapter_json_path=json_dir / "chapter_all.json",
            source_chapter_dir=json_dir / "chapter_text",
            source_status_dir=json_dir / "chapter_status",
            release_chapter_dir=json_dir / "release_chapters",
            release_status_dir=json_dir / "release_status",
            manifest_path=json_dir / "release_manifest.json",
        )


class ReleaseProcessor:
    """发布前统稿处理器。"""

    def __init__(
        self,
        paths: ReleasePaths,
        overlap_threshold: float = 0.55,
        dry_run: bool = False,
    ):
        self.paths = paths
        self.overlap_threshold = overlap_threshold
        self.dry_run = dry_run
        self.logger = StructuredLogger("release_processor")
        self.editor_client = SmartLLMClient()
        self.release_generator = ChapterGenerator(
            str(self.paths.release_chapter_dir),
            str(self.paths.release_status_dir),
        )
        self._ensure_dirs()
        self._preflight_check()

    def _ensure_dirs(self) -> None:
        self.paths.release_chapter_dir.mkdir(parents=True, exist_ok=True)
        self.paths.release_status_dir.mkdir(parents=True, exist_ok=True)

    def _preflight_check(self) -> None:
        required_tasks = [
            TaskType.RELEASE_PROCESSOR,
            TaskType.STATE_EXTRACT,
            TaskType.STATE_UPDATE,
        ]
        for task_type in required_tasks:
            self.editor_client.ensure_task_available(task_type)

    def _load_manifest(self) -> Dict[str, Any]:
        if not self.paths.manifest_path.exists():
            return {
                "metadata": {
                    "version": 1,
                    "chapter_json_path": str(self.paths.chapter_json_path),
                    "source_chapter_dir": str(self.paths.source_chapter_dir),
                    "release_chapter_dir": str(self.paths.release_chapter_dir),
                    "release_status_dir": str(self.paths.release_status_dir),
                },
                "chapters": {},
            }

        try:
            with self.paths.manifest_path.open("r", encoding="utf-8") as handle:
                payload = json.load(handle)
        except (OSError, json.JSONDecodeError) as exc:
            self.logger.warning(f"release manifest 读取失败，已重置: {exc}")
            return {"metadata": {}, "chapters": {}}

        if not isinstance(payload, dict):
            return {"metadata": {}, "chapters": {}}
        payload.setdefault("metadata", {})
        payload.setdefault("chapters", {})
        return payload

    def _load_outlines(self) -> Dict[int, Dict[str, Any]]:
        with self.paths.chapter_json_path.open("r", encoding="utf-8") as handle:
            payload = json.load(handle)
        chapters = payload.get("chapters") if isinstance(payload, dict) else payload
        if not isinstance(chapters, list):
            raise ValueError(f"章节大纲格式不正确: {self.paths.chapter_json_path}")
        outlines: Dict[int, Dict[str, Any]] = {}
        for item in chapters:
            if not isinstance(item, dict):
                continue
            chapter_num = int(item.get("chapter_num", 0) or 0)
            if chapter_num <= 0:
                continue
            outlines[chapter_num] = item
        return outlines

    def _load_source_text(self, chapter_num: int) -> str:
        path = self.paths.source_chapter_dir / f"chapter_{chapter_num}.txt"
        with path.open("r", encoding="utf-8") as handle:
            return handle.read()

    def _source_text_path(self, chapter_num: int) -> Path:
        return self.paths.source_chapter_dir / f"chapter_{chapter_num}.txt"

    def _release_text_path(self, chapter_num: int) -> Path:
        return self.paths.release_chapter_dir / f"chapter_{chapter_num}_release.txt"

    def _release_state_path(self, chapter_num: int) -> Path:
        return self.paths.release_status_dir / f"chapter_{chapter_num}_state.json"

    def _chapter_numbers(self, outlines: Dict[int, Dict[str, Any]], start: int, end: int) -> List[int]:
        chapter_numbers = [num for num in sorted(outlines) if start <= num <= end]
        if not chapter_numbers:
            raise ValueError(f"未找到章节号位于 {start}-{end} 的大纲")
        return chapter_numbers

    def _sha256(self, text: str) -> str:
        return hashlib.sha256((text or "").encode("utf-8")).hexdigest()

    def _first_chunk(self, text: str, limit: int = 220) -> str:
        stripped = (text or "").strip()
        if not stripped:
            return ""
        paragraphs = [part.strip() for part in stripped.splitlines() if part.strip()]
        chunk = []
        total = 0
        for paragraph in paragraphs:
            chunk.append(paragraph)
            total += len(paragraph)
            if total >= limit:
                break
        return "\n".join(chunk)[:limit]

    def _last_chunk(self, text: str, limit: int = 220) -> str:
        stripped = (text or "").strip()
        if not stripped:
            return ""
        paragraphs = [part.strip() for part in stripped.splitlines() if part.strip()]
        chunk: List[str] = []
        total = 0
        for paragraph in reversed(paragraphs):
            chunk.insert(0, paragraph)
            total += len(paragraph)
            if total >= limit:
                break
        return "\n".join(chunk)[-limit:]

    def _last_sentence(self, text: str) -> str:
        if not text:
            return ""
        parts = [segment.strip() for segment in re.split(r"[\n。！？!?]", text) if segment.strip()]
        return parts[-1] if parts else text[-80:]

    def _longest_common_span(self, left: str, right: str) -> int:
        a = _normalize_text(left)
        b = _normalize_text(right)
        if not a or not b:
            return 0
        matcher = SequenceMatcher(None, a, b)
        return matcher.find_longest_match(0, len(a), 0, len(b)).size

    def _similarity(self, left: str, right: str) -> float:
        a = _normalize_text(left)
        b = _normalize_text(right)
        if not a or not b:
            return 0.0
        return SequenceMatcher(None, a, b).ratio()

    def _is_weak_title(self, title: str) -> bool:
        stripped = (title or "").strip()
        if len(stripped) < 4:
            return True
        return stripped in WEAK_TITLE_TOKENS

    def _has_templated_hook(self, text: str, outline: Dict[str, Any]) -> bool:
        hook = str(outline.get("closing_hook", "") or "")
        last_sentence = self._last_sentence(text)
        return any(pattern in hook or pattern in last_sentence for pattern in REPEATED_HOOK_SUFFIXES)

    def _opening_lacks_new_action(self, prev_text: str, current_text: str) -> bool:
        opening = self._first_chunk(current_text, limit=160)
        if not opening:
            return False
        if any(action in opening for action in ACTION_HINTS):
            return False
        return self._similarity(self._last_chunk(prev_text, limit=160), opening) >= self.overlap_threshold

    def _pair_issues(
        self,
        current_title: str,
        current_text: str,
        current_outline: Dict[str, Any],
        next_title: str,
        next_text: str,
        next_outline: Dict[str, Any],
    ) -> List[str]:
        issues: List[str] = []
        tail = self._last_chunk(current_text)
        head = self._first_chunk(next_text)
        ratio = self._similarity(tail, head)
        if ratio >= self.overlap_threshold:
            issues.append(f"边界复述偏高(sim={ratio:.2f})")
        shared = self._longest_common_span(tail, head)
        if shared >= 14:
            issues.append(f"相邻章节存在连续复写({shared}字)")
        if self._opening_lacks_new_action(current_text, next_text):
            issues.append("下一章开头缺少新动作，承接更像复述")
        if self._is_weak_title(current_title):
            issues.append("当前章标题偏弱")
        if self._is_weak_title(next_title):
            issues.append("下一章标题偏弱")
        if self._has_templated_hook(current_text, current_outline):
            issues.append("当前章尾钩命中模板句")
        if self._has_templated_hook(next_text, next_outline):
            issues.append("下一章尾钩命中模板句")
        return issues

    def _single_chapter_issues(self, title: str, text: str, outline: Dict[str, Any]) -> List[str]:
        issues: List[str] = []
        if self._is_weak_title(title):
            issues.append("标题偏弱")
        if self._has_templated_hook(text, outline):
            issues.append("尾钩命中模板句")
        last_sentence = self._last_sentence(text)
        if len(last_sentence) < 10:
            issues.append("最后一句过短，追读驱动不足")
        return issues

    def _build_pair_prompt(
        self,
        current_num: int,
        next_num: int,
        current_title: str,
        current_text: str,
        current_outline: Dict[str, Any],
        next_title: str,
        next_text: str,
        next_outline: Dict[str, Any],
        issues: Sequence[str],
    ) -> str:
        issue_lines = "\n".join(f"- {item}" for item in issues) or "- 无明显硬伤，但仍需强化番茄发布观感"
        return f"""请对连续两章做发布前统稿，目标是适配番茄男频热门小说：保持故事连贯整体、修复逻辑漏洞、提升追读与目录点击。

【硬约束】
1. 保持章节数量不变，仍然是第 {current_num} 章和第 {next_num} 章。
2. 允许在两章边界做小幅移动、删掉重复句、压缩复述，但不能删除关键情节，不能凭空新增大剧情。
3. 不能改坏人物关系、地点、时间线、伏笔方向。
4. 当前章最后一句必须是具体钩子；下一章前两段必须有新动作/新决定，不能只是重复上一章最后一句。
5. 标题要像番茄目录标题：2-12字，具体、有画面、有冲突，不要空泛，不要像流水账。
6. 主动修正逻辑漏洞：时间线矛盾、人物能力前后不符、地点跳跃、情节因果断裂，必须修复并在 logic_issues 中说明。
7. 保持男频爽文节奏：主角行动有动机，爽点落地有力，不拖沓。
8. 不要输出 markdown，不要解释，只输出 JSON。

【本次问题】
{issue_lines}

【当前章大纲】
{json.dumps(current_outline, ensure_ascii=False)}

【下一章大纲】
{json.dumps(next_outline, ensure_ascii=False)}

【当前章原标题】
{current_title}

【当前章正文】
{(current_text or "").strip()}

【下一章原标题】
{next_title}

【下一章正文】
{(next_text or "").strip()}

输出格式：
{{
  "current": {{
    "title": "强化后的当前章标题",
    "text": "当前章发布版正文",
    "changed_fields": ["title", "text", "hook"]
  }},
  "next": {{
    "title": "强化后的下一章标题",
    "text": "下一章发布版正文",
    "changed_fields": ["title", "text"]
  }},
  "boundary_note": "一句话说明本次边界如何调整",
  "logic_issues": ["发现并修复的逻辑问题，无则空数组"],
  "risk_flags": []
}}"""

    def _build_single_prompt(
        self,
        chapter_num: int,
        title: str,
        text: str,
        outline: Dict[str, Any],
        issues: Sequence[str],
    ) -> str:
        issue_lines = "\n".join(f"- {item}" for item in issues) or "- 主要是强化标题与尾钩"
        return f"""请对单章做发布前轻量统稿，目标是强化目录标题和章末钩子、修复章内逻辑漏洞，不改变该章核心情节。

【硬约束】
1. 不允许新增大剧情，不允许改坏人物关系、地点、时间线。
2. 标题要像番茄目录标题：2-12字，具体、有画面、有冲突。
3. 最后一句必须是具体钩子，不能用模板尾句。
4. 主动修正章内逻辑漏洞：时间线、人物能力、地点、因果等，发现即修复，并在 logic_issues 中说明。
5. 只输出 JSON。

【本次问题】
{issue_lines}

【章节大纲】
{json.dumps(outline, ensure_ascii=False)}

【原标题】
{title}

【正文】
{(text or "").strip()}

输出格式：
{{
  "title": "强化后的标题",
  "text": "发布版正文",
  "changed_fields": ["title", "hook"],
  "boundary_note": "若无边界调整可写单章强化",
  "logic_issues": ["发现并修复的逻辑问题，无则空数组"],
  "risk_flags": []
}}"""

    def _revise_pair(
        self,
        current_num: int,
        next_num: int,
        current_title: str,
        current_text: str,
        current_outline: Dict[str, Any],
        next_title: str,
        next_text: str,
        next_outline: Dict[str, Any],
        issues: Sequence[str],
    ) -> Optional[Dict[str, Any]]:
        system_prompt = "你是番茄男频小说的发布前统稿编辑，深谙爽文节奏与读者追读心理，擅长消除边界复述、强化标题和尾钩、修复逻辑漏洞，保持故事整体连贯。"
        user_prompt = self._build_pair_prompt(
            current_num,
            next_num,
            current_title,
            current_text,
            current_outline,
            next_title,
            next_text,
            next_outline,
            issues,
        )
        result = self.editor_client.call(
            TaskType.RELEASE_PROCESSOR,
            system_prompt,
            user_prompt,
            json_mode=True,
            max_retries=2,
        )
        if not result:
            return None
        try:
            payload = _parse_json_object(result)
        except json.JSONDecodeError as exc:
            self.logger.warning(f"第 {current_num}->{next_num} 章统稿 JSON 解析失败: {exc}")
            return None

        current = payload.get("current") or {}
        next_payload = payload.get("next") or {}
        current_title_new = str(current.get("title", "") or "").strip() or current_title
        next_title_new = str(next_payload.get("title", "") or "").strip() or next_title
        current_text_new = str(current.get("text", "") or "").strip() or current_text
        next_text_new = str(next_payload.get("text", "") or "").strip() or next_text

        return {
            "current": {
                "title": current_title_new,
                "text": current_text_new,
                "changed_fields": list(current.get("changed_fields") or []),
            },
            "next": {
                "title": next_title_new,
                "text": next_text_new,
                "changed_fields": list(next_payload.get("changed_fields") or []),
            },
            "boundary_note": str(payload.get("boundary_note", "") or "pair-revised").strip(),
            "logic_issues": list(payload.get("logic_issues") or []),
            "risk_flags": list(payload.get("risk_flags") or []),
        }

    def _revise_single(
        self,
        chapter_num: int,
        title: str,
        text: str,
        outline: Dict[str, Any],
        issues: Sequence[str],
    ) -> Optional[Dict[str, Any]]:
        system_prompt = "你是番茄男频小说的发布前统稿编辑，深谙爽文节奏，擅长强化单章标题和章末钩子，并修复章内逻辑漏洞。"
        user_prompt = self._build_single_prompt(chapter_num, title, text, outline, issues)
        result = self.editor_client.call(
            TaskType.RELEASE_PROCESSOR,
            system_prompt,
            user_prompt,
            json_mode=True,
            max_retries=2,
        )
        if not result:
            return None
        try:
            payload = _parse_json_object(result)
        except json.JSONDecodeError as exc:
            self.logger.warning(f"第 {chapter_num} 章单章统稿 JSON 解析失败: {exc}")
            return None
        return {
            "title": str(payload.get("title", "") or "").strip() or title,
            "text": str(payload.get("text", "") or "").strip() or text,
            "changed_fields": list(payload.get("changed_fields") or []),
            "boundary_note": str(payload.get("boundary_note", "") or "single-revised").strip(),
            "logic_issues": list(payload.get("logic_issues") or []),
            "risk_flags": list(payload.get("risk_flags") or []),
        }

    def _validate_revised_length(self, chapter_num: int, revised_text: str, source_text: str) -> str:
        rev_len = len(revised_text)
        if rev_len < 1550:
            self.logger.warning(f"第 {chapter_num} 章修订版仅 {rev_len} 字符(< 1550)，回退到源文")
            return source_text
        if rev_len < 1800:
            self.logger.warning(f"第 {chapter_num} 章修订版 {rev_len} 字符(< 1800)，偏少但接受")
        return revised_text

    def _load_state_snapshot(self, status_dir: Path, chapter_num: int) -> Optional[Dict[str, Any]]:
        sqlite_path = status_dir / "character_state.sqlite3"
        if sqlite_path.exists():
            try:
                payload = SQLiteStateStore(str(sqlite_path)).load_chapter_state(chapter_num)
            except Exception as exc:  # pragma: no cover - defensive logging
                self.logger.warning(f"读取 SQLite 状态失败: {exc}")
                payload = None
            if payload:
                return payload

        state_path = status_dir / f"chapter_{chapter_num}_state.json"
        if not state_path.exists():
            return None
        try:
            with state_path.open("r", encoding="utf-8") as handle:
                payload = json.load(handle)
        except (OSError, json.JSONDecodeError) as exc:
            self.logger.warning(f"读取状态文件失败: {state_path} {exc}")
            return None
        return payload if isinstance(payload, dict) else None

    def _load_hook_snapshot(self, hook_path: Path, chapter_num: int) -> bool:
        """读取并裁剪 Hook 快照，只保留目标章节之前的状态。"""
        if not hook_path.exists():
            return False
        try:
            with hook_path.open("r", encoding="utf-8") as handle:
                payload = json.load(handle)
        except (OSError, json.JSONDecodeError) as exc:
            self.logger.warning(f"读取 Hook 文件失败: {hook_path} {exc}")
            return False
        if not isinstance(payload, dict):
            self.logger.warning(f"Hook 文件根节点不是对象，已忽略: {hook_path}")
            return False
        self.release_generator.hook_tracker.active_hooks = _snapshot_hooks_up_to_chapter(payload, chapter_num)
        return True

    def _seed_release_state(self, start_chapter: int) -> None:
        self.release_generator.state_manager = StateManager(history_limit=settings.state_history_keep_recent)
        self.release_generator.hook_tracker = HookTracker()

        if start_chapter <= 1:
            return

        previous_chapter = start_chapter - 1
        snapshot = self._load_state_snapshot(self.paths.release_status_dir, previous_chapter)
        if snapshot is None:
            snapshot = self._load_state_snapshot(self.paths.source_status_dir, previous_chapter)

        if snapshot:
            self.release_generator.state_manager = StateManager(
                snapshot,
                history_limit=settings.state_history_keep_recent,
            )

        for hook_path in (
            self.paths.release_status_dir / "hooks.json",
            self.paths.source_status_dir / "hooks.json",
        ):
            if self._load_hook_snapshot(hook_path, previous_chapter):
                break

    def process_range(self, start: int, end: int) -> Dict[str, Any]:
        outlines = self._load_outlines()
        chapter_numbers = self._chapter_numbers(outlines, start, end)

        source_texts = {num: self._load_source_text(num) for num in chapter_numbers}
        working_texts = dict(source_texts)
        source_titles = {num: str(outlines[num].get("title", "") or "").strip() or f"第{num}章" for num in chapter_numbers}
        working_titles = dict(source_titles)
        changed_fields: Dict[int, set[str]] = {num: set() for num in chapter_numbers}
        boundary_notes: Dict[int, str] = {num: "copy-through" for num in chapter_numbers}
        review_flags: Dict[int, List[str]] = {num: [] for num in chapter_numbers}
        logic_issues_map: Dict[int, List[str]] = {num: [] for num in chapter_numbers}

        # 统一落地修订结果，避免单章和双章分支各自维护一套赋值逻辑。
        def apply_revision(
            chapter_num: int,
            revised: Dict[str, Any],
            *,
            note: Optional[str] = None,
            logic_issues: Optional[Sequence[str]] = None,
            risk_flags: Optional[Sequence[str]] = None,
        ) -> None:
            working_titles[chapter_num] = revised["title"]
            working_texts[chapter_num] = self._validate_revised_length(
                chapter_num,
                revised["text"],
                source_texts[chapter_num],
            )
            changed_fields[chapter_num].update(revised["changed_fields"])
            if note is not None:
                boundary_notes[chapter_num] = note
            if logic_issues is not None:
                logic_issues_map[chapter_num] = list(logic_issues)
            if risk_flags is not None:
                review_flags[chapter_num] = list(risk_flags)

        # manifest 里的最终状态只看真正会写入磁盘的标题和正文。
        def build_manifest_entry(chapter_num: int, release_path: Path, release_text: str) -> Dict[str, Any]:
            actual_changed_fields = _compute_changed_fields(
                source_titles[chapter_num],
                working_titles[chapter_num],
                source_texts[chapter_num],
                release_text,
                changed_fields[chapter_num],
            )
            text_changed = "text" in actual_changed_fields
            title_changed = "title" in actual_changed_fields
            return {
                "status": "dry-run" if self.dry_run else "released",
                "source_text_path": str(self._source_text_path(chapter_num)),
                "release_text_path": str(release_path),
                "source_title": source_titles[chapter_num],
                "release_title": working_titles[chapter_num],
                "changed_fields": actual_changed_fields,
                "boundary_note": boundary_notes[chapter_num] if text_changed else ("title-only" if title_changed else "copy-through"),
                "risk_flags": review_flags[chapter_num] if text_changed else [],
                "logic_issues": logic_issues_map[chapter_num] if text_changed else [],
                "source_hash": self._sha256(source_texts[chapter_num]),
                "release_state_path": str(self._release_state_path(chapter_num)),
                "processed_at": datetime.now().isoformat(),
            }

        if len(chapter_numbers) == 1:
            only_num = chapter_numbers[0]
            issues = self._single_chapter_issues(working_titles[only_num], working_texts[only_num], outlines[only_num])
            if issues:
                revised = self._revise_single(only_num, working_titles[only_num], working_texts[only_num], outlines[only_num], issues)
                if revised:
                    apply_revision(
                        only_num,
                        revised,
                        note=revised["boundary_note"],
                        logic_issues=revised["logic_issues"],
                        risk_flags=revised["risk_flags"],
                    )
        else:
            for index, current_num in enumerate(chapter_numbers[:-1]):
                next_num = chapter_numbers[index + 1]
                issues = self._pair_issues(
                    working_titles[current_num],
                    working_texts[current_num],
                    outlines[current_num],
                    working_titles[next_num],
                    working_texts[next_num],
                    outlines[next_num],
                )
                if not issues:
                    continue
                self.logger.info(f"统稿边界 {current_num}->{next_num}: {'; '.join(issues)}")
                revised = self._revise_pair(
                    current_num,
                    next_num,
                    working_titles[current_num],
                    working_texts[current_num],
                    outlines[current_num],
                    working_titles[next_num],
                    working_texts[next_num],
                    outlines[next_num],
                    issues,
                )
                if not revised:
                    boundary_notes[current_num] = "model-fallback"
                    continue
                apply_revision(
                    current_num,
                    revised["current"],
                    note=revised["boundary_note"],
                    logic_issues=revised["logic_issues"],
                    risk_flags=revised["risk_flags"],
                )
                apply_revision(next_num, revised["next"])
                if revised["logic_issues"]:
                    self.logger.info(f"第 {current_num}->{next_num} 章逻辑修复: {'; '.join(revised['logic_issues'])}")

            last_num = chapter_numbers[-1]
            tail_issues = self._single_chapter_issues(working_titles[last_num], working_texts[last_num], outlines[last_num])
            if tail_issues:
                revised = self._revise_single(last_num, working_titles[last_num], working_texts[last_num], outlines[last_num], tail_issues)
                if revised:
                    apply_revision(
                        last_num,
                        revised,
                        note=revised["boundary_note"],
                        logic_issues=revised["logic_issues"],
                        risk_flags=revised["risk_flags"],
                    )

        manifest = self._load_manifest()
        manifest["metadata"].update(
            {
                "last_processed_range": [start, end],
                "processed_at": datetime.now().isoformat(),
                "release_model_task": TaskType.RELEASE_PROCESSOR.value,
                "overlap_threshold": self.overlap_threshold,
            }
        )

        self._seed_release_state(chapter_numbers[0])
        if not self.dry_run:
            self.paths.release_chapter_dir.mkdir(parents=True, exist_ok=True)
            self.paths.release_status_dir.mkdir(parents=True, exist_ok=True)

        for chapter_num in chapter_numbers:
            release_text = working_texts[chapter_num].strip()
            if not release_text:
                raise ValueError(f"第 {chapter_num} 章发布版正文为空")
            release_path = self._release_text_path(chapter_num)
            if not self.dry_run:
                _atomic_write_text(release_path, f"{working_titles[chapter_num]}\n\n{release_text}")
                self.release_generator.update_state_after_chapter(chapter_num, outlines[chapter_num], release_text)

            manifest["chapters"][str(chapter_num)] = build_manifest_entry(chapter_num, release_path, release_text)

        if not self.dry_run:
            _atomic_dump_json(self.paths.manifest_path, manifest)

        self.logger.info(
            f"发布前统稿完成: chapters={chapter_numbers[0]}-{chapter_numbers[-1]} dry_run={self.dry_run} output={self.paths.release_chapter_dir}"
        )
        return manifest


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="发布前统稿层：处理已生成章节，输出发布版正文与发布版状态")
    parser.add_argument("start", type=int, help="起始章节号")
    parser.add_argument("end", type=int, help="结束章节号")
    parser.add_argument("--chapter-json", dest="chapter_json", help="章节大纲 JSON 路径")
    parser.add_argument("--source-dir", dest="source_dir", help="原始章节正文目录")
    parser.add_argument("--source-status-dir", dest="source_status_dir", help="原始章节状态目录")
    parser.add_argument("--release-dir", dest="release_dir", help="发布版章节输出目录")
    parser.add_argument("--release-status-dir", dest="release_status_dir", help="发布版状态目录")
    parser.add_argument("--manifest", dest="manifest_path", help="发布版 manifest 路径")
    parser.add_argument("--overlap-threshold", type=float, default=0.55, help="边界复述相似度阈值，默认 0.55")
    parser.add_argument("--dry-run", action="store_true", help="仅跑统稿，不写文件")
    return parser


def resolve_paths(args: argparse.Namespace) -> ReleasePaths:
    defaults = ReleasePaths.default()
    return ReleasePaths(
        project_root=defaults.project_root,
        json_dir=defaults.json_dir,
        chapter_json_path=Path(args.chapter_json).expanduser() if args.chapter_json else defaults.chapter_json_path,
        source_chapter_dir=Path(args.source_dir).expanduser() if args.source_dir else defaults.source_chapter_dir,
        source_status_dir=Path(args.source_status_dir).expanduser() if args.source_status_dir else defaults.source_status_dir,
        release_chapter_dir=Path(args.release_dir).expanduser() if args.release_dir else defaults.release_chapter_dir,
        release_status_dir=Path(args.release_status_dir).expanduser() if args.release_status_dir else defaults.release_status_dir,
        manifest_path=Path(args.manifest_path).expanduser() if args.manifest_path else defaults.manifest_path,
    )


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    if args.start < 1 or args.end < args.start:
        raise ValueError("章节区间不合法")

    paths = resolve_paths(args)
    processor = ReleaseProcessor(
        paths=paths,
        overlap_threshold=args.overlap_threshold,
        dry_run=args.dry_run,
    )
    processor.process_range(args.start, args.end)


if __name__ == "__main__":
    main()