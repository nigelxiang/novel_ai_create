"""测试脚本 - 验证优化后的模块"""
import json
import sys
import os
import tempfile

# 添加项目根目录到路径
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def test_validator():
    """测试确定性验证器"""
    print("\n[测试] 确定性验证器")
    from core.validator import DeterministicValidator

    validator = DeterministicValidator()

    # 测试用例 1: 正常文本
    good_text = ('他冷笑一声。\n\n\u201c你就这点实力，也敢堵我的路？现在跪下认错，我还能让你站着滚。\u201d\n\n众人一阵震惊，脸色全变了，可门外那道脚步声已经停在他背后。\n') * 48
    passed, errors = validator.validate(good_text)
    print(f"  正常文本: {'✅ 通过' if passed else '❌ 失败'}")
    if errors:
        print(f"    错误: {errors[:2]}")

    weak_opening = "街上有风，天有点阴。大家慢慢往前走。" * 80
    passed, errors = validator.validate(weak_opening)
    has_opening_err = any("开篇吸引力不足" in e for e in errors)
    print(f"  开篇吸引力检测: {'✅ 检测到' if has_opening_err else '❌ 未检测'}")

    weak_hook = ('他冷笑一声。\n\n\u201c动手。\u201d\n\n众人一阵震惊，脸色全变了。\n') * 50
    passed, errors = validator.validate(weak_hook)
    has_hook_err = any("章末钩子强度不足" in e for e in errors)
    print(f"  章末钩子检测: {'✅ 检测到' if has_hook_err else '❌ 未检测'}")

    challenge_opening = "“既然泥巴活了，那就去建筑死斗场证明它！”\n\n维克多猛地掷出黑金筹码，直砸洛烬面门。"
    has_opening_tension = validator._has_opening_tension(challenge_opening)
    print(f"  死斗开篇张力识别: {'✅ 成功' if has_opening_tension else '❌ 失败'}")

    repetition = validator._check_repetition("咔——！咔——！咔——！")
    print(f"  拟声词重复豁免: {'✅ 成功' if not repetition else '❌ 失败'}")

    # 测试用例 2: 包含禁用词
    bad_text = "命运的齿轮开始转动，交织着复杂的情感。" * 100
    passed, errors = validator.validate(bad_text)
    print(f"  禁用词检测: {'✅ 检测到' if not passed else '❌ 未检测'}")

    # 测试用例 3: 字数不足
    short_text = "太短了。"
    passed, errors = validator.validate(short_text)
    print(f"  字数检测: {'✅ 检测到' if not passed else '❌ 未检测'}")


def test_state_manager():
    """测试状态管理器"""
    print("\n[测试] 状态管理器")
    from core.state_manager import StateManager

    manager = StateManager({"characters": [{"name": "张三", "hp": "健康"}]})

    # 测试增量更新
    delta = {"characters": [{"name": "李四", "hp": "受伤"}]}
    new_state = manager.apply_delta(delta)
    print(f"  增量更新: {'✅ 成功' if len(new_state['characters']) == 2 else '❌ 失败'}")

    # 测试回滚
    manager.rollback(1)
    state = manager.get_state()
    print(f"  回滚功能: {'✅ 成功' if len(state['characters']) == 1 else '❌ 失败'}")


def test_sqlite_state_store():
    """测试 SQLite 状态存储"""
    print("\n[测试] SQLite 状态存储")
    from core.sqlite_state_store import SQLiteStateStore
    import tempfile

    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = os.path.join(tmpdir, "state.sqlite3")
        store = SQLiteStateStore(db_path)
        payload = {
            "chapter_num": 3,
            "characters": [{"name": "洛烬", "hp_body_state": "轻伤", "location_now": "矿坑", "relation_social": "被围剿"}],
            "world_time": "当夜",
            "active_hooks": ["契约烙印异变"],
        }
        store.save_chapter_state(3, payload)
        latest = store.load_latest_state()
        chapter = store.load_chapter_state(3)
        ok = latest and chapter and latest["chapter_num"] == 3 and chapter["characters"][0]["name"] == "洛烬"
        print(f"  SQLite 读写: {'✅ 成功' if ok else '❌ 失败'}")


def test_schemas():
    """测试 Pydantic Schema"""
    print("\n[测试] Pydantic Schema")
    from schemas.state_schemas import CharacterState, ChapterState

    # 测试正常创建
    try:
        char = CharacterState(
            name="主角",
            hp_body_state="健康",
            location_now="城门口",
            relation_social="被嘲讽"
        )
        print(f"  正常创建: ✅ 成功")
    except Exception as e:
        print(f"  正常创建: ❌ 失败 - {e}")

    # 测试验证器（应该失败）
    try:
        bad_char = CharacterState(
            name="主角",
            hp_body_state="完全恢复",  # 禁止短语
            location_now="城门口",
            relation_social="被嘲讽"
        )
        print(f"  验证器: ❌ 未检测到禁止短语")
    except Exception as e:
        print(f"  验证器: ✅ 检测到禁止短语")


def test_hook_tracker():
    """测试伏笔追踪器"""
    print("\n[测试] 伏笔追踪器")
    from core.hook_tracker import HookTracker

    tracker = HookTracker(stale_threshold=10)

    # 注册伏笔
    tracker.register_hook("hook_1", "旧日神明的秘密", chapter_num=1)
    tracker.register_hook("hook_2", "神秘导师的身份", chapter_num=5)

    # 测试 stale 检测
    stale = tracker.get_stale_hooks(current_chapter=15)
    print(f"  Stale 检测: {'✅ 成功' if len(stale) == 2 else '❌ 失败'}")

    # 测试 prompt 注入
    reminder = tracker.inject_into_prompt(current_chapter=15)
    print(f"  Prompt 注入: {'✅ 成功' if reminder else '❌ 失败'}")


def test_llm_client():
    """测试 LLM 客户端（不实际调用 API）"""
    print("\n[测试] LLM 客户端")
    from core.llm_client import SmartLLMClient, TaskType

    client = SmartLLMClient()

    # 测试路由配置
    routing = client.MODEL_ROUTING
    print(f"  路由配置: {'✅ 完整' if len(routing) == len(TaskType) else '❌ 不完整'}")

    # 测试客户端创建
    try:
        test_client = client._get_client("4sapi")
        print(f"  客户端创建: ✅ 成功")
    except Exception as e:
        print(f"  客户端创建: ⚠️  需要配置 .env - {e}")

    client._disabled_providers.add("4sapi")
    candidates = client._routing_candidates(TaskType.DRAFT, None)
    fallback_ok = candidates and candidates[0][0] != "4sapi"
    print(f"  熔断后跳过失效 provider: {'✅ 成功' if fallback_ok else '❌ 失败'}")


def test_cache():
    """测试缓存键与命中"""
    print("\n[测试] 缓存机制")
    from core.cache import GenerationCache

    with tempfile.TemporaryDirectory() as tmpdir:
        cache = GenerationCache(cache_dir=tmpdir, ttl_hours=1)
        prompt = "system\n\nuser"
        cache.set(prompt, "demo-model", "cached-result")
        result = cache.get(prompt, "demo-model")
        print(f"  缓存命中: {'✅ 成功' if result == 'cached-result' else '❌ 失败'}")


def test_llm_client_cache_namespace():
    """测试 LLM 缓存会按响应模式隔离，避免串用旧结果"""
    print("\n[测试] LLM 缓存隔离")
    from core.cache import GenerationCache
    from core.llm_client import SmartLLMClient, TaskType

    class FakeCompletions:
        def __init__(self):
            self.calls = 0

        def create(self, **kwargs):
            self.calls += 1
            payload = f"result-{self.calls}"
            message = type("FakeMessage", (), {"content": payload})()
            choice = type("FakeChoice", (), {"message": message})()
            return type("FakeResponse", (), {"choices": [choice]})()

    class FakeChat:
        def __init__(self, completions):
            self.completions = completions

    class FakeClient:
        def __init__(self, completions):
            self.chat = FakeChat(completions)

    with tempfile.TemporaryDirectory() as tmpdir:
        fake_completions = FakeCompletions()
        client = SmartLLMClient(enable_cache=True)
        client.cache = GenerationCache(cache_dir=tmpdir, ttl_hours=1)
        client._get_client = lambda provider: FakeClient(fake_completions)

        first = client.call(TaskType.STATE_EXTRACT, "system", "user", json_mode=False, max_retries=1)
        second = client.call(TaskType.STATE_EXTRACT, "system", "user", json_mode=True, max_retries=1)

        ok = first == "result-1" and second == "result-2" and fake_completions.calls == 2
        print(f"  响应模式缓存隔离: {'✅ 成功' if ok else '❌ 失败'}")


def test_settings_paths():
    """测试配置路径是否为绝对路径"""
    print("\n[测试] 配置路径")
    from config.settings import settings

    checks = [settings.project_root, settings.log_file, settings.cache_dir, settings.runtime_dir]
    ok = all(os.path.isabs(path) for path in checks)
    print(f"  Ubuntu 绝对路径: {'✅ 成功' if ok else '❌ 失败'}")


def test_state_manager_history_limit():
    """测试状态历史裁剪"""
    print("\n[测试] 状态历史裁剪")
    from core.state_manager import StateManager

    manager = StateManager({"characters": []}, history_limit=3)
    for idx in range(5):
        manager.apply_delta({"world_time": f"T{idx}"})
    print(f"  历史裁剪: {'✅ 成功' if manager.get_history_size() == 3 else '❌ 失败'}")


def test_state_manager_named_merge():
    """测试同名角色状态不会重复堆叠"""
    print("\n[测试] 状态去重合并")
    from core.state_manager import StateManager

    manager = StateManager({
        "characters": [{"name": "张三", "hp": "健康"}],
        "active_hooks": ["旧伏笔"],
    })
    state = manager.apply_delta({
        "characters": [{"name": "张三", "location": "城门"}],
        "active_hooks": ["旧伏笔", "新伏笔"],
    })
    char_ok = len(state["characters"]) == 1 and state["characters"][0].get("hp") == "健康" and state["characters"][0].get("location") == "城门"
    hook_ok = state["active_hooks"] == ["旧伏笔", "新伏笔"]
    print(f"  同名角色合并: {'✅ 成功' if char_ok and hook_ok else '❌ 失败'}")


def test_chapter_json_parser():
    """测试章节状态 JSON 提取"""
    print("\n[测试] 章节状态 JSON 解析")
    from chapter_generator_v2 import ChapterGenerator

    with tempfile.TemporaryDirectory() as tmpdir:
        chapter_dir = os.path.join(tmpdir, "chapters")
        status_dir = os.path.join(tmpdir, "status")
        os.makedirs(chapter_dir, exist_ok=True)
        os.makedirs(status_dir, exist_ok=True)
        generator = ChapterGenerator(chapter_dir, status_dir)
        parsed = generator._parse_state_json("前缀\n{\"chapter_num\":1,\"characters\":[],\"active_hooks\":[]}\n后缀")
        ok = parsed.get("chapter_num") == 1 and isinstance(parsed.get("characters"), list)
        print(f"  JSON 提取: {'✅ 成功' if ok else '❌ 失败'}")


def test_critic_json_parser():
    """测试审核 JSON 解析可跳过前后噪声"""
    print("\n[测试] 审核 JSON 解析")
    from core.critic_agent import _parse_json_safe

    payload = "前缀说明\n```json\n{\"score\": 88, \"suggestion\": \"保留\"}\n```\n后缀说明"
    parsed = _parse_json_safe(payload)
    ok = parsed.get("score") == 88 and parsed.get("suggestion") == "保留"
    print(f"  脏输出解析: {'✅ 成功' if ok else '❌ 失败'}")


def test_cache_corruption_cleanup():
    """测试损坏缓存会被自动清理"""
    print("\n[测试] 缓存损坏清理")
    from core.cache import GenerationCache

    with tempfile.TemporaryDirectory() as tmpdir:
        cache = GenerationCache(cache_dir=tmpdir, ttl_hours=1)
        key = cache._get_cache_key("prompt", "demo")
        path = os.path.join(tmpdir, f"{key}.json")
        with open(path, 'w', encoding='utf-8') as f:
            f.write("{坏掉的json")
        result = cache.get("prompt", "demo")
        ok = result is None and not os.path.exists(path)
        print(f"  损坏缓存自动清理: {'✅ 成功' if ok else '❌ 失败'}")


def test_runtime_state_recovery():
    """测试损坏状态文件不会阻断章节生成器启动"""
    print("\n[测试] 运行时状态恢复")
    from chapter_generator_v2 import ChapterGenerator

    with tempfile.TemporaryDirectory() as tmpdir:
        chapter_dir = os.path.join(tmpdir, "chapters")
        status_dir = os.path.join(tmpdir, "status")
        os.makedirs(chapter_dir, exist_ok=True)
        os.makedirs(status_dir, exist_ok=True)

        with open(os.path.join(status_dir, "current_state.json"), 'w', encoding='utf-8') as f:
            f.write("[]")
        with open(os.path.join(status_dir, "hooks.json"), 'w', encoding='utf-8') as f:
            f.write("not-json")
        with open(os.path.join(status_dir, "character_state.sqlite3"), 'w', encoding='utf-8') as f:
            f.write("not-a-sqlite-db")

        generator = ChapterGenerator(chapter_dir, status_dir)
        quarantined_state = any(name.startswith("current_state.json.corrupt.") for name in os.listdir(status_dir))
        quarantined_hooks = any(name.startswith("hooks.json.corrupt.") for name in os.listdir(status_dir))
        state_ok = generator.state_manager.get_state() == {}
        hook_ok = generator.hook_tracker.active_hooks == {}
        print(f"  损坏状态恢复: {'✅ 成功' if quarantined_state and quarantined_hooks and state_ok and hook_ok else '❌ 失败'}")


def test_targeted_redraft_gate():
    """测试低分章节是否触发定向重写门槛"""
    print("\n[测试] 定向重写门槛")
    from chapter_generator_v2 import ChapterGenerator
    from config.settings import settings

    with tempfile.TemporaryDirectory() as tmpdir:
        chapter_dir = os.path.join(tmpdir, "chapters")
        status_dir = os.path.join(tmpdir, "status")
        os.makedirs(chapter_dir, exist_ok=True)
        os.makedirs(status_dir, exist_ok=True)
        generator = ChapterGenerator(chapter_dir, status_dir)
        threshold = settings.chapter_targeted_redraft_score
        low = generator._should_trigger_targeted_redraft({"score": threshold - 1})
        high = generator._should_trigger_targeted_redraft({"score": threshold})
        print(f"  低分触发重写: {'✅ 成功' if low and not high else '❌ 失败'}")


def test_llm_score_empty_fallback():
    """测试 LLM 二次裁决空返回时仍保持三元返回值"""
    print("\n[测试] LLM 评分空返回兜底")
    import chapter_generator_v2 as chapter_module

    with tempfile.TemporaryDirectory() as tmpdir:
        chapter_dir = os.path.join(tmpdir, "chapters")
        status_dir = os.path.join(tmpdir, "status")
        os.makedirs(chapter_dir, exist_ok=True)
        os.makedirs(status_dir, exist_ok=True)
        generator = chapter_module.ChapterGenerator(chapter_dir, status_dir)

        original_call = chapter_module.llm_client.call
        try:
            chapter_module.llm_client.call = lambda *args, **kwargs: None
            score, errors, threshold = generator._llm_score_chapter(
                1,
                "正文",
                {"chapter_num": 1},
                72,
                ["规则问题"],
            )
        finally:
            chapter_module.llm_client.call = original_call

        ok = score == 72 and errors == ["规则问题"] and threshold == chapter_module.FINAL_QUALITY_PASS_SCORE
        print(f"  空返回三元兜底: {'✅ 成功' if ok else '❌ 失败'}")


def test_existing_state_sync_recovery():
    """测试已有章节的损坏 JSON 状态不会中断批处理"""
    print("\n[测试] 已有章节状态同步恢复")
    import chapter_generator_v2 as chapter_module

    with tempfile.TemporaryDirectory() as tmpdir:
        chapter_dir = os.path.join(tmpdir, "chapters")
        status_dir = os.path.join(tmpdir, "status")
        os.makedirs(chapter_dir, exist_ok=True)
        os.makedirs(status_dir, exist_ok=True)

        chapter_json_path = os.path.join(tmpdir, "chapter_all.json")
        with open(chapter_json_path, 'w', encoding='utf-8') as f:
            json.dump([{"chapter_num": 1}], f, ensure_ascii=False)

        with open(os.path.join(chapter_dir, "chapter_1.txt"), 'w', encoding='utf-8') as f:
            f.write("已有章节")
        with open(os.path.join(status_dir, "chapter_1_state.json"), 'w', encoding='utf-8') as f:
            f.write("[]")

        original_preflight = chapter_module.ChapterGenerator._preflight_check
        original_delay = chapter_module.settings.inter_chapter_delay
        try:
            chapter_module.ChapterGenerator._preflight_check = lambda self: None
            chapter_module.settings.inter_chapter_delay = 0
            chapter_module.process_chapters_batch(1, 1, chapter_json_path, chapter_dir, status_dir)
        finally:
            chapter_module.ChapterGenerator._preflight_check = original_preflight
            chapter_module.settings.inter_chapter_delay = original_delay

        quarantined = any(name.startswith("chapter_1_state.json.corrupt.") for name in os.listdir(status_dir))
        print(f"  已有章节损坏状态恢复: {'✅ 成功' if quarantined else '❌ 失败'}")


def test_hook_tracker_isolation():
    """测试不同生成器实例不会共享旧伏笔状态"""
    print("\n[测试] Hook 状态隔离")
    from chapter_generator_v2 import ChapterGenerator

    with tempfile.TemporaryDirectory() as tmpdir:
        chapter_dir_a = os.path.join(tmpdir, "chapters_a")
        status_dir_a = os.path.join(tmpdir, "status_a")
        chapter_dir_b = os.path.join(tmpdir, "chapters_b")
        status_dir_b = os.path.join(tmpdir, "status_b")
        os.makedirs(chapter_dir_a, exist_ok=True)
        os.makedirs(status_dir_a, exist_ok=True)
        os.makedirs(chapter_dir_b, exist_ok=True)
        os.makedirs(status_dir_b, exist_ok=True)

        generator_a = ChapterGenerator(chapter_dir_a, status_dir_a)
        generator_a.hook_tracker.register_hook("hook_a", "旧伏笔", 1)

        generator_b = ChapterGenerator(chapter_dir_b, status_dir_b)
        ok = generator_b.hook_tracker.active_hooks == {}
        print(f"  生成器间不串 Hook: {'✅ 成功' if ok else '❌ 失败'}")


def test_release_hook_snapshot():
    """测试发布版 Hook 快照不会带入未来章节状态"""
    print("\n[测试] 发布 Hook 快照")
    from release_processor import _snapshot_hooks_up_to_chapter

    payload = {
        "old_active": {
            "description": "旧伏笔",
            "planted_at": 1,
            "last_mentioned": 3,
            "status": "active",
            "priority": "MEDIUM",
        },
        "future_resolve": {
            "description": "未来才会回收",
            "planted_at": 2,
            "last_mentioned": 8,
            "status": "resolved",
            "resolved_at": 8,
            "priority": "MEDIUM",
        },
        "future_planted": {
            "description": "未来章节新伏笔",
            "planted_at": 9,
            "last_mentioned": 9,
            "status": "active",
            "priority": "MEDIUM",
        },
    }

    snapshot = _snapshot_hooks_up_to_chapter(payload, 5)
    ok = (
        "old_active" in snapshot
        and snapshot["old_active"]["last_mentioned"] == 3
        and "future_planted" not in snapshot
        and snapshot["future_resolve"]["status"] == "active"
        and snapshot["future_resolve"]["last_mentioned"] == 5
        and "resolved_at" not in snapshot["future_resolve"]
    )
    print(f"  只保留截至目标章的 Hook 状态: {'✅ 成功' if ok else '❌ 失败'}")


def test_release_changed_fields_truth():
    """测试发布版变更字段按最终落盘内容计算"""
    print("\n[测试] 发布变更字段真实性")
    from release_processor import _compute_changed_fields

    unchanged = _compute_changed_fields("原标题", "原标题", "正文", "正文", ["title", "text", "hook"])
    title_only = _compute_changed_fields("原标题", "新标题", "正文", "正文", ["title", "text", "hook"])
    text_changed = _compute_changed_fields("原标题", "原标题", "正文A", "正文B", ["hook"])

    ok = unchanged == [] and title_only == ["title"] and text_changed == ["hook", "text"]
    print(f"  最终内容驱动 changed_fields: {'✅ 成功' if ok else '❌ 失败'}")


def test_release_prompt_keeps_full_text():
    """测试发布提示不会截断正文却要求模型重写整章"""
    print("\n[测试] 发布提示保留全文")
    from release_processor import ReleaseProcessor

    processor = object.__new__(ReleaseProcessor)
    marker = "<<<MIDDLE_MARKER>>>"
    text = ("开头段" * 900) + marker + ("结尾段" * 900)
    prompt = processor._build_single_prompt(1, "标题", text, {}, ["标题偏弱"])
    ok = marker in prompt and "\n...\n" not in prompt
    print(f"  提示中保留全文上下文: {'✅ 成功' if ok else '❌ 失败'}")


def test_preflight_covers_quality_gate_tasks():
    """测试预检会覆盖状态修复和质量门禁依赖的任务类型"""
    print("\n[测试] 预检任务覆盖")
    import chapter_generator_v2 as chapter_module

    with tempfile.TemporaryDirectory() as tmpdir:
        chapter_dir = os.path.join(tmpdir, "chapters")
        status_dir = os.path.join(tmpdir, "status")
        os.makedirs(chapter_dir, exist_ok=True)
        os.makedirs(status_dir, exist_ok=True)

        generator = chapter_module.ChapterGenerator(chapter_dir, status_dir)
        captured = []
        original = chapter_module.llm_client.ensure_task_available
        try:
            chapter_module.llm_client.ensure_task_available = lambda task_type: captured.append(task_type)
            generator._preflight_check()
        finally:
            chapter_module.llm_client.ensure_task_available = original

        required = {
            chapter_module.TaskType.DRAFT,
            chapter_module.TaskType.REVIEW_STRICT,
            chapter_module.TaskType.POLISH,
            chapter_module.TaskType.STATE_EXTRACT,
            chapter_module.TaskType.STATE_UPDATE,
            chapter_module.TaskType.QUALITY_CHECK,
        }
        if chapter_module.settings.chapter_fail_on_quality_gate:
            required.add(chapter_module.TaskType.LLM_SCORE)
        ok = required.issubset(set(captured))
        print(f"  预检覆盖质量门禁依赖: {'✅ 成功' if ok else '❌ 失败'}")


def test_process_batch_uses_chapter_numbers():
    """测试批处理按章节号区间而不是列表下标选章"""
    print("\n[测试] 批处理按章节号选章")
    import chapter_generator_v2 as chapter_module

    with tempfile.TemporaryDirectory() as tmpdir:
        chapter_json_path = os.path.join(tmpdir, "chapter_all.json")
        chapter_dir = os.path.join(tmpdir, "chapters")
        status_dir = os.path.join(tmpdir, "status")
        os.makedirs(chapter_dir, exist_ok=True)
        os.makedirs(status_dir, exist_ok=True)

        payload = [
            {"chapter_num": 10},
            {"chapter_num": 11},
            {"chapter_num": 12},
        ]
        with open(chapter_json_path, 'w', encoding='utf-8') as f:
            json.dump(payload, f, ensure_ascii=False)

        calls = []
        original_generator = chapter_module.ChapterGenerator.generate_chapter
        original_preflight = chapter_module.ChapterGenerator._preflight_check
        original_delay = chapter_module.settings.inter_chapter_delay
        try:
            chapter_module.ChapterGenerator._preflight_check = lambda self: None
            chapter_module.settings.inter_chapter_delay = 0

            def fake_generate(self, chapter_num, outline, prev_text):
                calls.append(chapter_num)
                return None

            chapter_module.ChapterGenerator.generate_chapter = fake_generate
            chapter_module.process_chapters_batch(11, 12, chapter_json_path, chapter_dir, status_dir)
        finally:
            chapter_module.ChapterGenerator.generate_chapter = original_generator
            chapter_module.ChapterGenerator._preflight_check = original_preflight
            chapter_module.settings.inter_chapter_delay = original_delay

        ok = calls == [11, 12]
        print(f"  按章节号区间处理: {'✅ 成功' if ok else '❌ 失败'}")


def test_draft_briefs():
    """测试摘要构建是否产出紧凑草稿上下文"""
    print("\n[测试] Draft 摘要构建")
    from chapter_generator_v2 import ChapterGenerator
    from config.settings import settings

    with tempfile.TemporaryDirectory() as tmpdir:
        chapter_dir = os.path.join(tmpdir, "chapters")
        status_dir = os.path.join(tmpdir, "status")
        os.makedirs(chapter_dir, exist_ok=True)
        os.makedirs(status_dir, exist_ok=True)
        generator = ChapterGenerator(chapter_dir, status_dir)
        outline = {
            "title": "试炼开幕",
            "opening_state": "矿坑震动，巨手爬出",
            "closing_state": "墙体心跳暴露深渊召唤",
            "conflict": "贵族逼战，巨手逼近",
            "character_actions": "洛烬强撑精神负荷应战",
            "fun_point": "活体墙吞掉对方结构",
            "closing_hook": "深渊召唤直接找上洛烬",
            "pacing_tag": "escalation",
            "plot_beats": ["危机承接", "死斗开启", "活体墙反噬"],
        }
        state = {
            "world_time": "次日黄昏前",
            "characters": [{"name": "洛烬", "location_now": "矿坑边缘", "hp_body_state": "濒临失控", "quest_status": "被迫赴战", "relation_social": "与贵族冲突升级"}],
            "active_hooks": ["巨手爬出", "深渊召唤"],
        }
        brief = generator._build_outline_brief(outline)
        opening = generator._build_opening_crisis_template(outline, "连续性摘要")
        bridge = generator._build_opening_bridge("矿坑深处，一只黑鳞巨手正顺着裂缝缓缓爬出。", outline)
        expected_tokens = min(8192, max(settings.draft_min_chars, int(outline.get("word_target") or settings.draft_min_chars)) * 2)
        token_cap_ok = generator._draft_max_tokens(outline) == expected_tokens
        ok = "核心冲突" in brief and "前300字危机模板" in opening and "前两段必须先处理上一章尾部危机余波" in bridge and token_cap_ok
        print(f"  摘要构建: {'✅ 成功' if ok else '❌ 失败'}")


def test_time_logic_validator():
    """测试时间逻辑校验（规则 16-17）"""
    print("\n[测试] 时间逻辑校验")
    from core.validator import DeterministicValidator

    validator = DeterministicValidator()

    # 构造满足字数/对话等基础规则的文本模板
    base = ('他冷笑一声。\n\n\u201c这就是你的实力？\u201d\n\n') * 100

    # 测试用例 1：倒计时未推进（应报错）
    prev_with_countdown = base + "末世第5天，物资还剩最后一点。"
    curr_same_countdown = "末世第5天，情况依然危急。" + base
    passed, errors = validator.validate(curr_same_countdown, prev_with_countdown)
    has_countdown_err = any("时间逻辑" in e and "未推进" in e for e in errors)
    print(f"  倒计时未推进检测: {'✅ 检测到' if has_countdown_err else '❌ 未检测'}")
    if not has_countdown_err:
        print(f"    errors: {errors}")

    # 测试用例 2：倒计时倒退（应报错）
    prev_d3 = base + "D-3，核弹即将落下。"
    curr_d5 = "D-5，一切重新开始。" + base
    passed, errors = validator.validate(curr_d5, prev_d3)
    has_backward_err = any("时间逻辑" in e and "倒退" in e for e in errors)
    print(f"  倒计时倒退检测: {'✅ 检测到' if has_backward_err else '❌ 未检测'}")

    # 测试用例 3：跨夜无过渡（应报错）
    prev_evening = base + "黄昏时分，他站在城头凝望远方。"
    curr_morning_no_trans = "清晨，他猛然睁开了眼睛。" + base
    passed, errors = validator.validate(curr_morning_no_trans, prev_evening)
    has_transition_err = any("时间逻辑" in e and "过渡" in e for e in errors)
    print(f"  跨夜缺少过渡检测: {'✅ 检测到' if has_transition_err else '❌ 未检测'}")

    # 测试用例 4：跨夜有过渡（不应报错）
    curr_morning_with_trans = "次日清晨，他猛然睁开了眼睛。" + base
    passed, errors = validator.validate(curr_morning_with_trans, prev_evening)
    has_transition_err = any("时间逻辑" in e and "过渡" in e for e in errors)
    print(f"  跨夜有过渡（不报错）: {'✅ 正常通过' if not has_transition_err else '❌ 误报'}")

    # 测试用例 5：无 prev_text 时不触发时间检查
    passed, errors = validator.validate(base)
    has_time_err = any("时间逻辑" in e for e in errors)
    print(f"  无上章文本不触发时间检查: {'✅ 正常' if not has_time_err else '❌ 误报'}")


def main():
    """运行所有测试"""
    print("=" * 60)
    print("优化系统模块测试")
    print("=" * 60)

    test_validator()
    test_time_logic_validator()
    test_state_manager()
    test_sqlite_state_store()
    test_schemas()
    test_hook_tracker()
    test_llm_client()
    test_cache()
    test_llm_client_cache_namespace()
    test_cache_corruption_cleanup()
    test_settings_paths()
    test_state_manager_history_limit()
    test_state_manager_named_merge()
    test_chapter_json_parser()
    test_critic_json_parser()
    test_targeted_redraft_gate()
    test_llm_score_empty_fallback()
    test_draft_briefs()
    test_runtime_state_recovery()
    test_existing_state_sync_recovery()
    test_hook_tracker_isolation()
    test_release_hook_snapshot()
    test_release_changed_fields_truth()
    test_release_prompt_keeps_full_text()
    test_preflight_covers_quality_gate_tasks()
    test_process_batch_uses_chapter_numbers()

    print("\n" + "=" * 60)
    print("测试完成！")
    print("=" * 60)


if __name__ == "__main__":
    main()
