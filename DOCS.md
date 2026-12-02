# Luxe SGCC Electricity — v1.0.0

## 已使用 preview.1 的用户：原地升级

1. 保持同一应用仓库和 Slug；不要卸载预览版或旧版。
2. 在升级前进行本地加密备份，包含当前应用私有数据（options.json、sgcc_cache.json、luxe_migration_verified.json）及当前 SQLite 数据库。备份 SQLite 时使用一致性备份方式；不要使用早期迁移备份覆盖已更新的生产数据库。
3. 确认旧 SGCC 应用已停止且关闭自启。通过 HA 应用商店升级至 v1.0.0，保留 MIGRATION_MODE=active、原配置、缓存、迁移标记、数据库以及现有启动策略。
4. 核实新版启动日志、双账户实体、数据库完整性和下一次正常计划采集。不要额外触发国网登录。升级后不需要重新迁移，也不应切回 verify；原迁移快照与当前数据库已不同。
5. 如升级失败，先停止新版，保留现场与当前数据库，使用升级前备份及对应 preview.1 镜像进行回滚。未经核实不要恢复旧数据库或启动旧版 SGCC 采集器。

## 其他现有 SQLite 安装：初次迁移

此版本只支持现有兼容 SQLite 安装的迁移，不支持无迁移包的新安装或 MySQL。默认 verify、手动启动、Watchdog 关闭；通过实际验收后再启用 active 和自启。

1. 安装新版但保持停止，保留旧应用；停止旧版并关闭自启后，创建包含其私有数据的 Supervisor 本地备份。
2. 在本地读取旧 options.json、sgcc_cache.json，通过 tools/luxe_migration.py prepare 生成私密迁移包，使用 SQLite backup API 备份 /config/sgcc/sgcc_usage.db。保留原始数据库。详见 docs/luxe-migration-helper.md。
3. 通过 Supervisor 配置接口导入旧 options，新增 MIGRATION_MODE=verify，保留原值；不要直接覆盖 Supervisor 管理的 options.json。
4. 将迁移包放入新版 app_config 的 migration 子目录（容器内 /migration_input/migration），或经宿主机确认后的新版私有 /data/migration。实际路径以 Supervisor 和 Docker 挂载信息为准，不要猜测。保持 0700/0600 权限。
5. 启动 verify 模式，通过数据库逻辑内容、配置及缓存校验后，只恢复本地实体，禁止采集。验收实体与历史数据及 HA 重启恢复。
6. 停止新版，切换 active 后启动；验收下一次计划采集、缓存、SQLite 与 HA 实体一致性。通过后开启自启。
7. 完成验收后可将迁移包移到安全离线备份位置。保留迁移标记、当前缓存、配置和数据库；不要删除唯一备份。迁移包含敏感配置，不得放入 /config/www 或上传 GitHub。

回滚：先停止新版，确认不会有两个生产写入者；保留当前 DB，不要未经诊断恢复旧快照。

---

## Upstream documentation (reference only)

# Home Assistant sgcc electricity new Add-on 配置和启动

## 配置和启动
### 1. 配置
- 安装完成后，点击 "CONFIGURATION" 或 "配置" 标签
- 根据需要修改配置参数
![配置Add-on](https://raw.githubusercontent.com/ARC-MX/sgcc_electricity_new/refs/heads/master/ha_addons_doc/img/configuration.png)
- 点击显示未使用的可选配置选项按钮，可以配置ignore_user_id等可选参数
![显示未使用的可选配置选项](https://raw.githubusercontent.com/ARC-MX/sgcc_electricity_new/refs/heads/master/ha_addons_doc/img/show-unused-options.png)  
![配置ignore_user_id](https://raw.githubusercontent.com/ARC-MX/sgcc_electricity_new/refs/heads/master/ha_addons_doc/img/configuration-ignore_user_id.png)

- 点击 "SAVE" 或 "保存" 保存配置

### 2. 启动
- 点击 "Info" 或 "信息" 标签页
- 点击 "START" 或 "启动" 启动 Add-on
![启动Add-on](https://raw.githubusercontent.com/ARC-MX/sgcc_electricity_new/refs/heads/master/ha_addons_doc/img/start-addon.png)

- 启动后，点击 "日志" 标签页，可以看到Add-on的运行状态
![Add-on运行状态](https://raw.githubusercontent.com/ARC-MX/sgcc_electricity_new/refs/heads/master/ha_addons_doc/img/addon-running-status.png)

## 常见问题
- 如果无法找到新添加的 Add-on，请尝试刷新页面
- 如果安装失败，检查存储库地址是否正确
- 遇到问题可以查看 "日志" 标签页的日志信息