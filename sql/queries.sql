-- ============================================================
-- CourseKB 关键业务查询（验收 / 报告用）
-- 题目二：基于 SeekDB 的智能课程管理与学习知识库系统
--
-- 前置：已导入 sql/schema.sql 与 sql/seed.sql，数据库为 course_kb。
-- 运行：mysql -t course_kb < sql/queries.sql   （-t 输出表格，便于截图进报告）
-- 每个查询前的"-- [Qx]"标明它对应的验收点，输出结果与报告"测试和运行"一章一致。
-- ============================================================
SET NAMES utf8mb4;
USE course_kb;

SELECT '==== Q1 全库数据概览（单表聚合，确认基线） ====' AS '';
SELECT 'users' AS 表名, COUNT(*) AS 行数 FROM users
UNION ALL SELECT 'courses', COUNT(*) FROM courses
UNION ALL SELECT 'course_teachers', COUNT(*) FROM course_teachers
UNION ALL SELECT 'enrollments', COUNT(*) FROM enrollments
UNION ALL SELECT 'materials(有效)', COUNT(*) FROM materials WHERE status = 'active'
UNION ALL SELECT 'doc_chunks', COUNT(*) FROM doc_chunks
UNION ALL SELECT 'qa_records', COUNT(*) FROM qa_records;

-- [Q2] 四表关联 + 多级聚合：课程 → 主讲教师 → 资料 → 分块
-- 覆盖"至少一项多表 JOIN"与"一项聚合统计"，同时说明 course_teachers、
-- materials、doc_chunks 三张表如何通过外键串起来。
SELECT '==== Q2 课程 × 主讲教师 × 资料 × 分块（四表 JOIN） ====' AS '';
SELECT
    c.code                        AS 课程号,
    c.name                        AS 课程名,
    u.display_name                AS 主讲教师,
    COUNT(DISTINCT m.id)          AS 有效资料数,
    COALESCE(SUM(m.chunk_count), 0) AS 切片总数
FROM courses c
JOIN course_teachers ct ON ct.course_id = c.id AND ct.is_owner = 1
JOIN users u           ON u.id = ct.teacher_id
LEFT JOIN materials m  ON m.course_id = c.id AND m.status = 'active'
GROUP BY c.id, c.code, c.name, u.display_name
ORDER BY 有效资料数 DESC, c.code;

-- [Q3] 三表关联：选课明细（学生 / 课程 / 状态）
-- 用于现场演示"普通 SQL、多表关联"，并展示已退课记录仍保留（status=dropped）。
SELECT '==== Q3 选课明细（学生 × 课程 × 状态） ====' AS '';
SELECT
    e.id                AS 记录号,
    s.username          AS 学号账号,
    s.display_name      AS 学生,
    c.code              AS 课程号,
    c.name              AS 课程名,
    e.status            AS 选课状态,
    e.enrolled_at       AS 选课时间,
    e.dropped_at        AS 退课时间
FROM enrollments e
JOIN users s   ON s.id = e.student_id
JOIN courses c ON c.id = e.course_id
ORDER BY c.code, e.status, s.id;

-- [Q4] 聚合统计：每门课的选课、容量利用率、退课与资料情况
-- 演示"一项聚合统计 + 多表 LEFT JOIN + 条件聚合（CASE WHEN）"。
SELECT '==== Q4 课程选课与容量统计 ====' AS '';
SELECT
    c.code                                        AS 课程号,
    c.name                                        AS 课程名,
    c.capacity                                    AS 容量,
    COALESCE(SUM(e.status = 'enrolled'), 0)       AS 在读人数,
    COALESCE(SUM(e.status = 'dropped'), 0)        AS 退课人数,
    c.enrolled_count                              AS 汇总字段,
    CONCAT(ROUND(100 * c.enrolled_count / c.capacity, 1), '%') AS 容量利用率,
    (SELECT COUNT(*) FROM materials m
      WHERE m.course_id = c.id AND m.status = 'active')        AS 有效资料数
FROM courses c
LEFT JOIN enrollments e ON e.course_id = c.id
GROUP BY c.id, c.code, c.name, c.capacity, c.enrolled_count
ORDER BY 在读人数 DESC, c.code;

-- [Q5] 事务一致性校验：汇总字段 enrolled_count 必须等于在读记录数
-- 正常基线应返回空集（Empty set）；这是"数据一致性场景"的静态证据。
SELECT '==== Q5 容量汇总一致性校验（应为空集） ====' AS '';
SELECT
    c.code           AS 课程号,
    c.name           AS 课程名,
    c.enrolled_count AS 汇总字段值,
    COUNT(e.id)      AS 实际在读记录数
FROM courses c
LEFT JOIN enrollments e ON e.course_id = c.id AND e.status = 'enrolled'
GROUP BY c.id, c.code, c.name, c.enrolled_count
HAVING c.enrolled_count <> COUNT(e.id);

-- [Q6] 索引设计验证：公开资料查询走 idx_material_course_visibility
-- 看 key 列应为 idx_material_course_visibility，rows 远小于全表扫描。
-- 该索引按 (course_id, visibility, status) 顺序建，正好匹配"某课的公开有效资料"。
SELECT '==== Q6 执行计划：公开资料查询的索引命中 ====' AS '';
EXPLAIN
SELECT id, title, chunk_count
FROM materials
WHERE course_id = 1 AND visibility = 'public' AND status = 'active';

-- [Q7] 权限与私有数据隔离：同一句 SQL，换参数即换可见范围
-- 规则：学生只能看到"已选课程（enrolled）的公开资料" + "自己上传的私有资料"。
-- 下面连跑两次：3=张一鸣（在 DB201 有 5 份公开资料 + 自己 1 份私有笔记 → 6 行）；
-- 4=刘思远（已退 DB201，在读的两门课没有资料 → 0 行），差异即为权限隔离证据。
SELECT '==== Q7-1 学生可见资料：@student_id = 3（张一鸣） ====' AS '';
SET @student_id = 3;
SELECT
    @student_id                AS 当前学生,
    c.code                     AS 课程号,
    m.id                       AS 资料号,
    m.title                    AS 资料标题,
    m.visibility               AS 可见性,
    m.index_status             AS 索引状态
FROM materials m
JOIN courses c     ON c.id = m.course_id
JOIN enrollments e ON e.course_id = m.course_id
                  AND e.student_id = @student_id
                  AND e.status = 'enrolled'
WHERE m.status = 'active'
  AND (m.visibility = 'public' OR m.owner_id = @student_id)
ORDER BY c.code, m.id;

SELECT '==== Q7-2 学生可见资料：@student_id = 4（刘思远，应为空集） ====' AS '';
SET @student_id = 4;
SELECT
    @student_id                AS 当前学生,
    c.code                     AS 课程号,
    m.id                       AS 资料号,
    m.title                    AS 资料标题,
    m.visibility               AS 可见性,
    m.index_status             AS 索引状态
FROM materials m
JOIN courses c     ON c.id = m.course_id
JOIN enrollments e ON e.course_id = m.course_id
                  AND e.student_id = @student_id
                  AND e.status = 'enrolled'
WHERE m.status = 'active'
  AND (m.visibility = 'public' OR m.owner_id = @student_id)
ORDER BY c.code, m.id;

-- [Q8] 智能功能审计：问答记录按课程汇总（LLM 占比、平均延迟）
-- 说明 SeekDB 检索结果如何与关系数据（qa_records.citations）关联回溯。
SELECT '==== Q8 RAG 问答审计统计 ====' AS '';
SELECT
    c.code                                     AS 课程号,
    COUNT(*)                                   AS 问答次数,
    SUM(q.answer_mode = 'llm')                 AS 大模型回答数,
    SUM(q.answer_mode = 'extractive')          AS 抽取式回答数,
    ROUND(AVG(q.latency_ms))                   AS 平均延迟毫秒,
    MAX(q.created_at)                          AS 最近一次
FROM qa_records q
JOIN courses c ON c.id = q.course_id
GROUP BY c.id, c.code
ORDER BY 问答次数 DESC;

-- [Q9] 事务演示：选课（加锁 → 容量校验 → 写记录 → 改汇总）
-- 默认以 ROLLBACK 结束，反复执行不改变数据；现场演示时把最后一行改成 COMMIT，
-- 即可看到 enrollments 新增一行、courses.enrolled_count 同步 +1。
-- 第二个事务同时演示"容量已满则回滚"的异常处理：DBF301 容量 2 且已满。
SELECT '==== Q9 事务演示：选课与超容量回滚 ====' AS '';
START TRANSACTION;
SELECT id, capacity, enrolled_count
  FROM courses WHERE id = 1 FOR UPDATE;
INSERT INTO enrollments (course_id, student_id, status)
  VALUES (1, 5, 'enrolled');
UPDATE courses SET enrolled_count = enrolled_count + 1 WHERE id = 1;
SELECT '事务内可见：DB201 汇总字段已 +1' AS '', enrolled_count FROM courses WHERE id = 1;
ROLLBACK;
SELECT '回滚后恢复' AS '', enrolled_count FROM courses WHERE id = 1;

START TRANSACTION;
SELECT id, capacity, enrolled_count
  FROM courses WHERE id = 3 FOR UPDATE;
-- 容量检查：capacity 2、enrolled_count 2，应用层判定已满，故直接回滚
ROLLBACK;
SELECT 'DBF301 已满，拒绝选课并回滚（异常处理演示）' AS '';

-- [Q10] 基础增删改查示例（全部在事务内完成并回滚，不改动基线数据）
SELECT '==== Q10 增删改查示例（回滚，不留痕） ====' AS '';
START TRANSACTION;
INSERT INTO users (username, password_hash, display_name, role)
  VALUES ('s_demo', 'demo-hash', '演示学生', 'student');
SET @new_id = LAST_INSERT_ID();
SELECT '新增后' AS '', id, username, display_name, role FROM users WHERE id = @new_id;
UPDATE users SET display_name = '演示学生（已改名）' WHERE id = @new_id;
SELECT '修改后' AS '', id, display_name FROM users WHERE id = @new_id;
DELETE FROM users WHERE id = @new_id;
SELECT '删除后剩余同名行数' AS '', COUNT(*) AS 剩余 FROM users WHERE username = 's_demo';
ROLLBACK;
SELECT '基线未被改动' AS '', COUNT(*) AS users总数 FROM users;
