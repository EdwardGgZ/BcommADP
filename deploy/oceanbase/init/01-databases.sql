-- 本地 OceanBase 初始化：SDK 运行态库与平台管理端库分开维护。
-- SDK 运行态/管理态表由 02-bocomagent-baseline.sql 预建（compose 首次
-- 初始化数据卷时挂载执行），进程启动只校验不建表；平台 platform_* 表由平台
-- products/store.py 幂等建表。
CREATE DATABASE IF NOT EXISTS bocomagent DEFAULT CHARACTER SET utf8mb4;
CREATE DATABASE IF NOT EXISTS bocomadp DEFAULT CHARACTER SET utf8mb4;
