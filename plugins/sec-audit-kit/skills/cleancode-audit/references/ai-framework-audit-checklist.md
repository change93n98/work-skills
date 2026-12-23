# AI 框架白盒审计检查清单与查重标准

适用于开源 LLM 推理引擎、分布式训练框架、多模态服务、Agent 运行时及网关代理项目。所有检查项均聚焦**防御性代码根因定位**。

## 1. 高频危险面（Source → Missing Check → Sink）

| 风险类别 | 常见外部入口 (Source) | 典型缺失校验 | 典型汇聚点 (Sink) |
|---|---|---|---|
| **路径穿越 / 任意文件覆写** | HTTP 请求体路径字段、上传文件名、日志/Profile/导出路径参数 | 未做 `realpath` 归一化与允许根目录白名单前缀校验；允许 `..` 或绝对路径 | `open(..., "w")`, `os.makedirs`, `shutil.copy`, `tarfile.extractall`, `zipfile.extractall` |
| **不安全反序列化** | RPC/ZeroMQ/HTTP 接收的二进制载荷、模型权重/checkpoint/缓存加载接口 | 直接反序列化不可信字节流或未设置 `weights_only=True` / `allow_pickle=False` | `pickle.loads`, `cloudpickle.loads`, `dill.loads`, `torch.load`, `numpy.load`, `yaml.load` (非 `SafeLoader`) |
| **鉴权绕过与管控面暴露** | Proxy / Router / Admin / Worker 管理接口（节点注册、配置热更新、权重重载） | 仅保护推理路由、遗漏管理子路由；密钥参数类型混淆（单字符串被按字符迭代或 `in` 子串匹配） | 路由中间件、API Key 校验函数、控制面 Handler |
| **SSRF（服务端请求伪造）** | 多模态 URL（图像/视频/音频链接）、远程模型/数据集拉取、代理节点健康检查 | 未限制协议（`file://` / `gopher://`）或未阻断回环/内网/云元数据 IP（`127.0.0.0/8`, `169.254.169.254`, RFC1918） | `requests.get`, `httpx`, `aiohttp`, `urllib.request.urlopen` |
| **命令/代码注入** | 动态插件名、自定义算子/模板名、Jinja 聊天模板、CLI 透传参数 | 字符串拼接执行 Shell 或未限制可导入模块白名单 | `subprocess.*(..., shell=True)`, `os.system`, `eval`, `exec`, `importlib.import_module`, 未沙箱化 Jinja2 |

## 2. 排除误报（快速降噪规则）

满足以下任一条件通常降级或排除：
- 仅存在于 `tests/`、`benchmarks/`、`examples/`、`scripts/dev/` 等非生产分发代码；
- 参数仅来自本地 CLI 启动参数且无远程网络入口（除非存在明显的权限提升边界）；
- 已有明确根目录白名单校验（`os.path.commonpath([base, target]) == base`）或受限反序列化器；
- 上游官方文档已明确声明该端口仅限可信内网且无额外默认暴露面（可归为 P2 防御纵深，不作为 P0 申报）。

## 3. Git Tag 影响版本精确回溯步骤

```bash
# 1. 找到引入危险代码行或函数的 commit
git log -S "<key_symbol_or_function>" --oneline -- <relative/path.py>

# 2. 列出包含引入 commit 的所有发布 tag（按版本排序）
git tag --contains <introducing_commit> --sort=v:refname | head -n 5
git tag --contains <introducing_commit> --sort=v:refname | tail -n 5

# 3. 检查最新 main / 最新 tag 是否仍然存在缺陷
git show HEAD:<relative/path.py> | nl -ba | sed -n '<start>,<end>p'
```

记录格式：`受影响版本：vX.Y.Z 至 vA.B.C（截至 commit <short-sha>，main 分支仍受影响 / 已于 commit <fix-sha> 修复）`。

## 4. 三源公开库查重规范

每条拟报漏洞必须完成并记录 3 项检索证据：
1. **GitHub Advisories / Issues / PRs**：按仓库名 + 函数名/路由名/漏洞类型检索，确认是否已有 GHSA 或待合并安全 PR。
2. **NVD / CVE**：按产品名 + 漏洞类型/模块名检索，核对受影响版本与根因是否一致（同一框架的不同模块/不同根因不算重复）。
3. **CNNVD**：按产品名 + 模块关键字检索，确认未被他人抢先收录。

## 5. 候选漏洞记录最小模板

```markdown
### [CAND-01] <Framework> <Module> <Vulnerability Type>
- **级别**: P0 / P1 / P2
- **影响版本**: vX.Y.Z – vA.B.C (HEAD `<short-sha>`)
- **入口与汇聚点**: `<entry_file>:<line>` -> `<sink_file>:<line>`
- **触发前提**: 默认配置 / 需开启 `<flag>` / 无需鉴权
- **查重结论**: Net-New（已核验 GHSA / NVD / CNNVD，检索日期 YYYY-MM-DD）
- **防御修复建议**: <最小修复思路，如 realpath + commonpath 白名单校验>
```
