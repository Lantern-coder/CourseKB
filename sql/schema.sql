-- ============================================================
-- CourseKB 数据库结构（MySQL 8.0 / InnoDB / utf8mb4）
-- 题目二：基于 SeekDB 的智能课程管理与学习知识库系统
-- ============================================================
SET NAMES utf8mb4;

-- 1. 用户：教师 / 学生
CREATE TABLE IF NOT EXISTS users (
    id              BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    username        VARCHAR(50)  NOT NULL,
    password_hash   VARCHAR(255) NOT NULL,
    display_name    VARCHAR(50)  NOT NULL,
    role            ENUM('teacher', 'student') NOT NULL,
    created_at      DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uk_users_username (username),
    KEY idx_users_role (role)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='系统用户：教师与学生';

-- 2. 课程：容量与已选人数（enrolled_count 为事务内维护的汇总字段）
CREATE TABLE IF NOT EXISTS courses (
    id              BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    code            VARCHAR(30)  NOT NULL,
    name            VARCHAR(100) NOT NULL,
    credit          DECIMAL(3,1) NOT NULL DEFAULT 3.0,
    capacity        INT UNSIGNED NOT NULL,
    enrolled_count  INT UNSIGNED NOT NULL DEFAULT 0,
    description     TEXT NULL,
    status          ENUM('open', 'closed') NOT NULL DEFAULT 'open',
    created_at      DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uk_courses_code (code),
    CONSTRAINT chk_course_capacity CHECK (capacity > 0),
    CONSTRAINT chk_course_enrolled CHECK (enrolled_count <= capacity)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='课程主表';

-- 3. 授课关系：一门课可有多位教师
CREATE TABLE IF NOT EXISTS course_teachers (
    course_id       BIGINT UNSIGNED NOT NULL,
    teacher_id      BIGINT UNSIGNED NOT NULL,
    is_owner        TINYINT(1) NOT NULL DEFAULT 0,
    PRIMARY KEY (course_id, teacher_id),
    KEY idx_ct_teacher (teacher_id),
    CONSTRAINT fk_ct_course  FOREIGN KEY (course_id)  REFERENCES courses(id) ON DELETE CASCADE,
    CONSTRAINT fk_ct_teacher FOREIGN KEY (teacher_id) REFERENCES users(id)   ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='教师授课关系';

-- 4. 选课记录：唯一键防止同一学生重复选同一门课；退课不删记录
CREATE TABLE IF NOT EXISTS enrollments (
    id              BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    course_id       BIGINT UNSIGNED NOT NULL,
    student_id      BIGINT UNSIGNED NOT NULL,
    status          ENUM('enrolled', 'dropped') NOT NULL DEFAULT 'enrolled',
    enrolled_at     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    dropped_at      DATETIME NULL,
    UNIQUE KEY uk_enroll_course_student (course_id, student_id),
    KEY idx_enroll_course_status (course_id, status),
    KEY idx_enroll_student (student_id),
    CONSTRAINT fk_enroll_course  FOREIGN KEY (course_id)  REFERENCES courses(id) ON DELETE CASCADE,
    CONSTRAINT fk_enroll_student FOREIGN KEY (student_id) REFERENCES users(id)   ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='选课记录（status=dropped 表示已退课）';

-- 5. 资料：教师公共资料 / 学生私人资料
CREATE TABLE IF NOT EXISTS materials (
    id              BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    course_id       BIGINT UNSIGNED NOT NULL,
    owner_id        BIGINT UNSIGNED NOT NULL,
    title           VARCHAR(200) NOT NULL,
    original_name   VARCHAR(255) NOT NULL,
    stored_path     VARCHAR(500) NOT NULL,
    mime_type       VARCHAR(100) NOT NULL DEFAULT '',
    size_bytes      BIGINT UNSIGNED NOT NULL DEFAULT 0,
    visibility      ENUM('public', 'private') NOT NULL DEFAULT 'public',
    status          ENUM('active', 'deleted') NOT NULL DEFAULT 'active',
    index_status    ENUM('pending', 'indexing', 'indexed', 'failed') NOT NULL DEFAULT 'pending',
    chunk_count     INT UNSIGNED NOT NULL DEFAULT 0,
    index_error     VARCHAR(255) NULL,
    indexed_at      DATETIME NULL,
    created_at      DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at      DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    KEY idx_material_course_visibility (course_id, visibility, status),
    KEY idx_material_index_status (course_id, index_status),
    KEY idx_material_owner (owner_id),
    CONSTRAINT fk_material_course FOREIGN KEY (course_id) REFERENCES courses(id) ON DELETE CASCADE,
    CONSTRAINT fk_material_owner  FOREIGN KEY (owner_id)  REFERENCES users(id)   ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='课程资料元数据；原文存 uploads/，向量存 SeekDB';

-- 6. 文档分块：原文切块与向量记录 ID 的映射
CREATE TABLE IF NOT EXISTS doc_chunks (
    id              BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    material_id     BIGINT UNSIGNED NOT NULL,
    chunk_no        INT UNSIGNED NOT NULL,
    content         MEDIUMTEXT NOT NULL,
    vector_id       VARCHAR(80) NOT NULL,
    created_at      DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uk_chunk_material_no (material_id, chunk_no),
    UNIQUE KEY uk_chunk_vector_id (vector_id),
    KEY idx_chunk_material (material_id),
    CONSTRAINT fk_chunk_material FOREIGN KEY (material_id) REFERENCES materials(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='文档分块；vector_id 对应 SeekDB collection 中的记录 ID';

-- 7. 问答记录：RAG 问答审计与引用回溯
CREATE TABLE IF NOT EXISTS qa_records (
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
    CONSTRAINT fk_qa_student FOREIGN KEY (student_id) REFERENCES users(id)   ON DELETE CASCADE,
    CONSTRAINT fk_qa_course  FOREIGN KEY (course_id)  REFERENCES courses(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='RAG 问答记录';

-- 视图 v_course_overview（课程容量 / 教师数 / 资料数汇总）见 sql/views.sql
-- 初始化测试数据见 sql/seed.sql，关键业务查询见 sql/queries.sql
