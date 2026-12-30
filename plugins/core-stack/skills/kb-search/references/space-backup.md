# 整库备份与独立恢复

## 关联阅读与快捷入口

已开启整库备份时，用 `--related 5` 取得目标文档中最多 5 条库内引用。正文链接和文档引用按地址去重，忽略自动子页目录、自引、其他空间、越界版本和未匹配页面。只有当前查询和目录快照的来源页修订吻合才返回提示。在线查询再核对被引用节点的可见性与归属，目标修订仅表示索引中的版本。离线结果限定在选定的恢复点。请回读目标正文后再使用结论。

同空间的文档快捷入口保留自己的标题和位置，正文只保存原页。恢复后快捷入口跳转本地原文。目标须由授权目录独立发现，空间、文档对象和原页必须一致。跨空间、缺失目标与嵌套快捷入口会阻止发布不完整的新版本。旧版读取器可继续读取原页，完整恢复快捷入口需使用新版。

适合要保留整个已授权 Wiki 空间的用户。一个主来源可指定一个空间，按空间 ID 和站点绑定。根节点自动发现，无须为每个分类配置路径。旧的分目录备份有独立的历史和恢复选择，不改写它的根和密钥。

## 首次配置

确认当前用户可以读取需要保存的资料，并选用访问受控的本机目录。需要 Python 3.10+、cryptography 和已获授权的飞书 CLI。本机配置、备份仓库、恢复密钥与恢复文件均放在代码仓库之外。禁止把密钥存进备份仓库、版本控制或聊天。

在已经配置 `spaces` 与可写 `catalog` 的飞书来源内增加以下对象。`site` 使用实际站点的 Wiki 前缀。`alias` 可省略，若设置则需和现有来源、目录别名区分。

```json
"space_backup": {
  "enabled": true,
  "alias": "library",
  "space_id": "123",
  "site": "https://example.feishu.cn/wiki/",
  "path": "/private-data/wiki-space",
  "keyfile": "/separate-private-key/location.key",
  "workers": 3,
  "reconcile_seconds": 21600
}
```

在本技能目录执行下列命令，`wiki` 代表配置中的主来源名。只对明确授权的新位置运行一次 init。已有仓库直接绑定并检查版本，不重新初始化。

```text
python -I -B scripts/kb_space.py --source wiki init
python -I -B scripts/kb_space.py --source wiki sync --full
python -I -B scripts/kb_space.py --source wiki check
python -I -B scripts/kb_space.py --source wiki list
```

## 变化、重试与自动任务

- 已接入的任务收尾、目录增量更新和 Learn 归档使用同一来源。索引变化与待备份事件在一次事务中提交。确认目标版本后才消费对应事件。突发重试或新事件到达不会被旧任务清空。有未决项时检查 `space_backup.status` 和队列。
- 默认定期检查全树。用 `sync --full` 主动核对，`--audit-embeds` 增加独立嵌入对象检查。未发现变化时不创建新版本。文档修订、标题或父目录发生变化时重新核实。发现未列出的原页面、权限问题、来源不一致、未知类型或资源缺失时，保留上一完整版本并排查。只有明确的已验证退役事件能改变当前可见集合，历史版本仍在。
- `scheduled` 适合由本机定时器运行，执行全树核对、嵌入检查和断网索引预热。结果写入索引旁的 `space-watch-*.json`，不记录正文。Windows 可先运行 `./scripts/install_space_watch.ps1 -Source wiki` 查看计划，经授权加 `-Execute` 后注册当前用户的低权限定时任务。任务默认每 6 小时执行，要求电脑有电且用户已登录。须使用长期可信的安装目录。其他系统可以用本地定时器调用同一命令，无需云端调度。
- 双端共用同一备份目录时，仅选一端运行定时器。并发写入会排队或重试。断网触发逻辑、权限失败和回切条件见[自动切换](failover.md)。只在本机认证通过的空间内检索。当前版本的备份别名只适用于本文指定的空间，未包含其他空间。

## 恢复与选择版本

```text
python -I -B scripts/kb_space.py --source wiki select 1
python -I -B scripts/kb_space.py --source wiki select latest
python -I -B scripts/kb_space.py --vault /private-data/wiki-space --keyfile /separate-private-key/location.key restore --out /private-restore/new
python -I -B scripts/kb_search.py "检索词" --offline /private-restore/new --no-review
```

- `select` 只决定默认读取的备份，不改变线上内容或最新同步位置。`restore --version 编号` 可单独恢复旧版本。目标必须是新的空路径，不能位于备份仓库内。恢复使用本机工具、备份仓库和独立密钥，不需要登录或旧目录。可选 `--originals` 仅适用于同时保存了兼容的已固定原始资料清单和全部分包的空间。
- 在恢复目录打开 `wiki-current/index.html`。页面目录保留原始 XML、阅读副本、资源映射和本机 HTML。索引从正文重建。附件按内容去重。内嵌表格以 XLSX 保存，画板保留原生节点、图内素材和预览。可检索的是文档文本，图片、PDF 或表格内的所有数据不会自动成为可检索正文。
- 支持原生 Docx 与独立文件节点。链接不是自动抓取指令。只恢复所选快照中的内容，不承诺还原飞书权限、协作者、评论线程、历史操作、平台特有交互或精确视觉排版。常规同步将最近修订合并为恢复点，不保留每次按键。加密仓库与密钥都在同一设备时，无法抵御整机丢失。恢复后的文件是明文，须妥善保管。
