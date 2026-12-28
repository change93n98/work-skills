# 飞书作为主知识库

每个来源选择一组有权限的 Wiki 空间和不重叠的目录根。适用于任意用户维护的手册、笔记和技术文档。检索者不需要保留 Markdown 树、历史迁移回执或旧索引。仅保留工具、个人来源配置、飞书用户授权和可重建的本机 SQLite 提示索引。离线或授权失效时报告不可用，不自动转读旧目录。

## 从空目录启动

在 `~/.codex/kb-search/sources.json` 中填写以下类型的配置。可从个人配置备份中恢复它。示例值须替换。不要在配置中存放口令或令牌。

```json
{
  "default_sources": ["wiki"],
  "sources": {
    "wiki": {
      "type": "feishu",
      "spaces": [{"id": "123456789", "name": "Engineering"}],
      "catalog": "/absolute/path/wiki.sqlite",
      "roots": {"guides":"https://example.feishu.cn/wiki/ExampleGuide"},
      "recovery": {"url":"https://example.feishu.cn/wiki/ExampleSnapshot","sha256":"<trusted digest>"}
    }
  }
}
```

- `roots` 的键是检索别名，不能与其他来源重名。直接指定飞书来源时，使用已授权空间的实时搜索。指定目录别名时先按索引的目录归属限定范围。`all` 不重复查询目录别名。
- `recovery` 是可选的、经用户认可的恢复清单，包含原文到云端页面的对应关系及原文版本。只有来源和目录配置一致才会加载。缺少映射时仍可从实时文档构建标题和符号索引。清单中版本代表原始资料版本，页面修订号另列。
- `cli`、Windows 下的 `wsl` 和飞书身份要求见[来源配置](sources.md)。登录后可执行下列命令。将 wiki 换为配置中的主来源别名。

```bash
python -I -B scripts/kb_cloud.py --source wiki --workers 2
python -I -B scripts/kb_search.py --list
python -I -B scripts/kb_search.py "topic" --source guides --limit 3
```

重建时逐级列出 Wiki 子节点，再逐篇读取原始文档。仅对 DOCX 建立目录、标题、上下文和标识符匹配摘要。遇到跨域节点、重复根、无权访问、临时错误或中途失败不会替换已有索引。正常任务收尾按近期编辑更新索引，大范围调整目录、授权和删除页面后应重新构建。目录过滤依赖最新索引；引用结论前始终核对当前云端证据。

## 从可信恢复清单还原

```bash
python -I -B scripts/kb_restore.py --source wiki --output /absolute/new-directory
```

恢复工具仅接受已固定摘要的 `wiki-recovery/1` 清单。恢复页的 `recovery-manifest.zip` 包含 `inventory.json`。其中 roots 对应授权目录，items 记录相对路径、SHA-256、字节数和类型，packages 引用同空间的附件、子文件分卷或原始文件节点，sections 记录文档和版本对应关系。分卷按摘要检查，内容只写入新目录，不运行归档中的任何文件。若中断，可用相同参数重试，已有的有效分卷会被复用。

配置了 snapshots 时恢复命令默认读取选中的版本。仅恢复原始文件请显式加 `--base-only`。增量、当前页和回滚见[快照操作](snapshots.md)。

原始文件包恢复的是封存时点的资料。它与飞书实时编辑、索引增量更新各自独立。更新正式内容后如需保留新的离线恢复点，需建立新快照并核对摘要。恢复工具不会写入飞书或覆盖原始目录。
