"""缓存机制 - 减少重复 API 调用"""
import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Optional
from datetime import datetime, timedelta

from config.settings import settings


class GenerationCache:
    """生成缓存 - 缓存 LLM 调用结果"""

    def __init__(self, cache_dir: str | None = None, ttl_hours: int | None = None):
        """
        Args:
            cache_dir: 缓存目录
            ttl_hours: 缓存有效期（小时）
        """
        resolved_dir = Path(cache_dir or settings.cache_dir).expanduser()
        self.cache_dir = resolved_dir
        self.ttl = timedelta(hours=ttl_hours or settings.cache_ttl_hours)
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    def _is_safe_cache_file(self, path: Path) -> bool:
        return path.exists() and path.is_file() and not path.is_symlink() and path.parent == self.cache_dir

    def _unlink_cache_file(self, path: Path) -> None:
        if not self._is_safe_cache_file(path):
            return
        try:
            path.unlink()
        except FileNotFoundError:
            return
        except OSError:
            return

    def _load_cache_entry(self, path: Path) -> Optional[dict]:
        if not self._is_safe_cache_file(path):
            return None
        try:
            with path.open('r', encoding='utf-8') as f:
                data = json.load(f)
        except (OSError, json.JSONDecodeError):
            self._unlink_cache_file(path)
            return None

        if not isinstance(data, dict):
            self._unlink_cache_file(path)
            return None

        if 'timestamp' not in data or 'result' not in data:
            self._unlink_cache_file(path)
            return None
        return data

    def _atomic_write_json(self, path: Path, payload: dict) -> None:
        fd, temp_path = tempfile.mkstemp(prefix='cache_', suffix='.json', dir=str(self.cache_dir))
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                json.dump(payload, f, ensure_ascii=False)
            os.replace(temp_path, path)
        finally:
            if os.path.exists(temp_path):
                os.remove(temp_path)

    def _iter_cache_files(self):
        for path in self.cache_dir.iterdir():
            if path.suffix != '.json':
                continue
            if not self._is_safe_cache_file(path):
                continue
            yield path

    def _get_cache_key(self, prompt: str, model: str) -> str:
        """生成缓存键"""
        content = f"{model}:{prompt}"
        return hashlib.sha256(content.encode("utf-8")).hexdigest()

    def _get_cache_path(self, key: str) -> str:
        """获取缓存文件路径"""
        return str(self.cache_dir / f"{key}.json")

    def get(self, prompt: str, model: str) -> Optional[str]:
        """获取缓存"""
        key = self._get_cache_key(prompt, model)
        path = Path(self._get_cache_path(key))

        if not self._is_safe_cache_file(path):
            return None

        data = self._load_cache_entry(path)
        if data is None:
            return None

        try:
            cached_time = datetime.fromisoformat(data['timestamp'])
            if datetime.now() - cached_time > self.ttl:
                self._unlink_cache_file(path)
                return None

            return data['result']
        except (KeyError, TypeError, ValueError):
            self._unlink_cache_file(path)
            return None

    def set(self, prompt: str, model: str, result: str):
        """设置缓存"""
        key = self._get_cache_key(prompt, model)
        path = Path(self._get_cache_path(key))

        data = {
            'timestamp': datetime.now().isoformat(),
            'model': model,
            'result': result
        }

        self._atomic_write_json(path, data)

    def clear_expired(self):
        """清理过期缓存"""
        for path in self._iter_cache_files():
            data = self._load_cache_entry(path)
            if data is None:
                continue
            try:
                cached_time = datetime.fromisoformat(data['timestamp'])
            except (KeyError, TypeError, ValueError):
                self._unlink_cache_file(path)
                continue
            if datetime.now() - cached_time > self.ttl:
                self._unlink_cache_file(path)

    def clear_all(self):
        """清空所有缓存"""
        for path in self._iter_cache_files():
            self._unlink_cache_file(path)
