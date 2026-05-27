"""状态管理器 - 支持增量更新和历史追踪"""
from typing import Dict, Any, List, Optional
import json
import copy
import os
import tempfile


class StateManager:
    """状态管理器 - Immutable 模式，支持 JSON Delta"""

    def __init__(self, initial_state: Optional[Dict[str, Any]] = None, history_limit: Optional[int] = 10):
        self._state = initial_state or {}
        self._history: List[Dict[str, Any]] = [copy.deepcopy(self._state)]
        self._history_limit = history_limit

    def apply_delta(self, delta: Dict[str, Any]) -> Dict[str, Any]:
        """
        应用增量更新，返回新状态（immutable）

        Args:
            delta: 增量更新数据

        Returns:
            更新后的新状态
        """
        new_state = self._deep_merge(self._state, delta)
        self._state = new_state
        self._history.append(copy.deepcopy(new_state))
        if self._history_limit is not None:
            self.clear_old_history(self._history_limit)
        return new_state

    def _deep_merge(self, base: dict, delta: dict) -> dict:
        """深度合并字典，返回新字典"""
        result = copy.deepcopy(base)
        for key, value in delta.items():
            if key in result and isinstance(result[key], dict) and isinstance(value, dict):
                result[key] = self._deep_merge(result[key], value)
            elif key in result and isinstance(result[key], list) and isinstance(value, list):
                result[key] = self._merge_lists(result[key], value)
            else:
                result[key] = copy.deepcopy(value)
        return result

    def _merge_lists(self, base: List[Any], delta: List[Any]) -> List[Any]:
        combined = copy.deepcopy(base) + copy.deepcopy(delta)
        non_empty_items = [item for item in combined if item not in (None, "")]
        if not non_empty_items:
            return combined

        if all(isinstance(item, dict) for item in non_empty_items) and any("name" in item for item in non_empty_items):
            return self._merge_named_records(combined)

        if all(not isinstance(item, (dict, list, set, tuple)) for item in non_empty_items):
            return self._dedupe_scalars(combined)

        return combined

    def _merge_named_records(self, items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        merged: List[Dict[str, Any]] = []
        index_by_name: Dict[str, int] = {}
        for item in items:
            cloned = copy.deepcopy(item)
            name = str(cloned.get("name", "") or "").strip() if isinstance(cloned, dict) else ""
            if not name:
                merged.append(cloned)
                continue
            if name in index_by_name:
                existing_idx = index_by_name[name]
                merged[existing_idx] = self._deep_merge(merged[existing_idx], cloned)
            else:
                index_by_name[name] = len(merged)
                merged.append(cloned)
        return merged

    def _dedupe_scalars(self, items: List[Any]) -> List[Any]:
        deduped: List[Any] = []
        seen = set()
        for item in items:
            marker = json.dumps(item, ensure_ascii=False, sort_keys=True) if isinstance(item, (dict, list)) else item
            if marker in seen:
                continue
            seen.add(marker)
            deduped.append(copy.deepcopy(item))
        return deduped

    def _atomic_write_json(self, filepath: str, payload: Dict[str, Any]) -> None:
        directory = os.path.dirname(filepath) or "."
        os.makedirs(directory, exist_ok=True)
        fd, temp_path = tempfile.mkstemp(prefix='state_', suffix='.json', dir=directory)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
            os.replace(temp_path, filepath)
        finally:
            if os.path.exists(temp_path):
                os.remove(temp_path)

    def get_state(self) -> Dict[str, Any]:
        """获取当前状态（返回副本）"""
        return copy.deepcopy(self._state)

    def get_relevant_state(self, character_names: List[str]) -> Dict[str, Any]:
        """
        只返回相关角色的状态（减少 token 消耗）

        Args:
            character_names: 需要的角色名列表

        Returns:
            过滤后的状态
        """
        characters = self._state.get("characters", [])
        if isinstance(characters, list):
            filtered_chars = [
                c for c in characters
                if isinstance(c, dict) and c.get("name") in character_names
            ]
        else:
            filtered_chars = []

        return {
            "characters": filtered_chars,
            "world_time": self._state.get("world_time"),
            "active_hooks": self._state.get("active_hooks", [])
        }

    def rollback(self, steps: int = 1) -> Dict[str, Any]:
        """回滚到之前的状态"""
        if len(self._history) > steps:
            self._state = copy.deepcopy(self._history[-(steps + 1)])
            self._history = self._history[:-(steps)]
        return self.get_state()

    def get_history_size(self) -> int:
        """获取历史记录数量"""
        return len(self._history)

    def clear_old_history(self, keep_recent: int = 10):
        """清理旧历史，只保留最近 N 条"""
        if len(self._history) > keep_recent:
            self._history = self._history[-keep_recent:]

    def export_json(self, filepath: str):
        """导出当前状态到 JSON 文件"""
        self._atomic_write_json(filepath, self._state)

    def load_json(self, filepath: str):
        """从 JSON 文件加载状态"""
        with open(filepath, 'r', encoding='utf-8') as f:
            loaded_state = json.load(f)
        if not isinstance(loaded_state, dict):
            raise ValueError("状态文件根节点必须是 JSON 对象")
        self._state = loaded_state
        self._history = [copy.deepcopy(self._state)]
        if self._history_limit is not None:
            self.clear_old_history(self._history_limit)
