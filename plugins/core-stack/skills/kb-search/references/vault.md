# 独立加密备份与断网恢复 V0.9

本功能可选。已经开通的 Wiki 快照通过本机副本独立恢复。未配置的来源不写备份。异地云盘不属于默认目的地。程序不会将备份、密钥或恢复内容发送到其他存储服务。

## 数据与依赖

- 需要 Python 3.10+ 和 cryptography。隔离模式可使用本机受控的 `~/.codex/kb-vault/vendor` 依赖目录。只有拉取源快照时需要上游授权和 lark-cli，离线恢复只需备份目录、独立密钥和工具。
- 初次启用需选定新的专用目录和独立密钥路径，二者不能嵌套。先执行 init 一次，再配置已有快照来源的 vault 字段。配置、密钥、数据、输出都留在代码仓库之外。切勿把密钥正文发到对话、日志或在线知识库。
- 备份按内容摘要去重。对象、版本清单与指针用 AES-256-GCM 认证加密，记录绑定仓库随机标识与文件名，每次写入独立随机 nonce。目录仍可看到密文长度、对象摘要、版本序号等元数据。备份与密钥都需限制访问，另行妥善保管密钥。只有数据，没有密钥时无法解密。恢复目录是可直接阅读的明文。
- 备份包括已确认的快照链、附件分块和固定的初始原始包。未提交到源快照的编辑、飞书权限、评论和其他未归档内容不在恢复范围内。初始包中的脱敏值不变。相同物理盘上的副本不能防御整盘损坏。

## 配置与同步

在本技能目录执行，修改示例路径并替换来源别名。按用户明确授权设置。多客户端共用同一本地目录时，各自配置可访问的等效绝对路径。没有配置则不自动初始化。

```bash
python -I -B scripts/kb_vault.py --vault /backup/knowledge --key-file /private/recovery.key init
```

在已配置的 Wiki 来源对象中增加以下字段。

```json
"vault": {"enabled": true, "path": "/backup/knowledge", "keyfile": "/private/recovery.key"}
```

```bash
python -I -B scripts/kb_vault.py --source wiki sync
python -I -B scripts/kb_vault.py --source wiki list
python -I -B scripts/kb_vault.py --source wiki verify
```

在资料产生新快照后，既有 RSI 收尾、直接更新索引和已接入的发布流程会检查本机副本。已有版本顺序追平，已存对象校验复用。短时间内无变化时可跳过远端检查；有新版本通知时立即尝试。中断保留上次版本，后续在线任务可重试。也可显式运行 sync。没有后台常驻监控，飞书不可用期间不会获得新的源版本。若上游版本倒退、内容分叉、基线更换或本地密文损坏，应停止更新并核对，不会强制覆盖。进程异常终止后如果 writer.lock 仍存在，先确认所有终端都没有在写，再将这个空锁目录改名留档。

## 独立于飞书的恢复

以下操作不读取飞书配置。版本可用序号或完整摘要指定。select 固定本机恢复点，新的版本仍然追加。select latest 恢复跟随最新。单次 restore --version 不改变指针。

```bash
python -I -B scripts/kb_vault.py --vault /backup/knowledge --key-file /private/recovery.key list
python -I -B scripts/kb_vault.py --vault /backup/knowledge --key-file /private/recovery.key select 2
python -I -B scripts/kb_vault.py --vault /backup/knowledge --key-file /private/recovery.key select latest
python -I -B scripts/kb_vault.py --vault /backup/knowledge --key-file /private/recovery.key restore --output ./new-copy
python -I -B scripts/kb_vault.py rebuild --root ./new-copy
python -I -B scripts/kb_search.py --offline ./new-copy --no-review "query"
```

恢复前检查版本链和所需文件，恢复期间校验原始包成员、页面 XML 及其附件。在临时目录中生成原始文件、wiki-current 和离线索引后再整体移入新目录。拒绝覆盖既有目录。若最新清单损坏，可用 --version 指定完整可靠的早期版本；若 current 指针本身损坏，可配合 --rescue 和已知的版本序号或摘要，仅在新目录恢复经验证的前缀。该模式不会改写指针或忽略内容校验。

离线检索依据本机已恢复版本，用 --collection 指定单个目录别名。不会调用在线搜索，也不检查实时权限。结果需明确注明快照边界。若用户要求离线复盘，仅在授权任务下传 --review-task 并设置 KB_REVIEW_OFFLINE=1，避免收尾触发最近编辑检查。