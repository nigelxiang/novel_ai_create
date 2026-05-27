"""结构化日志 - 便于追踪和分析"""
import logging
import json
from pathlib import Path
from datetime import datetime
from typing import Any, Dict

from config.settings import settings


class StructuredLogger:
    """结构化日志记录器"""

    def __init__(self, name: str, log_file: str | None = None):
        self.logger = logging.getLogger(name)
        if not self.logger.handlers:
            self._setup_handlers(log_file or settings.log_file)

    def _setup_handlers(self, log_file: str):
        """设置日志处理器"""
        self.logger.setLevel(logging.DEBUG)
        self.logger.propagate = False
        log_path = Path(log_file).expanduser()
        log_path.parent.mkdir(parents=True, exist_ok=True)

        # 控制台处理器
        console = logging.StreamHandler()
        console.setLevel(logging.INFO)
        console.setFormatter(logging.Formatter(
            "%(asctime)s [%(levelname)s] %(message)s",
            "%Y-%m-%d %H:%M:%S"
        ))

        # 文件处理器
        file_handler = logging.FileHandler(log_path, encoding="utf-8")
        file_handler.setLevel(logging.DEBUG)
        file_handler.setFormatter(logging.Formatter(
            "%(asctime)s [%(levelname)s] %(message)s",
            "%Y-%m-%d %H:%M:%S"
        ))

        self.logger.addHandler(console)
        self.logger.addHandler(file_handler)

    def log_generation(self, chapter_num: int, stage: str, **kwargs):
        """记录生成事件"""
        self.logger.info(json.dumps({
            "event": "generation",
            "chapter": chapter_num,
            "stage": stage,
            "timestamp": datetime.now().isoformat(),
            **kwargs
        }, ensure_ascii=False))

    def log_quality(self, chapter_num: int, score: int, issues: list):
        """记录质量指标"""
        self.logger.info(json.dumps({
            "event": "quality_check",
            "chapter": chapter_num,
            "score": score,
            "issues_count": len(issues),
            "timestamp": datetime.now().isoformat()
        }, ensure_ascii=False))

    def log_cost(self, model: str, tokens: int, cost: float):
        """记录成本"""
        self.logger.info(json.dumps({
            "event": "api_call",
            "model": model,
            "tokens": tokens,
            "cost": cost,
            "timestamp": datetime.now().isoformat()
        }))

    def info(self, msg: str):
        self.logger.info(msg)

    def warning(self, msg: str):
        self.logger.warning(msg)

    def error(self, msg: str):
        self.logger.error(msg)

    def debug(self, msg: str):
        self.logger.debug(msg)
