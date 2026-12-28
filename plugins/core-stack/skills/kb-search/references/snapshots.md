# 增量快照、恢复版本与回滚

如需在飞书不可用时恢复，请先按[独立备份说明](vault.md)配置另一个存储位置，验证密钥和版本完整性。

索引服务于在线检索。快照用于在新目录恢复某个历史时点。选择旧快照不撤销在线编辑，也不将线上检索指向旧正文。

## 开通范围

使用已获授权的飞书用户身份。只给明确授权的来源增加 snapshots 配置。恢复区应与业务目录在同一私有、关闭外部分享的空间内，独立放在所有 roots 目录之外。恢复区读者的权限应与对应源数据相符，尤其要检查页面级限制。不要把装有不同可见范围的资料任意合并。首次启用前检查恢复区和有权读取的内容。

为新的知识库准备一个独立的 Wiki DOCX 作为管理页，普通段落中只写一次“恢复指针　未初始化”（不含引号）。先建好来源的云端索引。使用已核实的管理页 URL 和空间 ID，在对应的飞书来源对象下添加以下配置。已有来源不要重新初始化。

```json
{
  "snapshots": {
    "url": "https://example.feishu.cn/wiki/BackupControl",
    "space_id": "123456789",
    "enabled": true
  }
}
```

在本技能目录执行 `python -I -B scripts/kb_snapshot.py --source wiki init`。基线发布成功后，记录第 1 版完整摘要为 snapshots.base_sha256，供所有设备核验。不要更改既有链的根目录集合、原始恢复清单或管理页。需要更换时保留旧配置并另建基线。只读恢复客户端可设 enabled=false。配置或工作区不满足要求时停止发布。

## 日常工作

- 已接入的 RSI 收尾检查、直接重建单页索引和同步发布器会调用同一套增量逻辑。只对授权树中的新文档、修订、附件或显式退役事件记录增量。索引写入与待备份记录在同一 SQLite 事务内。每轮合并同一页的待处理修订，期间的中间编辑可能被合并。索引就绪后才尝试发布。云端失败不撤销成功的索引事务。
- 每个版本保留上一版本摘要、时间、页面修订、变化范围、对象摘要和状态校验值。相同内容的媒体复用；文档内媒体随修订重新读取并校验。备份分卷上传后必须回读校验。只有发布成功后才推进控制页指针。并发指针变化会阻止覆盖，重试前重新读取。自动更新不会把人工固定的恢复点改成最新。
- 支持飞书 DOCX、可读取的图片及附件与独立文件节点。批量导入、目录调整、权限变更或久未运行后用 reconcile 核对全树。目录搜索每次只检查有限的近期编辑，不是常驻监控。全量对账列出远端未见页面，不能以列表缺失为由自动删除。经核实的删除通知只影响之后的当前视图。历史数据和早期原始包仍保留。
- 出现权限错误、疑似凭据、修订漂移、对象损坏或超出容量时先查看 pending。恢复权限或更正问题后重试。不要清空待处理数据库、覆盖管理页或手工修改版本分卷。单条版本压缩包上限 14 MiB，文件按块处理。当前版本链上限 2,048 个版本，接近上限时应另建基线。校验依赖可信的初始配置和恢复区权限，摘要不替代访问控制或离线备份。

## 操作示例

将 wiki 换成配置里的主来源名，只有显式请求时才切换默认版本或执行会发布变更的对账、初始化和补写。默认状态跟随最新。

```bash
python -I -B scripts/kb_snapshot.py --source wiki list
python -I -B scripts/kb_snapshot.py --source wiki pending
python -I -B scripts/kb_snapshot.py --source wiki retry
python -I -B scripts/kb_snapshot.py --source wiki reconcile
python -I -B scripts/kb_snapshot.py --source wiki select 2
python -I -B scripts/kb_snapshot.py --source wiki select latest
python -I -B scripts/kb_restore.py --source wiki --output ./restored
python -I -B scripts/kb_restore.py --source wiki --version 2 --output ./review-v2
python -I -B scripts/kb_restore.py --source wiki --base-only --output ./source-only
```

带 --version 的单次恢复不改变指针。可传完整摘要、序号或 latest。默认恢复会校验完整链和被选版本所需资源，在临时目录完成逐文件校验，最后提升到一个原先不存在的目录。

- 原始档案保留原路径，代表初始快照。
- wiki-current/index.md 是所选版本的页面目录。每个节点都有 page.json，含来源、原层级和附件相对路径。document.xml 保存飞书回读的规范正文，reading.md 是方便阅读的文本副本，不承担完整样式还原。
- wiki-current/inventory.json 用于按页面 URL 定位当前修订、附件和摘要。恢复是生成离线副本，不会重新发布线上权限、评论和修订历史。