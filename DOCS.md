# Luxe SGCC Electricity — 迁移预览版

本版本只用于现有 SGCC SQLite 修复版的迁移验收。安装前确认 GitHub prerelease 已发布、GHCR 镜像可匿名拉取；不要使用开发分支。旧版须保持安装状态，切换期间不能同时运行两个生产写入者。

1. 在 HA 中安装新版但保持停止，关闭开机自启。不要卸载旧版。
2. 停止旧版后，在本地制作含旧版私有数据的 Supervisor 备份。通过受支持的本地访问方式取得旧版 options.json、sgcc_cache.json。切勿将文件上传 GitHub 或聊天。
3. 使用 Python 3.11+ 的 tools/luxe_migration.py prepare 制作私密迁移包（配置、缓存、SQLite 一致性备份、manifest），保留原始数据库 /config/sgcc/sgcc_usage.db。工具命令详见 docs/luxe-migration-helper.md。迁移包权限为 0700/0600。
4. 将迁移包放入新版 app_config 目录中的 migration 子目录（容器内只读 /migration_input/migration）。HA OS 的实际路径以 Supervisor 返回的新版完整 ID 为准，不能猜测。通过 Supervisor 正式配置接口导入旧 options，新增 MIGRATION_MODE=verify；不要直接覆盖 Supervisor 管理的 options.json。
5. 确认旧版停止后，启动新版。它比较备份和现有数据库逻辑内容，检查选项及校验和，导入缓存至私有 /data，随后仅恢复 HA 实体，不构造采集器。失败则退出，不访问国网。
6. 验收双账户、原实体 ID、历史数据库和 HA 重启恢复时间。验证通过后停止新版，将 MIGRATION_MODE 改为 active，再启动。观察首次正常计划采集、历史记录、缓存及日志；正式通过后开启自启。
7. 迁移包包含敏感配置，严禁放在 /config/www 或其他公开目录。完成验证并切换 active 后，将迁移包移至安全离线备份位置；不要删除原始备份。实际 HA OS 目录访问、备份提取及 options 导入仍需部署阶段验证，当前不要照本说明直接切换。

回滚：先停止新版并保留日志及当前 DB，再启动未卸载的旧版。不要未经核实覆盖生产 SQLite 数据库或删除新采集的历史记录。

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