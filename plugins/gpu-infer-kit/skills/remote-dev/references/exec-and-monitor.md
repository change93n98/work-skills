# 执行任务与盯进度：命令集

配合 SKILL.md 第 5–7 节使用。外层 SSH 在**发起机器**运行；Docker 在**执行节点宿主机**运行；
`docker exec` 的任务和读取命令在该节点的**容器内**运行。
`<别名>` 从发起机器的 `~/.ssh/config`（含 `Include`）现取，始终指执行节点。
跨节点派发的路由与身份确认见 `node-dispatch.md`，不要抄某个具体节点或改在发起节点检查同名容器。

需要 Python、conda 或工具链环境的命令，沿用 SKILL.md 第 5 节：首选 `bash -ic`，
复杂命令用 `docker exec -i ... bash -ic "source /dev/stdin"` 配合带引号的 heredoc。
让 `.bashrc` 完成初始化，已生效时不再补 `source .../conda.sh` 或 `conda activate ...`。
`ps`、`cat`、`tail` 等不依赖 shell 初始化的只读命令可以继续直接 `docker exec`。

## 一、先找到"任务是什么"

用户说"有个任务在跑，看下进度"时，先别猜，按这条链找：

```bash
# 1) 容器内在跑什么
ssh <别名> 'docker exec <容器> ps -eo pid,ppid,etime,pcpu,args --sort=-pcpu | head -25'

# 2) 通常能看到：驱动脚本 / 客户端脚本 / 遗留的 <defunct> 僵尸
#    从命令行里认出驱动脚本路径（例：bash .../run_xxx_datasets.sh），读它
ssh <别名> 'docker exec <容器> cat <驱动脚本路径>'

# 3) 驱动脚本里一般写着：日志路径、输出目录、执行顺序（这些是判断进度的关键）
```

驱动脚本里常见的三类"进度锚点"，找到它们比看进程更有用：

| 锚点 | 用途 |
| --- | --- |
| 总控日志（每次阶段 START/END + rc） | 判断"第几个数据集/阶段"、"上一个成功没" |
| 阶段日志（每个子任务一个 log） | 判断当前阶段在干什么、最后一行是什么 |
| 输出目录（run 目录带时间戳） | 判断产物是否落地、有几个已完成 |

```bash
ssh <别名> 'docker exec <容器> cat <总控日志>'                  # START/END 行
ssh <别名> 'docker exec <容器> ls -lt <输出目录> | head -20'     # 各阶段的产物
ssh <别名> 'docker exec <容器> tail -n 25 <当前阶段日志>'
```

## 二、进度四步与增量测速

四步（进程 → 日志 → 产物 → 增量）见 SKILL.md 第 6 节。增量测速模板（可直接用）：

```bash
ssh -o BatchMode=yes -o ConnectTimeout=15 <别名> 'docker exec -i <容器> bash -ic "source /dev/stdin"' <<'EOF'
F=<被观察的文件>
TOTAL=<预期总大小，字节；不知道就不填>
a=$(stat -c %s "$F" 2>/dev/null) || { echo "文件不存在: $F"; exit 1; }
sleep 20
b=$(stat -c %s "$F")
rate=$(( (b-a)/20 ))                       # B/s
echo "速率 $(( rate/1024 )) KB/s | 当前 $(( b/1048576 )) MB | 增量 $(( b-a )) B/20s"
if [ -n "$TOTAL" ] && [ "$rate" -gt 0 ]; then
  echo "剩余 $(( (TOTAL-b)/rate/60 )) 分钟（按当前速率）"
fi
EOF
```

要点：

- **看增量，不看瞬时**。单次 `ls -l` 看不出"是否在动"，两次采样只差才说明。
- 速率算出来的 ETA 是**线性外推**，只在剩余阶段性质相同（同一批下载/同一批推理）时可信；
  跨阶段（下载完转推理）要重新采样。
- 多文件并发增长时，对目录取总大小：`du -sb <目录>` 同样两次采样。

## 三、状态判定细节

把已核实的同一任务观测交给[状态核验](../../../tools/job-status.md)。退出状态与成功标记矛盾时保留反例，不能凭单个 Done 宣布完成。

判定 OOM 与资源竞争时的辅助信息：

```bash
ssh <别名> 'docker ps -a --format "{{.Names}}\t{{.Status}}" | head -20'   # 看 Exited 码
ssh <别名> 'docker exec <容器> tail -n 40 <日志> | grep -iE "error|oom|killed|traceback|timeout"'
```

## 四、读结果

评测/跑分类任务的结果目录通常是：

```
<输出目录>/<数据集>/<数据集>/<时间戳>/
├── logs/        eval_log.log（含完整任务配置：模型、数据集、参数）
├── configs/     task_config.yaml
├── predictions/ 逐条预测 jsonl
├── reviews/
└── reports/     结构化 json + report.html
```

取结构化指标：

```bash
# jq 存在时（不一定有，先 command -v jq）
ssh <别名> 'docker exec <容器> jq -c "{score,num,metrics:[.metrics[]|{name,score,num}]}" <reports 目录>/<模型名>/<数据集>.json'

# jq 不存在时用 python3——注意 heredoc 形态，别嵌引号
ssh <别名> 'docker exec -i <容器> bash -ic "source /dev/stdin"' <<'EOF'
python3 - <<'PY'
import json, glob
for p in glob.glob('<reports 目录>/*/*.json'):
    d = json.load(open(p))
    print(p, '-> score', d.get('score'), 'num', d.get('num'))
PY
EOF
```

- `perf_metrics.throughput` 里的 `avg_output_tps` / `avg_req_ps` **不是聚合吞吐**：
  它们等于 `1/平均延迟` 和 `输出token均值/平均延迟`（单请求口径）。
  要聚合吞吐用挂钟时间自己算：`总样本数 ÷ 端到端秒数`。
- 汇总多个阶段的精度/性能做对比时，**从各自的 report json 读原值**，不要从终端输出里抄数字。

## 五、常见"看起来在跑其实卡住"的形态

- **惰性下载**：评测框架按子集/样本现用现下数据集（下载器只在需要时触发）。表现为
  "进程在、CPU 不高、日志停在进度条"。这类任务的前半程完全不在推理——先确认"现在是在下载还是在算"，
  再谈 ETA，否则给出的时间会差一个量级。
- **等对端服务**：客户端起来了但推理服务还没 ready，或反过来。轮询服务端口/健康检查，别盲等。
- **共享资源争抢**：同一节点上别人的任务在抢 I/O 或卡。摸底时的"宿主重活"和 `who-use-gpu`
  能看出来。
- **前台阻塞**：任务被以非后台方式起在容器里，agent 自己的 `ssh`/`docker exec` 会一直挂着。
  发现这种情况不要二次 `docker exec` 硬等，先用另开的命令看进程和日志。

## 六、不要做

- 不要在节点上跑 `find /` 全盘扫描或递归 `du`（拖慢正在跑的任务，尤其正在写盘/下载的）。
  要定位文件用已知路径 + `ls`，或限制在具体目录内并加 `-maxdepth`。
- 不要用 `tail -f` 这类不会返回的命令（会挂住会话）。用 `tail -n`。
- 不要擅自 kill 归属不明或别人的进程，包括历史会话留下的残留命令——报告给用户。
- 不要修改正在跑的任务的日志/产物目录。

## 长任务启动模板

长任务一律**后台 + 日志落盘 + 打印 pid**；前台阻塞会把 agent 挂住。
以下 SSH 命令在发起机器上运行，`nohup` 在执行节点的容器内启动，日志也写在该容器的挂载目录。

```bash
ssh -o BatchMode=yes -o ConnectTimeout=15 <别名> 'docker exec -i <容器名> bash -ic "source /dev/stdin"' <<'EOF'
cd <容器内工作目录> || exit 1
nohup bash <启动脚本> > <容器内日志路径> 2>&1 < /dev/null &
echo "pid=$!"
EOF
```

- **多行或含复杂引号时用 `docker exec -i ... bash -ic "source /dev/stdin"` + 带引号的 heredoc**：
  先由交互式 Bash 读取 `.bashrc`，再在同一个 shell 中执行 stdin，避免三层命令引号嵌套。
  不要改成 `bash -s` 或 `bash -ic "bash -s"`，以免丢失交互式初始化或 shell 函数。
  heredoc 是本地 Bash 写法；PowerShell 下用原样多行字符串经 stdin 传给同一命令，保留容器端的 `$` 与引号。
- 后台脚本继承该 shell 已导出的 conda / 工具链环境；关闭后台进程 stdin，避免占用下发脚本的输入。
  脚本内若自行启动 `bash -lc` 或重置环境，需检查该脚本；仅确需再次初始化时才使用交互式子 shell。
- 日志与产物必须落在**容器挂载目录内**（否则容器重建即丢）。先查第 2 节的挂载映射，
  汇报时给容器内和宿主两个路径。
- 只动用户自己的容器/进程。要 kill 别人或不确定归属的进程，先问。
- 需要"先起服务再跑客户端"的任务（推理服务 + 压测/评测），服务起完等就绪再起客户端，
  不要盲等固定秒数——轮询端口/健康检查。
