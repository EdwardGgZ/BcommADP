-- 本地 OceanBase 初始化：SDK 运行态库与平台管理端库分开维护。
-- SDK 运行态/管理态表由 02-bocomagent-baseline.sql 预建，平台 platform_* 表由
-- 03-bocomadp-platform.sql 预建（compose 首次初始化数据卷时挂载执行）；
-- 进程启动只校验表是否存在，不做运行时建表/改表。
CREATE DATABASE IF NOT EXISTS bocomagent DEFAULT CHARACTER SET utf8mb4;
CREATE DATABASE IF NOT EXISTS bocomadp DEFAULT CHARACTER SET utf8mb4;
