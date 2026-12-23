---
name: vuln-report-pack
description: >
  漏洞分析报告规范化生成与申报打包工作流：将人工确认后的漏洞素材转换为带原生 Word 导航标题（Heading 1/2/3）的 .docx 分析报告、使用 ffmpeg 压制符合 50MB 限制的验证录屏、执行 CNNVD 表单字数红线（200/255/500/2000 字）与敏感信息脱敏预检、一键打包申报 zip，并输出 CNNVD 3 步填报对照稿及上游 GitHub Security Advisory（申请国际 CVE）英文草案。
  Use when: 写漏洞分析 Word 报告、修复 Word 导航窗格/标题目录不可见、压制漏洞复现录屏、校验 CNNVD 表单字数和附件脱敏、打 CNNVD 申报包 zip、起草 GitHub Security Advisory 申请 CVE。
  Don't use for: 运行 CleanCode SAST 扫描或白盒源码挖洞查重（转 cleancode-audit）；编写未修复漏洞的自动化利用工具。
---

# 漏洞报告规范化与双通道申报打包 (`vuln-report-pack`)

将已由人工在隔离环境中验证完毕的漏洞素材，标准化打包为**可直接上传 CNNVD 的合规申报包**，并配套**上游 GitHub Security Advisory 私有披露草案**（用于同步申请国际 CVE）。

## 核心硬约束

1. **原生 Word 标题大纲**：所有 `.docx` 报告必须使用 Word 原生 `Heading 1` / `Heading 2` / `Heading 3` 样式，绝不用“加粗普通段落”冒充标题，确保 Word 左侧导航窗格与目录完整显示。
2. **先预检再打包，绝不带敏外发**：打包前必须运行 [preflight_pack.py](scripts/preflight_pack.py) 检查字数红线、附件体积（单文件 `<= 50MB`）、原生标题结构，以及残留的 Token、个人邮箱、企业名、内网 IP。
3. **对外提交保留人工确认**：脚本只负责本地生成报告、压制视频与打包校验；任何网页上传、飞书写入或 GitHub Advisory 提交都由用户人工审核后触发。

---

## 阶段 1：整理报告正文并生成原生标题 Word (`.docx`)

先整理一份结构化 Markdown 分析报告（建议涵盖：漏洞概述、影响范围与版本证据、环境说明、技术根因与源码调用链、人工验证现象与截图说明、修复建议与缓解措施），然后调用 [build_report_docx.py](scripts/build_report_docx.py) 转换为规范 `.docx`：

```bash
python3 scripts/build_report_docx.py \
  --input ./report_draft.md \
  --output ./submission_pack/<Product>_<Version>_漏洞分析报告.docx \
  --title "<Product> <Version> <漏洞标题>" \
  --base-dir .
```

- 脚本自动把 `#` / `##` / `###` 映射为原生 `Heading 1/2/3`，并兼容中文东亚字体、表头底色、代码块灰底纹及图片自适应宽度。

---

## 阶段 2：验证录屏压制与格式校验

CNNVD 要求验证录像单文件不超过 **50 MB**（允许格式：`avi/wmv/mpeg/mp4/m4v/mov/asf/flv/f4v/rmvb/rm/3gp/vob`）。使用 [compress_video.py](scripts/compress_video.py) 压制并保持终端与浏览器文字清晰：

```bash
python3 scripts/compress_video.py \
  --input ./raw_recording.mp4 \
  --output ./submission_pack/<Product>_<Version>_验证录屏.mp4 \
  --max-mb 48
```

- 默认先尝试 CRF 26 保持文字锐利；若超过 `--max-mb` 自动按时长计算目标码率二次压制，并打印最终体积与 MD5。

---

## 阶段 3：准备 CNNVD 3 步填报草稿与全量预检打包

1. 对照 [cnnvd-checklist.md](references/cnnvd-checklist.md) 准备表单文本 JSON（`form_fields.json`），特别注意第 2 步与第 3 步的**字数上限红线**：
   - `summary`（漏洞描述或简介）：`<= 200` 字
   - `impact`（漏洞影响描述）：`<= 500` 字
   - `location`（漏洞定位）：`<= 255` 字
   - `trigger`（漏洞触发条件）：`<= 255` 字
   - `fingerprint`（网络资产探测指纹，选填）：`<= 255` 字
   - `verification`（第 3 步验证过程富文本）：`<= 2000` 字
2. 运行 [preflight_pack.py](scripts/preflight_pack.py) 执行五项硬检并打包 `.zip`：

```bash
python3 scripts/preflight_pack.py \
  --pack-dir ./submission_pack \
  --form-json ./form_fields.json \
  --zip-out ./CNNVD_<Product>_<Version>_漏洞申报包.zip
```

五项硬检内容：
- **附件检查**：至少包含 1 份 `.docx`，单文件 `<= 50 MB`，视频后缀在允许列表内；
- **Word 导航大纲检查**：实际解析 `.docx`，确认存在原生 `Heading 1/2` 段落；
- **表单字数红线检查**：逐字段校验是否超字数；
- **敏感信息扫描**：检查目录内文本、JSON 与 `.docx` 是否残留 UUID Token、邮箱、私有内网 IP、常见秘钥字样；
- **规范打包**：全部通过后输出 `.zip`、文件清单和 MD5。

---

## 阶段 4：双通道提交与状态回写

1. **通道 A（CNNVD 通用原创漏洞报送）**：按 [cnnvd-checklist.md](references/cnnvd-checklist.md) 的 3 步表单逐项粘贴并上传录屏与 `.zip` 附件（若包含敏感代码文本，按平台提示转为 Word/PDF 后压缩上传，避免触发 WAF 拦截）。
2. **通道 B（上游开源项目私有披露 / 国际 CVE）**：在合适披露窗口，参照 [upstream-advisory-template.md](references/upstream-advisory-template.md) 起草英文 GitHub Security Advisory（附最小防御修复补丁），由用户提交并通过 GitHub CNA 申请 CVE。
3. **飞书归档回写**：经用户确认后，可通过 `lark-doc` 同步更新飞书漏洞总表状态（`已申报 → 研判通过`）并去草稿化单篇技术报告。
