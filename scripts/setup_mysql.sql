-- 以管理员身份执行一次：sudo mysql < scripts/setup_mysql.sql
-- 执行前先把下面的 change-me 改成你自己的数据库密码，并同步写入 .env 的 DB_PASSWORD
CREATE DATABASE IF NOT EXISTS course_kb
    CHARACTER SET utf8mb4
    COLLATE utf8mb4_unicode_ci;

CREATE USER IF NOT EXISTS 'course_app'@'localhost' IDENTIFIED BY 'change-me';
CREATE USER IF NOT EXISTS 'course_app'@'127.0.0.1' IDENTIFIED BY 'change-me';

ALTER USER 'course_app'@'localhost' IDENTIFIED BY 'change-me';
ALTER USER 'course_app'@'127.0.0.1' IDENTIFIED BY 'change-me';

GRANT ALL PRIVILEGES ON course_kb.* TO 'course_app'@'localhost';
GRANT ALL PRIVILEGES ON course_kb.* TO 'course_app'@'127.0.0.1';

FLUSH PRIVILEGES;
