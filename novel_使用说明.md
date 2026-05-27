# novel_generation_v2 使用说明

## 项目用途

这个项目用于按章节大纲批量生成番茄风格网文章节，并在生成过程中完成以下工作：

- 章节正文生成
- 确定性质量校验
- 终审润色与质量门禁
- 角色状态抽取与持久化
- 伏笔跟踪
- 结构化日志记录

核心入口文件是 /home/ubuntu/novel_generation_v2/chapter_generator_v2.py。

## 运行环境

- Python 3.12 左右
- 建议使用项目内虚拟环境 /home/ubuntu/novel_generation_v2/.venv
- 依赖见 /home/ubuntu/novel_generation_v2/requirements.txt

安装依赖示例：

```bash
cd /home/ubuntu/novel_generation_v2
python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
```

## 关键目录

- /home/ubuntu/novel_generation_v2/json_file/chapter_all.json
  章节大纲输入文件
- /home/ubuntu/novel_generation_v2/json_file/chapter_text
  章节正文输出目录
- /home/ubuntu/novel_generation_v2/json_file/chapter_status
  状态、伏笔、拒稿稿件、SQLite 状态库存放目录
- /home/ubuntu/novel_generation_v2/runtime/logs
  默认日志目录

## 环境变量

项目会从 /home/ubuntu/novel_generation_v2/.env 读取配置。

常用变量如下：

- QWEN_API_KEY
- DEEPSEEK_API_KEY
- FOURSAPI_KEY
- CHERRYIN_API_KEY
- yunwu_grok
- YUNWU_gemini
- NOVEL_ENABLE_CACHE
- NOVEL_LLM_TIMEOUT_SECONDS
- NOVEL_CHAPTER_FAIL_ON_QUALITY_GATE
- NOVEL_CHAPTER_FINAL_QUALITY_SCORE
- NOVEL_RUNTIME_DIR
- NOVEL_LOG_DIR
- NOVEL_CACHE_DIR

说明：

- 如果开启质量门禁，LLM_SCORE 对应的 provider 也必须有可用配置。
- 预检阶段会提前检查 DRAFT、REVIEW_STRICT、POLISH、STATE_EXTRACT、STATE_UPDATE、QUALITY_CHECK，以及在启用质量门禁时检查 LLM_SCORE。

## 章节大纲格式

chapter_all.json 需要是数组，或者包含 chapters 字段的对象。每章至少需要满足 ChapterOutline 的字段要求：

- chapter_num
- unit_num
- volume_num
- title
- opening_state
- closing_state
- plot_beats
- fun_point
- conflict
- character_actions
- closing_hook
- pacing_tag
- word_target

其中：

- chapter_num 是章节号
- plot_beats 需要 3 到 5 个情节节拍
- pacing_tag 只能是 build-up、escalation、climax、cooldown、twist 中之一

## 运行方式

脚本参数按章节号区间解释，不是数组下标。

示例：生成第 1 章到第 3 章

```bash
cd /home/ubuntu/novel_generation_v2
.venv/bin/python chapter_generator_v2.py 1 3
```

这会处理 chapter_num 位于 1 到 3 的章节。

参数要求：

- start >= 1
- end >= start

否则程序会直接报错。

## 生成流程

单章处理大致分为：

1. 校验大纲结构
2. 读取上一章尾部与当前角色状态
3. 生成初稿
4. 进行确定性规则检查
5. 必要时触发定向重写
6. 做一次性逻辑修复与润色
7. 再做确定性终审
8. 若仍未过线，触发 LLM 二次裁决与终极润色
9. 通过后保存正文、更新状态与伏笔

## 输出文件说明

生成成功后，常见输出包括：

- chapter_text/chapter_N.txt
  第 N 章正文
- chapter_status/chapter_N_state.json
  第 N 章结束后的合并状态快照
- chapter_status/current_state.json
  当前最新状态快照
- chapter_status/hooks.json
  当前伏笔追踪数据
- chapter_status/character_state.sqlite3
  SQLite 版状态库

如果质量门禁失败，还会生成：

- chapter_status/chapter_N_rejected.txt
  被拒稿的正文与错误信息

如果运行时状态文件损坏，还可能出现：

- *.corrupt.*
  被自动隔离的损坏文件

## 缓存与状态说明

- LLM 缓存默认开启
- 缓存目录默认在 ~/.cache/novel_generation_v2
- 缓存键会区分 provider、model、task_type、响应模式和 token 预算
- HookTracker 现在按生成器实例隔离，避免不同任务之间串伏笔状态

## 验证命令

项目自带脚本式回归测试：

```bash
cd /home/ubuntu/novel_generation_v2
.venv/bin/python test_optimized_system.py
```

这个测试会覆盖：

- 确定性验证器
- 状态管理与 SQLite 存储
- LLM 客户端缓存隔离
- LLM 评分空返回兜底
- 运行时损坏状态恢复
- Hook 状态隔离
- 预检任务覆盖
- 批处理按章节号选章

## 常见问题

### 1. 运行时报 provider 缺失环境变量

说明对应模型路由需要的 key 没有配置。

处理方法：

- 检查 .env 是否存在
- 检查变量名是否和代码里完全一致
- 如果开启了质量门禁，同时补齐 LLM_SCORE 对应 provider 的配置

### 2. 已有状态文件损坏

程序会自动把损坏文件改名为 .corrupt.*，并回退为安全空状态继续运行。

### 3. 为什么命令 1 3 现在会处理第 1 到第 3 章

当前版本把命令行参数解释为章节号区间，而不是数组下标。这更符合实际使用习惯，也避免跳过首章。

### 4. 为什么有些章节会被拒稿

如果确定性评分和 LLM 联合裁决都没有达到通过阈值，章节会被视为不合格并停止后续批量生成。

## 建议操作顺序

1. 先准备好 chapter_all.json
2. 配置 .env 和模型 API Key
3. 先跑一小段章节区间做 smoke test，例如 1 到 3
4. 检查 chapter_text、chapter_status 和日志输出
5. 确认质量门禁符合预期后再跑大批量章节