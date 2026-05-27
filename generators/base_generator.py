"""
优化后的前置生成流程基类 - 统一接口

所有前置生成模块（背景、剧情、角色等）的基类
"""
from abc import ABC, abstractmethod
from typing import Dict, Any, Optional
import json
import os

from core.llm_client import SmartLLMClient, TaskType
from core.validator import DeterministicValidator
from utils.logger import StructuredLogger
from config.settings import settings


class BaseGenerator(ABC):
    """前置生成器基类"""

    def __init__(self, output_dir: str, logger_name: str):
        self.output_dir = output_dir
        self.logger = StructuredLogger(logger_name)
        self.llm_client = SmartLLMClient()
        os.makedirs(output_dir, exist_ok=True)

    @abstractmethod
    def get_system_prompt(self) -> str:
        """子类实现：返回 system prompt"""
        pass

    @abstractmethod
    def build_user_prompt(self, context: Dict[str, Any]) -> str:
        """子类实现：构建 user prompt"""
        pass

    @abstractmethod
    def get_output_filename(self) -> str:
        """子类实现：返回输出文件名"""
        pass

    @abstractmethod
    def get_task_type(self) -> TaskType:
        """子类实现：返回任务类型（用于模型路由）"""
        pass

    def load_context(self, *filenames: str) -> Dict[str, Any]:
        """加载上下文文件"""
        context = {}
        for filename in filenames:
            filepath = os.path.join(self.output_dir, filename)
            if os.path.exists(filepath):
                with open(filepath, 'r', encoding='utf-8') as f:
                    key = filename.replace('.json', '')
                    context[key] = json.load(f)
        return context

    def generate(self, context: Optional[Dict[str, Any]] = None, max_retries: int = 5) -> Optional[Dict]:
        """
        生成内容（带质检循环）

        Args:
            context: 上下文数据（依赖的前置生成结果）
            max_retries: 最大重试次数

        Returns:
            生成的 JSON 数据
        """
        context = context or {}
        output_file = os.path.join(self.output_dir, self.get_output_filename())

        # 如果已存在，直接加载
        if os.path.exists(output_file):
            self.logger.info(f"{self.get_output_filename()} 已存在，跳过生成")
            with open(output_file, 'r', encoding='utf-8') as f:
                return json.load(f)

        self.logger.info(f"开始生成 {self.get_output_filename()}...")

        from core.critic_agent import CriticAgent
        critic = CriticAgent()

        best_result = None
        best_score = 0
        current_model = self.get_task_type()

        for attempt in range(max_retries):
            self.logger.info(f"  尝试 {attempt + 1}/{max_retries}")

            # 第2次重试换模型
            if attempt >= 2:
                self.logger.info("  切换到备用模型")

            system_prompt = self.get_system_prompt()
            user_prompt = self.build_user_prompt(context)

            # 如果有修改意见，追加到 prompt
            if attempt > 0 and best_result:
                user_prompt += f"\n\n【上次问题】\n{best_result.get('suggestion', '')}\n请针对性修改。"
            print("开始调用LLM,",user_prompt[-100:])
            
            # 调用 LLM
            print("开始调用LLM,",current_model)
            result_text = self.llm_client.call(
                current_model,
                system_prompt,
                user_prompt,
                json_mode=True,
                max_retries=1
            )

            if not result_text:
                continue

            # 解析 JSON
            try:
                result_json = json.loads(result_text)
            except json.JSONDecodeError:
                self.logger.warning("  JSON 解析失败")
                continue

            # 质检
            passed, score, suggestion = self._review(result_json)
            self.logger.info(f"  质检: {'✅通过' if passed else '❌未通过'}, 分数: {score}")

            if score > best_score:
                best_score = score
                best_result = {"data": result_json, "suggestion": suggestion}

            if passed:
                break

        if not best_result:
            self.logger.error(f"{self.get_output_filename()} 生成失败")
            return None

        # 保存最佳结果
        final_data = best_result["data"]
        with open(output_file, 'w', encoding='utf-8') as f:
            json.dump(final_data, f, ensure_ascii=False, indent=2)

        self.logger.info(f"✅ {self.get_output_filename()} 生成完成（最终分数: {best_score}）")
        return final_data

    def _review(self, content: Dict) -> tuple:
        """子类可重写：自定义质检逻辑"""
        from core.critic_agent import CriticAgent
        critic = CriticAgent()
        return critic.review_generic(content, self.get_output_filename())
