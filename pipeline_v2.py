"""
优化后的流水线管理器 - 统一调度所有生成器

主要改进：
1. 使用基类统一接口
2. 自动依赖管理
3. 断点续传
4. 结构化日志
"""
import json
import os
from typing import List, Dict
from generators.base_generator import BaseGenerator
from generators.background_generator import BackgroundGenerator
from utils.logger import StructuredLogger


class PipelineManager:
    """流水线管理器"""

    def __init__(self, output_dir: str):
        self.output_dir = output_dir
        self.logger = StructuredLogger("pipeline_manager")
        self.status_file = os.path.join(output_dir, "pipeline_status.json")
        self.status = self._load_status()

    def _load_status(self) -> Dict:
        """加载流水线状态"""
        if os.path.exists(self.status_file):
            with open(self.status_file, 'r', encoding='utf-8') as f:
                return json.load(f)
        return {}

    def _save_status(self):
        """保存流水线状态"""
        with open(self.status_file, 'w', encoding='utf-8') as f:
            json.dump(self.status, f, ensure_ascii=False, indent=2)

    def run_step(self, step_name: str, generator: BaseGenerator, dependencies: List[str] = None):
        """
        运行单个步骤

        Args:
            step_name: 步骤名称
            generator: 生成器实例
            dependencies: 依赖的步骤名称列表
        """
        # 检查是否已完成（默认跳过）
        if self.status.get(step_name, {}).get("completed"):
            self.logger.info(f"步骤 [{step_name}] 已完成，跳过（使用 --force 强制重新生成）")
            return

        self.logger.info(f"\n{'='*50}")
        self.logger.info(f"开始步骤: {step_name}")

        # 加载依赖
        context = {}
        if dependencies:
            for dep in dependencies:
                dep_file = self.status.get(dep, {}).get("output_file")
                if dep_file:
                    filepath = os.path.join(self.output_dir, dep_file)
                    if os.path.exists(filepath):
                        with open(filepath, 'r', encoding='utf-8') as f:
                            context[dep] = json.load(f)

        # 执行生成
        result = generator.generate(context)

        if result:
            self.status[step_name] = {
                "completed": True,
                "output_file": generator.get_output_filename()
            }
            self._save_status()
            self.logger.info(f"✅ 步骤 [{step_name}] 完成")
        else:
            self.logger.error(f"❌ 步骤 [{step_name}] 失败")

    def run_all(self):
        """运行完整流水线"""
        step_map = self.get_step_map()
        PlotGenerator = step_map["plot"]
        RegionGenerator = step_map["regions"]
        CharacterGenerator = step_map["characters"]
        BuildingCoreGenerator = step_map["building_cores"]
        VolumeGenerator = step_map["volumes"]
        UnitGenerator = step_map["units"]
        ChapterOutlineGenerator = step_map["chapters"]

        self.logger.info("开始运行完整流水线...")

        # 步骤 1: 背景
        self.run_step("background", BackgroundGenerator(self.output_dir))

        # 步骤 2: 剧情
        self.run_step("plot", PlotGenerator(self.output_dir), ["background"])

        # 步骤 3: 地理
        self.run_step("regions", RegionGenerator(self.output_dir), ["background", "plot"])

        # 步骤 4: 角色
        self.run_step("characters", CharacterGenerator(self.output_dir), ["background", "plot"])

        # 步骤 5: 建筑核心
        self.run_step("building_cores", BuildingCoreGenerator(self.output_dir), ["background"])

        # 步骤 6: 9卷大纲
        self.run_step("volumes", VolumeGenerator(self.output_dir), ["background", "plot", "characters"])

        # 步骤 7: 81单元
        self.run_step("units", UnitGenerator(self.output_dir), ["volumes"])

        # 步骤 8: 章节提纲
        self.run_step("chapters", ChapterOutlineGenerator(self.output_dir), ["units", "characters"])

        self.logger.info("\n✅ 流水线执行完成！")

    def get_step_map(self) -> Dict[str, type[BaseGenerator]]:
        from generators.plot_generator import PlotGenerator
        from generators.region_generator import RegionGenerator
        from generators.character_generator import CharacterGenerator
        from generators.building_core_generator import BuildingCoreGenerator
        from generators.volume_generator import VolumeGenerator
        from generators.unit_generator import UnitGenerator
        from generators.chapter_outline_generator import ChapterOutlineGenerator

        return {
            "background": BackgroundGenerator,
            "plot": PlotGenerator,
            "regions": RegionGenerator,
            "characters": CharacterGenerator,
            "building_cores": BuildingCoreGenerator,
            "volumes": VolumeGenerator,
            "units": UnitGenerator,
            "chapters": ChapterOutlineGenerator,
        }


if __name__ == "__main__":
    import sys
    import argparse

    parser = argparse.ArgumentParser(description="优化后的小说生成流水线")
    parser.add_argument("--steps", nargs="+", help="指定要运行的步骤，如: background plot")
    parser.add_argument("--from", dest="from_step", help="从指定步骤开始运行")
    parser.add_argument("--resume", action="store_true", help="跳过已完成的步骤")
    parser.add_argument("--force", action="store_true", help="强制重新生成已完成的步骤")
    args = parser.parse_args()

    script_dir = os.path.dirname(os.path.abspath(__file__))
    output_dir = os.path.join(script_dir, "json_file")

    pipeline = PipelineManager(output_dir)
    step_map = pipeline.get_step_map()

    # 如果指定了 --force，清空状态
    if args.force:
        pipeline.status = {}
        pipeline._save_status()

    # 如果指定了 --steps，只运行指定步骤
    if args.steps:
        for step in args.steps:
            if step in step_map:
                pipeline.run_step(step, step_map[step](output_dir))
            else:
                raise ValueError(f"未知步骤: {step}")
    else:
        # 运行完整流水线
        pipeline.run_all()
