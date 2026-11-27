# S4 · RAG 课程问答说明

本阶段完成题目二的核心智能功能：学生提问时，系统只检索“当前有权访问的教师公共资料 + 自己的私人笔记”，生成带引用来源的回答，并把问答过程写入数据库，做到可追溯、可审计。

## 1. 完成范围

- 新增页面 `GET/POST /courses/<id>/qa`，只有已选该课程的学生能进入。
- 新增检索模块 `rag/retriever.py`：SQL 权限白名单 + pyseekdb 向量检索 + MySQL 二次校验。
- 新增生成模块 `rag/generator.py`：优先调用 DeepSeek；无 Key 或调用失败时降级为原文摘录式摘要。
- 新增编排模块 `rag/qa.py`：检索 → 生成 → 结构化引用 → 耗时统计。
- `qa_records` 表增加 `answer_mode`、`model_name`，保存每次问答的生成模式与模型。
- 课程详情页（学生已选状态）新增“课程问答”入口。
- 新增 S4 冒烟测试 `scripts/smoke_test_s4.py`，20 项全部通过。

## 2. 数据流

```text
学生提交问题
  │
  ├─ 路由校验：role=student，且 enrollments.status='enrolled'
  │
  ├─ visible_material_ids(course_id, student_id)
  │     SQL 同时满足：
  │       1) 该学生在这门课已选课
  │       2) materials.status='active'
  │       3) materials.owner_id=本人 OR visibility='public'
  │
  ├─ 可见集合为空 → 直接返回“没有可访问资料”，不查向量库
  │
  ├─ BGE 查询编码（前缀：为这个句子生成表示以用于检索相关文章：）
  │
  ├─ collection.query(
  │       n_results=6,
  │       where={"material_id": {"$in": [可见 id]}}
  │   )
  │
  ├─ 用 vector_id 回 MySQL：
  │     doc_chunks JOIN materials JOIN users JOIN courses
  │     再次校验 m.status='active' 且 (owner=本人 OR public)
  │     已删除/权限变化的向量直接丢弃
  │
  ├─ 生成回答（DeepSeek 或摘录式降级）
  │
  ├─ 组装 citations：
  │     material_id / 标题 / 原文件名 / 块号 / 公共或私人 /
  │     上传者 / 课程 / 摘录 / L2 距离
  │
  ├─ INSERT qa_records
  │
  └─ 302 到 ?qid=N，展示回答、引用、检索范围、最近提问
```

## 3. 权限设计（重点）

任务书要求“权限必须在检索候选阶段过滤”，本项目做了三层：

### 第一层：路由层

```python
@app.route("/courses/<int:course_id>/qa", methods=["GET", "POST"])
@role_required("student")
def course_qa(course_id):
    if not _is_enrolled(course_id, session["user_id"]):
        abort(403)
```

- 教师访问：403（问答页只面向学生）。
- 未选课学生访问：403，不能靠猜课程 ID 进入。

### 第二层：SQL 候选白名单

```sql
SELECT m.id
FROM materials m
JOIN enrollments e
  ON e.course_id = m.course_id
 AND e.student_id = %s
 AND e.status = 'enrolled'
WHERE m.course_id = %s
  AND m.status = 'active'
  AND (m.owner_id = %s OR m.visibility = 'public')
ORDER BY m.id;
```

这个查询同时表达三件事：已选课、资料有效、可见性匹配。返回的 `material_id` 列表直接作为向量检索的 `where` 条件。

### 第三层：向量命中后的 MySQL 二次校验

```sql
SELECT c.vector_id, c.chunk_no, c.content,
       m.id AS material_id, m.title, m.visibility, m.owner_id,
       u.display_name AS owner_name,
       co.name AS course_name, co.code AS course_code
FROM doc_chunks c
JOIN materials m ON m.id = c.material_id
JOIN users u ON u.id = m.owner_id
JOIN courses co ON co.id = m.course_id
WHERE c.vector_id IN (...)
  AND m.status = 'active'
  AND (m.owner_id = %s OR m.visibility = 'public');
```

即使向量库里的向量还没删干净（例如删除事务刚提交、向量删除失败），只要 MySQL 里资料已软删除或权限变化，这条命中就不会进入上下文，也不会出现在引用里。

### 权限矩阵

| 访问者 | 教师公共资料 | 自己的私人笔记 | 其他学生的私人笔记 | 未选课/已删除资料 |
|---|---|---|---|---|
| 已选课学生 | 可见、可检索 | 可见、可检索 | 不可见 | 不可见 |
| 未选课学生 | 不可见（403） | 不可见 | 不可见 | 不可见 |
| 教师 | 可管理 | 不可见 | 不可见 | 不可见 |
| 教师访问问答页 | 403（问答只面向学生） | — | — | — |

## 4. 检索实现

- 嵌入模型：`BGE-small-zh-v1.5`，512 维，CPU，`normalize_embeddings=True`。
- 距离：`l2`，按距离升序取 Top-K，默认 `RAG_TOP_K=6`。
- 查询前缀：`为这个句子生成表示以用于检索相关文章：`（BGE 中文检索推荐写法）。
- 可见集合为空时，`retrieve()` 直接返回空结果，不加载/不查询向量库。
- 引用摘录 `_snippet` 会去掉 Markdown 标题行、压缩空白，按句号/问号/分号截断到约 220 字，避免引用卡片出现 `#` 标题。
- 没有设置距离阈值：当前 Top-K 固定 6，靠生成阶段的提示词与摘录筛选控制；后续可加 `RAG_MIN_SCORE`。

## 5. 生成实现

### 5.1 有 DeepSeek Key

```python
OpenAI(
    api_key=Config.DEEPSEEK_API_KEY,
    base_url="https://api.deepseek.com",
    timeout=60,
)
client.chat.completions.create(
    model="deepseek-flash",
    messages=[system_prompt, user_prompt],
    temperature=0.2,
    max_tokens=700,
    extra_body={"thinking": {"type": "disabled"}},
)
```

System Prompt 的关键约束：

- 只能依据提供的资料片段回答，不得使用片段外知识，不得编造。
- 先直接回答，再解释关键区别或步骤。
- 每个重要结论后标注 `[n]`。
- 资料不足时明确说“现有资料不足以完整回答”，并指出缺少什么。
- 中文，500 字以内。

### 5.2 无 Key 或调用失败

- 使用 `_fallback()`：从命中分块中按问题词项（英文/数字 token + 中文二元组）打分，抽取最相关句子，逐条标 `[n]`。
- 开头说明“根据检索到的资料，可以概括为：”，结尾说明：
  - 无 Key：`当前未配置 DEEPSEEK_API_KEY，以上为原文摘录式摘要；配置后会由 DeepSeek 综合生成回答。`
  - 调用失败：`大模型调用失败（异常类型），已降级为检索摘要。`
- 数据库 `answer_mode='extractive'`，`model_name=NULL`；页面显示“检索摘要”与“离线摘要模式”提示，不会伪装成大模型生成。

## 6. qa_records 表

```sql
CREATE TABLE qa_records (
    id              BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    student_id      BIGINT UNSIGNED NOT NULL,
    course_id       BIGINT UNSIGNED NOT NULL,
    question        TEXT NOT NULL,
    answer          MEDIUMTEXT NULL,
    answer_mode     ENUM('llm', 'extractive') NOT NULL DEFAULT 'extractive',
    model_name      VARCHAR(50) NULL,
    citations       JSON NULL,
    latency_ms      INT UNSIGNED NULL,
    created_at      DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    KEY idx_qa_student_time (student_id, created_at),
    KEY idx_qa_course (course_id),
    CONSTRAINT fk_qa_student FOREIGN KEY (student_id) REFERENCES users(id) ON DELETE CASCADE,
    CONSTRAINT fk_qa_course  FOREIGN KEY (course_id)  REFERENCES courses(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
```

`citations` 是 JSON 数组，每条结构：

```json
{
  "index": 1,
  "material_id": 8,
  "title": "张一鸣的 BCNF 复习笔记",
  "original_name": "学生笔记_BCNF复习.md",
  "chunk_no": 1,
  "visibility": "private",
  "owner_name": "张一鸣",
  "course_name": "数据库系统原理",
  "course_code": "DB201",
  "snippet": "3NF 的口诀是……",
  "distance": 0.3125
}
```

引用可回溯链路：

```text
回答里的 [1]
  → qa_records.citations[0]
  → material_id + chunk_no
  → doc_chunks.material_id + chunk_no
  → doc_chunks.vector_id
  → SeekDB collection 中的向量
  → materials.stored_path 原文件下载
```

## 7. 页面与交互

`templates/course_qa.html` 包含：

- 问题输入框（最多 500 字）、示例问题按钮。
- 回答卡片：生成模式徽章、耗时、时间、正文。
- 引用来源卡片：编号、标题、公共/私人标记、上传者、块号、摘录、下载按钮。
- 检索范围说明：本课程公共资料 / 本人私人笔记 / 其他学生私人笔记不可见 / 未选课与已删除资料不可见。
- 最近提问历史：问题、时间、耗时、引用条数，可点开历史 `?qid=`。
- 无 Key 时顶部黄色提示“当前未配置 DEEPSEEK_API_KEY……”。

课程详情页学生已选时显示“课程问答”按钮；未选课/容量已满不显示。

## 8. 测试结果

`scripts/smoke_test_s4.py`：**20/20 通过**。

覆盖项（与脚本输出一一对应）：

1. 学生可访问问答页，页面含“问课程资料”“检索范围”。
2. 提问成功，跳转 `?qid=N`，页面含“引用来源”。
3. 回答页显示“检索摘要”标记。
4. 回答正文含 BCNF/3NF 内容。
5. `qa_records` 写入成功，`answer_mode='extractive'`，`latency_ms` 非空，引用 ≥2 条。
6. 引用同时包含公共课件（material 1）和本人私人笔记（material 8）。
7. 所有引用 `material_id` 都在 `visible_material_ids(DB201, s_zhang)` 内。
8. `visible_material_ids(DB201, s_zhang) = [1,5,6,7,8]`。
9. `visible_material_ids(DB201, s_liu) = []`（未选课）。
10. `s_liu` 提问 403。
11. 教师访问问答页 403。
12. 上传临时公共资料成功并 `indexed`。
13. 临时资料能被检索并进入引用。
14. 删除临时资料后 `doc_chunks` 清零。
15. 删除后再提问，引用里不再出现该资料。
16. 退课后可见集合为空。
17. 退课后问答页 403。
18. 重新选课后可见集合恢复。
19. 重新选课后问答页恢复 200。
20. 测试问答记录清理干净。

S1/S2 回归 19/19、S3 测试 29/29 仍然通过。

## 9. 截图

| 文件 | 内容 |
|---|---|
| `screenshots/14-qa-empty.png` | 问答空状态：问题输入、示例问题、检索范围、Top-K |
| `screenshots/15-qa-answer.png` | BCNF/3NF 回答：摘要正文、6 条引用、公共/私人标记、最近提问 |
| `screenshots/16-student-qa-entry.png` | 学生课程详情页的“课程问答”入口 |
| `screenshots/17-stats-with-qa.png` | 统计页：问答记录数、资料/分块数 |

## 10. 演示步骤

1. 用 `s_zhang / 123456` 登录。
2. 进入“我的课程”→ `DB201 数据库系统原理`→ 点“课程问答”。
3. 在问题框输入：`结合老师的课件和我上传的笔记，解释 BCNF 与 3NF 的区别`。
4. 点“提问并检索”，等待回答生成（首次加载 BGE 模型约 10–15 秒，后续请求通常 1 秒内）。
5. 指出回答里的 `[1]…[6]`，以及下方引用卡片：第 1 条是“张一鸣的 BCNF 复习笔记（私人）”，第 2–6 条是王建国的公共课件。
6. 点引用卡片右侧下载按钮，可下载原文件。
7. 换 `s_liu` 登录，直接访问 `http://localhost:5000/courses/1/qa`，显示 403。
8. 用教师 `t_wang` 访问同一 URL，显示 403。
9. 回到 `s_zhang`，退课 `DB201`，刷新问答页 → 403；重新选课后恢复。

## 11. 当前限制与后续

- **未配置 DEEPSEEK_API_KEY**：当前演示为摘录式降级，`answer_mode='extractive'`；配置 Key 后重启 Flask 自动切换为 DeepSeek 生成，不需要改代码。
- **Top-K 无阈值**：固定召回 6 条，问题与课程资料完全不相关时也会带引用；后续可加距离阈值或让模型判断“资料不足”。
- **首次加载慢**：BGE 模型在 Flask 进程内单例懒加载，首次请求约 10–15 秒；演示前先预热一次即可。
- **单进程模型**：当前用单进程 Flask 演示；多 worker 会各自加载一份模型，生产环境应改用独立 embedding 服务。
- **引用高亮**：目前引用卡片展示摘录，尚未做原文定位/高亮；后续可在 `doc_chunks` 上增加字符偏移。
