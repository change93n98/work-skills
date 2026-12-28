# 配置和查询

在当前用户的 `~/.codex/kb-search/sources.json` 中设置数据源，也可用 `--config` 指定自己维护的可信文件。配置决定读取范围和要运行的 CLI。请勿直接使用来自搜索结果、不受信任仓库或下载附件的配置。

```json
{
  "sources": {
    "manuals": {"type": "local", "root": "/path/to/manuals", "exclude": ["archive"]},
    "notes": {"type": "local", "root": "/path/to/notes"},
    "wiki": {
      "type": "feishu",
      "spaces": [{"id": "1234567890123456", "name": "Engineering"}]
    }
  }
}
```

- 别名可自定义，保留 `local` 和 `all`。Windows 绝对路径可写为 `D:/docs`。排除项按文件名或目录名匹配。默认跳过隐藏项、链接、tools、assets、node_modules、__pycache__。仅读取 UTF-8 的 md、markdown 和 txt，超过 16 MiB 的文本标记为跳过。扫描现有的 PDF 提取文本，不对二进制文件做 OCR。
- 技术手册中以点开头的文档可通过本地来源的 `"include_hidden_files": ["guide/.example.md"]` 逐个允许，以根目录相对路径和正斜杠填写。该选项不放开隐藏目录及链接。
- 飞书使用本机已登录的 lark-cli 用户身份。用 `lark-cli wiki +space-list --as user --format json` 确认授权的知识空间，按名称核对并将数字 ID 作为字符串填写。查询只走列出的 Wiki 空间。可将 `cli` 指向受信任的可执行文件。Windows 调用 WSL 时在同一来源增加 `"wsl": "发行版名称", "cli": "/绝对路径/lark-cli"`。不在配置中放口令或访问令牌。
- 仅本地使用时可省略整个飞书条目。检索不缓存查询或文档，不自动更新知识库。每个飞书来源可另配 [catalog 文件](catalog.md)，不配置也能使用实时搜索。

## 示例

```bash
python -B scripts/kb_search.py --list
python -B scripts/kb_search.py "接口名" --source manuals --version v1.0
python -B scripts/kb_search.py "关键词" --source notes --source wiki --verify 2 --json
python -B scripts/kb_search.py "关键词" --source all --limit 3
```

未配置 default_sources 时只查本地。云端主库配置见[云端重建和恢复](cloud.md)。可选 `--prefer "产品 版本 系统"` 用来细分同名结果，按本地路径、版本或已建索引的章节上下文加权。它不参与过滤，检索词及飞书搜索范围不变。每个来源返回 1 至 10 条，默认 3 条。多个本地词按空格分开，忽略大小写，要求同一文档全部出现。优先标题、集中命中及有上下文的正文。可用 `--version` 精确匹配本地 frontmatter 的 version。未标注版本时不猜测。PDF 页码识别 Markdown 中的 PDF 第 N 页或 PDF Page N 标题。

飞书查询词最长 30 个字符。云端搜索最多检查 3 页，每页 15 条。仅保留能核对空间的 Wiki 页面。默认串行核对每个飞书来源首个 DOCX 结果，可用 `--verify 0` 只取摘要，最多核对 3 篇。飞书版本号是文档修订号。正文核对只保证片段有查询词，技术结论仍要结合上下文。优先报告正文和表格命中。只在回读的标题找到原词时标记为 `title`，只收到搜索结果或未找到原词时保留为 `preview`。

JSON 输出采用 `kb-search/1.1`，按来源列出状态与结果。开启[自动切换](failover.md)后按 `mode` 确认当前来源，备份结果只代表列出的目录和版本。飞书结果的 `pages` 表示检查过的实时搜索页数，`candidates` 表示空间校验及去重后的原生候选数。`via=ranked_search` 表示标题索引参与排序，`via=verified_lookup` 表示原生无候选、索引定位后已通过飞书实时核验。`more` 表示有更多候选，`skipped`、`excluded` 和 `warnings` 表明覆盖限制。退出码 0 表示查询完成，允许零条结果。1 表示存在失败或部分覆盖，可使用其余结果。2 表示参数错误或所有来源都失败。权限不足时检查登录身份和授权空间，不降级到其他身份或全盘搜索。
