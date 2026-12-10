-- ============================================================
-- CourseKB 视图定义（可选加分项，对应实验报告 6.2 视图设计）
-- 运行：mysql -t course_kb < sql/views.sql
-- 说明：SQL SECURITY INVOKER 表示以调用者权限执行，不清空/不绕过业务层的
--       可见性控制；不写 DEFINER，避免换机器后因账号不存在而导入失败。
-- ============================================================
SET NAMES utf8mb4;
USE course_kb;

CREATE OR REPLACE SQL SECURITY INVOKER VIEW v_course_overview AS
SELECT
    c.id                                AS course_id,
    c.code                              AS code,
    c.name                              AS name,
    c.capacity                          AS capacity,
    c.enrolled_count                    AS enrolled_count,
    (c.capacity - c.enrolled_count)     AS remaining,
    COUNT(DISTINCT ct.teacher_id)       AS teacher_count,
    COUNT(DISTINCT m.id)                AS material_count
FROM courses c
LEFT JOIN course_teachers ct ON ct.course_id = c.id
LEFT JOIN materials m        ON m.course_id = c.id AND m.status = 'active'
GROUP BY c.id, c.code, c.name, c.capacity, c.enrolled_count;
