"""状态数据模型 - 使用 Pydantic 确保类型安全"""
from pydantic import BaseModel, Field, validator
from typing import List, Optional
from datetime import datetime


class CharacterState(BaseModel):
    """角色状态模型"""
    name: str = Field(..., min_length=1, max_length=20, description="角色姓名")
    hp_body_state: str = Field(..., description="生理状态（伤势、体能等）")
    location_now: str = Field(..., description="当前位置")
    inventory_change: Optional[str] = Field(None, description="物品变动")
    wealth_resources: Optional[str] = Field(None, description="金钱、资源等")
    quest_status: Optional[str] = Field(None, description="任务状态")
    knowledge_secret: Optional[str] = Field(None, description="获得的情报或秘密")
    relation_social: str = Field(..., description="人际关系变化")
    time_flow: Optional[str] = Field(None, description="时间流逝")

    @validator('hp_body_state')
    def validate_no_instant_recovery(cls, v):
        """防止状态不合理回滚"""
        forbidden_phrases = ['完全恢复', '瞬间痊愈', '伤势全消', '满血复活']
        for phrase in forbidden_phrases:
            if phrase in v:
                raise ValueError(f"状态不合理: {v} - 包含禁止短语 '{phrase}'")
        return v

    @validator('name')
    def validate_name_not_empty(cls, v):
        """确保角色名非空"""
        if not v or v.strip() == "":
            raise ValueError("角色名不能为空")
        return v.strip()


class ChapterState(BaseModel):
    """章节状态模型"""
    chapter_num: int = Field(..., ge=1, description="章节序号")
    characters: List[CharacterState] = Field(default_factory=list, description="角色状态列表")
    world_time: Optional[str] = Field(None, description="世界时间")
    active_hooks: List[str] = Field(default_factory=list, description="活跃伏笔列表")
    timestamp: str = Field(default_factory=lambda: datetime.now().isoformat(), description="生成时间戳")

    class Config:
        validate_assignment = True  # 赋值时也进行验证

    def get_character(self, name: str) -> Optional[CharacterState]:
        """根据名称获取角色状态"""
        for char in self.characters:
            if char.name == name:
                return char
        return None

    def to_dict(self):
        """转换为字典（兼容旧代码）"""
        return self.dict(exclude_none=True)


class ChapterOutline(BaseModel):
    """章节大纲模型（13字段）"""
    chapter_num: int = Field(..., ge=1, description="全局章节序号")
    unit_num: int = Field(..., ge=1, description="所属单元全局序号（1-72）")
    volume_num: int = Field(..., ge=1, le=9, description="所属卷号（1-9）")
    title: str = Field(..., min_length=2, max_length=30, description="章节标题")
    opening_state: str = Field(..., description="开篇场景/角色状态")
    closing_state: str = Field(..., description="结尾状态（供下章衔接）")
    plot_beats: List[str] = Field(..., min_items=3, max_items=5, description="3-5个情节节拍")
    fun_point: str = Field(..., description="本章爽点")
    conflict: str = Field(..., description="核心矛盾/冲突")
    character_actions: str = Field(..., description="关键角色行动与决策")
    closing_hook: str = Field(..., description="章尾悬念钩子")
    pacing_tag: str = Field(..., description="节奏标签")
    word_target: int = Field(..., ge=1500, le=4000, description="目标字数")

    @validator('title')
    def validate_title_format(cls, v):
        if len(v) < 2:
            raise ValueError("标题过短")
        return v

    @validator('pacing_tag')
    def validate_pacing_tag(cls, v):
        allowed = {"build-up", "escalation", "climax", "cooldown", "twist"}
        if v not in allowed:
            raise ValueError(f"pacing_tag 必须是: {allowed}")
        return v

    @validator('plot_beats')
    def validate_beats_not_empty(cls, v):
        for beat in v:
            if not isinstance(beat, str) or len(beat.strip()) == 0:
                raise ValueError("每个 plot_beat 必须是非空字符串")
        return v
