# CourseKB · 智能课程管理与学习知识库系统

数据库系统综合应用实验 · 题目二。**阶段一（实验0）、阶段二（选用实验1 RAG）与 S1–S4 全部完成**：数据库设计、课程与选课、资料管理与向量索引、RAG 课程问答；演示视频与最终实验报告已随提交包提供。

> **运行前须知**：仓库与提交包**不含 `.env`**（避免泄露数据库密码与 API Key）。请从 `.env.example` 复制后填写；智能问答需**自备 DeepSeek API Key**，未配置时自动降级为原文摘录式回答。详见 [docs/分发与运行指南.md](docs/分发与运行指南.md) 第 5 节。

技术底座：

- **MySQL 8.0（InnoDB）**：业务表、SQL、事务、行锁、索引、权限过滤
- **Flask 3.1 + Jinja2 + Bootstrap 5**：B/S 图形化界面
- **pyseekdb 1.4 嵌入式 + BGE-small-zh-v1.5（512 维）**：资料切块向量索引
- **DeepSeek API**：S4 阶段接入 RAG 回答

## 界面预览

![教师资料管理](screenshots/08-teacher-materials.png)

![RAG 课程问答](screenshots/15-qa-answer.png)

![数据统计](screenshots/17-stats-with-qa.png)

## 目录结构

```
course-kb/
├── app.py                  # Flask 入口与全部路由（S1-S4）
├── auth.py                 # 登录/角色装饰器/授课关系判断
├── config.py               # 环境变量、上传、RAG 与向量库配置
├── db.py                   # PyMySQL 连接、查询、事务上下文
├── rag/
│   ├── extract.py          # PDF/DOCX/PPTX/TXT/MD 文本抽取
│   ├── chunking.py         # 300 字窗口、100 字重叠、按标点断句
│   ├── embedding.py        # BGE-small-zh-v1.5 编码（CPU 单例）
│   ├── vector_store.py     # pyseekdb collection 懒加载
│   ├── indexer.py          # 抽取→切块→编码→SeekDB→doc_chunks
│   ├── retriever.py        # S4 权限白名单 + 向量检索 + MySQL 二次校验
│   ├── generator.py        # S4 DeepSeek 生成 / 无 Key 降级摘要
│   └── qa.py               # S4 问答编排与结构化引用
├── sql/schema.sql          # 7 张业务表
├── scripts/
│   ├── bootstrap.sh        # 全新机器一键准备环境（装依赖、下模型、建库、初始化）
│   ├── init_db.py          # 建表 + 种子数据（支持 --reset）
│   ├── setup_mysql.sql     # 建库、建应用账号
│   ├── index_materials.py  # 批量建立/重建索引
│   ├── smoke_test.py       # S1/S2 回归测试（27 项）
│   ├── smoke_test_s3.py    # S3 测试（38 项）
│   ├── smoke_test_s4.py    # S4 测试（21 项）
│   ├── check_deepseek.py   # 检查真实 DeepSeek 调用与降级状态
│   ├── seed_s3_demo.py     # 上传演示资料
│   ├── make_s3_screenshots.py
│   ├── make_s4_screenshots.py
│   └── run.sh              # 一键启动
├── templates/              # base/login/courses/detail/upload/edit/qa/stats/error
├── static/style.css        # 自定义界面样式
├── samples/                # 演示用 Markdown/DOCX/PPTX 资料
├── uploads/                # 资料原文（按课程 ID 分目录）
├── data/course_kb.db/      # pyseekdb 嵌入式数据目录
├── docs/                   # S3/S4 阶段说明、分发与运行指南
├── requirements.txt
└── README.md
```

## 快速启动

**在全新的机器上，直接跑一键脚本**（Windows 需先装 WSL2 + Ubuntu 24.04）：

```bash
bash scripts/bootstrap.sh
```

脚本会自动建 `.venv`、装 CPU 版 torch 与依赖、下载 BGE 模型、生成 `.env`、建库并初始化数据（MySQL 需先按指南装好，脚本体检时会提示）。首次运行会提醒你改数据库密码，改完再跑一次即可。手动步骤与排错见 **[docs/分发与运行指南.md](docs/分发与运行指南.md)**。

手动方式：

```bash
cd ~/seekdb-labs/course-kb

# 1. 建库与应用账号（只需一次）
#    先把 scripts/setup_mysql.sql 里的 change-me 改成你的数据库密码
sudo mysql < scripts/setup_mysql.sql

# 2. 安装依赖（已创建 .venv 的话可跳过）
python3 -m venv .venv
.venv/bin/pip install torch --index-url https://download.pytorch.org/whl/cpu
.venv/bin/pip install -r requirements.txt

# 3. 下载词向量模型（首次必须，约 184MB）
mkdir -p ~/seekdb-labs/models/bge-small-zh-v1.5
HF_ENDPOINT=https://hf-mirror.com .venv/bin/python -c "from huggingface_hub import snapshot_download; snapshot_download('BAAI/bge-small-zh-v1.5', local_dir='$HOME/seekdb-labs/models/bge-small-zh-v1.5')"

# 4. 建表 + 写入演示数据
.venv/bin/python scripts/init_db.py

# 5. 配置环境变量（数据库密码、可选的 DeepSeek Key）
cp .env.example .env
# 编辑 .env：至少确认 DB_* 与 setup_mysql.sql 一致；DEEPSEEK_API_KEY 需自备（留空走摘录式降级）

# 6. 启动
.venv/bin/python app.py
```

浏览器打开 **http://localhost:5000**。WSL2 会自动把端口转发到 Windows 本机。

若 MySQL 没启动：

```bash
sudo service mysql start
```

演示时建议后台常驻，避免关掉终端窗口服务就退出：

```bash
sudo cp scripts/coursekb.service /etc/systemd/system/coursekb.service
sudo systemctl daemon-reload && sudo systemctl enable --now coursekb
# 之后：sudo systemctl status coursekb / restart coursekb / stop coursekb
```

前端依赖（Bootstrap 5.3.3、Bootstrap Icons 及字体）已放在 `static/vendor/`，不再依赖 CDN，教室断网也能正常渲染。

## 演示账号

| 角色 | 用户名 | 密码 | 姓名 |
|---|---|---|---|
| 教师 | `t_wang` | `123456` | 王建国 |
| 教师 | `t_li` | `123456` | 李明 |
| 学生 | `s_zhang` | `123456` | 张一鸣 |
| 学生 | `s_liu` | `123456` | 刘思远 |
| 学生 | `s_chen` | `123456` | 陈雨 |

种子数据里 `DBF301` 容量为 2，已被两名学生选满，用来演示“容量已满”。

## 已实现功能（S1 + S2 + S3 + S4）

### S1 / S2
- 登录、退出、会话保持；教师/学生两类角色
- 个人中心：维护显示姓名、校验当前密码后修改登录密码
- 课程列表：按课程名/课程号搜索；教师只看自己教的课；学生可筛选“我的已选”
- 选课：`SELECT ... FOR UPDATE` 行锁 + 事务 + 唯一键，防重复、防超卖
- 退课：保留选课历史（`status='dropped'`），恢复容量
- 教师建课与编辑：课程号唯一、学分/容量校验、开放/关闭选课；容量不得低于实际在选人数
- 课程详情：容量进度、选课名单、计数一致性检查
- 统计页：多表关联 + 聚合子查询，展示资料/分块/问答数量
- 六类异常提示：重复选课、容量满、未选退课、越权、课程不存在、数据库异常
- 403/404/413/500 统一错误页

### S3 资料管理
- 教师上传自己课程的公共资料；学生只能在自己已选课程上传私人笔记
- 服务端强制可见性：教师 `public`，学生 `private`，不依赖前端传参
- 文件校验：仅 PDF/DOCX/PPTX/TXT/MD，单文件默认 100MB（`MAX_UPLOAD_MB` 可调），空文件拒绝
- 资料列表按角色过滤：学生看到“公共资料 + 自己的私人笔记”，教师看到公共资料，未选课学生看不到资料区
- 资料条件查询：按标题/文件名关键词、按文件类型（PDF/DOCX/PPTX/TXT/MD）筛选
- 支持下载、改标题、替换文件（替换后自动重建索引）、删除；标题同步更新 SeekDB 元数据
- 删除资料时同步删除 `doc_chunks` 与 SeekDB 向量；索引失败可手动重建
- 文本抽取 → 300/100 切块 → BGE 512 维编码 → pyseekdb 写入
- `materials` 记录 `index_status`、`chunk_count`、`indexed_at`、`index_error`，列表页显示分块数与失败原因
- 新索引使用独立临时向量 ID，成功后才切换 MySQL 分块映射；失败替换不会覆盖旧文件、旧分块或旧索引
- 学生退课后，下载、编辑、删除、重建索引均重新校验在选状态，不能靠旧 URL 绕过

### S4 RAG 课程问答
- 仅已选课学生可进入 `/courses/<id>/qa`；教师和未选课学生直接 403
- 提问先走 SQL 可见性白名单：本课程教师公共资料 + 本人私人笔记；其他学生的私人笔记、未选课/已删除资料不进入候选
- 向量检索带 `where={"material_id":{"$in":[可见 id]}}`，检索后再回 MySQL 二次校验课程、在选状态、资料状态与归属
- 默认 L2 距离阈值 1.0（`RAG_MAX_DISTANCE` 可调），低相关问题明确拒答；每份资料最多占 2 个上下文片段，减少单一资料刷屏
- 回答带 `[n]` 引用编号；引用卡片显示资料标题、公共/私人标记、块号、摘录、下载入口；模型输出的超范围引用编号会被移除
- 支持 DeepSeek 生成；没有 `DEEPSEEK_API_KEY` 或调用失败时自动降级为原文摘录式摘要，页面明确标注模式
- 每次问答写入 `qa_records`，保存问题、回答、生成模式、模型名、引用 JSON、耗时
- 问答历史按学生 + 课程隔离，只能查看自己的记录；直接改 `qid` 查看他人记录返回 404
- 退课后问答页立即 403；重新选课后恢复；删除资料后引用同步消失

## 关键设计

### 1. 选课事务

```sql
START TRANSACTION;
SELECT capacity, enrolled_count FROM courses WHERE id = %s FOR UPDATE;
-- 应用层判断：是否已选、是否已满
INSERT INTO enrollments (course_id, student_id, status) VALUES (%s, %s, 'enrolled');
UPDATE courses SET enrolled_count = enrolled_count + 1 WHERE id = %s;
COMMIT;
```

`FOR UPDATE` 锁住课程行，保证并发选课时容量判断和人数更新串行化；`uk_enroll_course_student` 唯一键兜底重复选课。

### 2. 退课不删记录

退课只把 `enrollments.status` 改为 `dropped` 并写 `dropped_at`，再次选课时复用同一条记录。这样既保留业务历史，也避免“退课再选”撞唯一键。

### 3. 为什么有两个“人数”

- `courses.enrolled_count`：事务内维护的汇总字段，列表页和详情页读取快
- `enrollments` 中 `status='enrolled'` 的实际计数：事实来源

详情页和统计页会对比两者，出现不一致时红色告警，用来证明事务确实保证了数据一致性。

### 4. 索引

| 索引 | 用途 |
|---|---|
| `uk_users_username` | 登录按用户名唯一查找 |
| `uk_courses_code` | 课程号唯一、按课程号搜索 |
| `uk_enroll_course_student` | 防重复选课 |
| `idx_enroll_course_status` | 选课名单、容量统计 |
| `idx_material_course_visibility` | 按课程 + 可见性 + 状态筛资料 |
| `idx_material_index_status` | 批量找出待索引/失败资料 |
| `uk_chunk_material_no`、`uk_chunk_vector_id` | 分块与向量记录一一对应 |
| `idx_qa_student_time` | 按学生查问答历史 |

### 5. 为什么用 MySQL + pyseekdb 双存储

任务书允许“关系型 DBMS 负责业务、SeekDB 负责智能检索”，但要求说明关联与同步。本项目的做法：

- MySQL 存全部业务关系：`materials`（资料元数据/权限/索引状态）、`doc_chunks`（分块正文/块号/`vector_id`）
- pyseekdb 只存向量与最小检索元数据：`material_id`、`course_id`、`owner_id`、`visibility`、`chunk_no`、`title`
- 关联键：`materials.id` ↔ `doc_chunks.material_id` ↔ `vector_id = m{material_id}_c{chunk_no:03d}`

MySQL 负责事务、行锁、唯一约束、JOIN 和聚合；向量库不承担关系模式，避免用 Collection metadata 代替业务表。

### 6. S3 索引流水线

```text
上传文件
  → 服务端校验扩展名/大小/空文件
  → 原文件写入 uploads/{course_id}/{uuid}.{ext}
  → INSERT materials(index_status='pending')
  → 按类型抽取文本（pypdf / python-docx / python-pptx / 文本读取）
  → chunk_text(size=300, overlap=100, 优先在句号/问号/换行处断开)
  → BGE-small-zh-v1.5 编码，normalize，512 维
  → collection.add(ids, documents, metadatas, embeddings) + refresh_index()
  → INSERT doc_chunks + UPDATE materials(index_status='indexed', chunk_count=N)
```

任何一步失败：事务回滚、删除已写入的向量、`materials.index_status='failed'` 并记录 `index_error`，前端显示“重建索引”按钮。

### 7. S3 权限过滤

资料列表在 SQL 层过滤，而不是前端隐藏：

```sql
SELECT m.*
FROM materials m
WHERE m.course_id = %s
  AND m.status = 'active'
  AND (m.owner_id = %s OR m.visibility = 'public')
```

- 教师：必须是该课程授课教师才能上传；只能管理自己的公共资料
- 学生：必须处于 `enrollments.status='enrolled'` 才能上传；私人资料只有本人可见
- 下载、编辑、删除、重建索引都走同一套 `_can_view_material` / `_can_manage_material` 服务端检查
- 未选课学生访问课程资料区直接 403 或空状态，不能靠猜 `material_id` 绕过

S4 的 RAG 检索会复用同一套 SQL 可见性查询，把结果作为 `material_id` 白名单传给 `collection.query(where={"material_id": {"$in": [...]}})`，保证检索前过滤。

### 8. S4 RAG 问答流水线

```text
学生提问
  → 校验：student 角色 + 当前课程 enrollments.status='enrolled'
  → visible_material_ids(course_id, student_id)
       SQL: 已选课 + m.status='active' + (m.owner_id=本人 OR m.visibility='public')
  → 可见集合为空：直接返回“没有可访问资料”，不查向量库
  → BGE 查询编码（带“为这个句子生成表示以用于检索相关文章：”前缀）
  → collection.query(n_results=6, where={"material_id":{"$in":可见 id}})
  → 用 vector_id 回 MySQL JOIN doc_chunks/materials/users/courses
       二次校验 m.status='active' 且 (m.owner_id=本人 OR public)
       已删除或权限变化的向量直接丢弃
  → 生成：DeepSeek（有 Key）/ 原文摘录摘要（无 Key 或失败）
  → 结构化 citations（资料标题、块号、公共/私人、摘录、距离）
  → INSERT qa_records
  → 重定向到 ?qid=N，页面展示回答、引用来源、检索范围、历史
```

关键点：

- **权限在候选阶段过滤**：不是先检索再隐藏，而是可见集合为空就不查向量库；`where` 限制只在白名单内召回。
- **二次校验兜底**：向量删除失败、资料刚被软删除、权限刚变化时，MySQL JOIN 会把这些命中丢掉。
- **引用可回溯**：`material_id + chunk_no + vector_id` 三元组能从回答回到 `doc_chunks` 再回到原文件。
- **降级不伪装**：无 Key 时 `answer_mode='extractive'`，页面显示“离线摘要模式”，不会把摘录说成大模型生成。

## 测试

```bash
# S1/S2：27 项
.venv/bin/python scripts/smoke_test.py

# S3：38 项（上传、筛选、权限隔离、索引、替换、删除同步、失败重试）
.venv/bin/python scripts/smoke_test_s3.py

# S4：21 项（问答、引用、权限、删除同步、退课/复选）
.venv/bin/python scripts/smoke_test_s4.py
```

S3 测试覆盖的关键场景：

- 非授课教师 / 未选课学生上传被 403
- 非法扩展名、空文件、无文本 PDF
- 教师公共资料入库、切块、可被已选课学生看到
- 按资料标题关键词、按文件类型筛选
- 学生私人笔记对教师和其他学生不可见、不可下载
- 改标题、替换文件重建索引、删除后分块和向量同步清理

S4 测试覆盖的关键场景（21/21）：

- 学生可访问问答页；教师、未选课学生提问/访问被 403
- 回答页出现 `[n]` 引用、检索摘要标记、BCNF/3NF 内容
- `qa_records` 写入 `answer_mode='extractive'`、耗时、6 条引用 JSON
- 引用同时包含公共课件和本人私人笔记
- 所有引用 `material_id` 都在当前学生可见集合内
- 上传临时公共资料后能检索到；删除后分块清零、引用不再出现
- 退课后可见集合为空、问答页 403；重新选课后恢复 200
- 测试数据自动清理，不污染演示资料

## 提交状态与后续（可选）

已随提交包提供：最终实验报告（含 ER 图、测试与检索评估）、9 分 07 秒实操演示视频（12 个章节分段页、16 个分镜、149 条内嵌字幕）与讲解稿、阶段性报告、SQL 脚本与测试日志。

后续仅剩可选增强，不影响验收：

- 引用卡片补充文件类型、索引状态等字段
- 引用高亮、分块原文跳转
- 更换更大的嵌入模型或多路召回（当前 BGE-small-zh-v1.5 + Top-6 已满足课程资料规模）

## 常见问题

**MySQL 未启动**：`sudo service mysql start`，再 `mysqladmin ping` 检查。

**Access denied**：确认 `.env` 的账号密码与 `scripts/setup_mysql.sql` 一致；重跑一次 setup。

**端口被占用**：改 `app.py` 末尾的 `port=5000`，或 `fuser -k 5000/tcp`。

**想重置演示数据**：`.venv/bin/python scripts/init_db.py --reset`（会删表重建，慎用）。

## 验收演示顺序

1. 教师登录 → 新建课程 → 查看选课名单
2. 学生登录 → 选课 → 重复选课（提示拦截）→ 退课 → 再选
3. 打开 `DBF301` → 容量已满，按钮禁用
4. 用另一个学生账号同时抢最后一个名额，演示行锁与一致性
5. 统计页 → 展示聚合查询与一致性列
6. 详情页 → 展示计数与实际选课数对比
7. 教师 `t_wang` 打开 `DB201` → 上传公共课件 → 列表显示“已索引 N 块” → 下载/改名/删除
8. 学生 `s_zhang` 打开 `DB201` → 能看到教师公共资料 → 上传私人笔记 → 列表出现“私人”标记
9. 换 `s_liu`（未选 `DB201`）→ 资料区不可访问；直接拼资料下载 URL → 403
10. 用教师账号打开同一课程 → 看不到学生的私人笔记；直接下载该笔记 → 403
11. 删除一份资料 → 刷新列表消失；`doc_chunks` 与 SeekDB 向量同步清理（可配合 `scripts/index_materials.py` 或统计页演示）
12. 学生 `s_zhang` 打开 `DB201` → 点“课程问答” → 提问“结合老师的课件和我上传的笔记，解释 BCNF 与 3NF 的区别”
13. 回答页展示：回答正文、[1]…[6] 引用卡片、公共/私人标记、检索范围说明、最近提问
14. 用 `s_liu`（未选 `DB201`）直接访问 `/courses/1/qa` → 403；用教师账号访问 → 403
15. 退课后 `s_zhang` 刷新问答页 → 403；重新选课后恢复
