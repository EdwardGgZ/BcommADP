-- 本地 OceanBase 初始化：SDK 运行态库与平台管理端库分开维护。
-- SDK 运行态表（sessions/messages/…）与平台 platform_* 表由各自服务启动时自动建表。
CREATE DATABASE IF NOT EXISTS bocomagent DEFAULT CHARACTER SET utf8mb4;
CREATE DATABASE IF NOT EXISTS bocomadp DEFAULT CHARACTER SET utf8mb4;
