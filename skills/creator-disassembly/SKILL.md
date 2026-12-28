---
name: creator-disassembly
description: >-
  Disassemble any benchmark Xiaohongshu (小红书) creator using Option B multi-archetype
  routing (solo deep knowledge, short sharp pain/contrarian, story/dialogue reversal,
  or carousel notes) and produce a standardized, isolated 4-file Style Pack
  (manifest.yaml, patterns.yaml, oral_style_bank.yaml, golden_anchors.json) plus
  a diagnostic checkup report and 3-topic blind test. Use whenever the user asks to
  analyze/disassemble a Xiaohongshu creator, distill a creator's script architecture,
  build a new style pack, or run the creator breakdown SOP (拆解小红书博主/蒸馏博主架构/生成风格包).
---

# 小红书任意对标博主多原型拆解规范（creator-disassembly）

本 Skill 固化了基于「小Lin说」实战打磨并升级为**方案 B（多原型统一拆解 + 物理隔离风格包）**的标准 SOP。无论是人工在对话里拆解对标博主，还是后续网站后端 `CreatorDisassemblyPipeline` 自动化调用，均严格遵循同一套输入契约、原型路由、取舍红线与 4 件套输出规范。

---

## 一、不可突破的 5 条铁律

1. **绝不用视频配文冒充真实口播逐字稿**：
   - 凡 `note_type == "video"` 的作品，缺少真实口播 `transcript` 时**必须强制先走本机 RTX 3080 `FunASR` 转写**，严禁拿小红书视频下方 100 字配文强行拆解架构。
2. **先定原型，再拆骨架（严禁“全员小Lin化”）**：
   - 第 0 步必须先判定该博主属于哪一种内容原型，只激活命中原型的拆解维度与质检尺子，绝不把短平快避坑号或情景反转台本强塞进 800 字深度科普模板。
3. **风格包物理隔离、防串味**：
   - `1 位博主 = 1 个独立风格包目录（style_packs/<pack_id>/）`，严禁将多位博主的架构与口癖揉进同一个大杂烩文件。
4. **只借写法骨架，零抄内容与身份（Style-Only, Zero-Content-Copy）**：
   - 自动抽取并拉黑原博主姓名、IP 称谓、专属梗（写入 `manifest.yaml` 的 `forbidden_identity_terms`）；
   - 严禁带入原博主的个人学历、真实客户案例、过时数据或高危违规/保录话术，所有事实与人设 100% 归属我方业务底座。
5. **强制人工确认（HITL）+ 3 题异构盲测验收**：
   - 必须先向用户呈交《博主拆解体检单》与 4 件套草案供勾选确认，并完成 3 题盲测且自动校验脚本 0 报错后，才允许入库上线。

---

## 二、标准 6 步拆解流水线（SOP）

> 详细原型规则见 [archetypes.md](references/archetypes.md)；标准输入 JSON 与 4 件套模板见 [schemas_and_templates.md](references/schemas_and_templates.md)。

### Step 1：采集归一化、强制转写与样本清洗
1. **统一输入格式**：无论上游是开发期「Gemini 浏览器采集」、本地逐字稿文件夹还是上线期「SocialDataX 20–30 篇漏斗」，先归一化为标准 `CreatorSampleBundle` JSON（见 `references/schemas_and_templates.md`）。
2. **视频强制转写与缓存**：
   - 若样本中含视频且 `transcript` 为空，调用本机 RTX 3080 `FunASR` 工具转写并按 `note_id` 缓存（命令见第四节）；
   - 若初判为多角色对话/情景短剧账号，转写时开启 `--diarize`（说话人分离）。
3. **三分类过筛 + 噪音过滤**（最终精选 **15–25 篇** 代表作进入拆解，避免噪音与广告污染）：
   - **第 1 类：纯自然流（无钩子）** → **必拆**（完整保留内容节奏与观点收刀）；
   - **第 2 类：自然流（结尾带轻度评论/私信互动钩子）** → **必拆**，但拆解骨架时必须剥离尾部引流句，严禁把私信/推销焊死在主干架构里；
   - **第 3 类：纯信息流 / 硬广 / 软广恰饭贴** → **默认直接剔除不拆**；若业务特殊需要留档分析，必须单独分类隔离，严禁混入前两类自然流风格包；
   - 同时剔除 `< 150` 字纯水贴、高度雷同的矩阵洗稿变体；高赞评论单独提取，**绝不混入风格包**。

### Step 2：第 0 步原型诊断 + 输出《博主拆解体检单》
在拆具体句式前，必须先基于精选样本做统计诊断，输出简明体检单给用户：
1. **主原型判定**（对照 `references/archetypes.md` 4 大原型）：
   - `solo_deep_knowledge`：单人深度知识拆解型（700–850 字，基准=小Lin说）
   - `short_sharp_pain`：短平快痛点 / 犀利观点避坑型（250–450 字）
   - `story_dialogue_reversal`：真实案例故事 / 情景对话反转台本型（350–650 字）
   - `structured_carousel_note`：高收藏干货攻略图文型（二期扩展）
   - *混合形态处理*：若主原型占比 `< 60%`（例如同时发单人口播和双人短剧），必须在体检单标注占比，请用户确认“只拆主原型”还是“拆为 2 个独立子风格包”。
2. **数据体检指标**：有效样本数、去重/剔除数、真实口播字数 P25–P75 区间、平均句长与最大断句长度、呈现形态（`solo_teleprompter` / `multi_role_script` / `carousel_cards`）。
3. **风险扫描清单（强制标红）**：
   - **拟拉黑的原博主防串台词**（昵称、称谓、口头自称、专属 IP 梗、原机构/城市限定词）；
   - **检出的高危违规/保录/焦虑贩卖话术**（明确标注“已计划自动剥离并替换为合规承接”）。

### Step 3：按命中原型执行四维“从骨到肉”拆解
只加载 `references/archetypes.md` 中**当前命中原型**对应的拆解细则，固定拆透 4 层：
1. **骨架层（Narrative Skeleton）**：归纳 3–5 套高频主干叙事架构（每套附适用选题、阶段步骤、隐性推进逻辑与 1 句预览示例）、开头钩子类型、承接桥或冲突切入机制。
2. **节奏与呼吸层（Cadence & Rhythm）**：锁定目标字数区间、断行句长、情绪/反转节点分布与呼吸阀机制。
3. **口语 / 台词指纹层（Voice & Oral Fingerprint）**：按该原型对应的说话意图功能槽提取高频衔接词或台词微动作，提炼 6–12 组「书面词 → 该博主真实口语」改写对照。
4. **黄金母本层（Golden Anchors）**：准备 2–3 篇**基于我方真实业务底座改写/试写**的完整示范稿（严禁直接照搬原博主原文！固定保持 **纯自然流无钩子结尾 + 自然流轻互动 1 句收尾** 平衡配比，严禁全篇硬塞业务留资推销）+ 3 组极轻 1 句自然流互动收尾示例。

### Step 4：严格取舍过滤（留骨去毒）
执行以下统一过筛尺子：
- **坚决保留**：隐性逻辑推进路径、观点反差手法、先人话后术语的表达顺序、可轮换的自然口语衔接槽位、紧扣本篇卡点的自然互动收口。
- **坚决砍掉**：报幕词（“第一层/第二层”）、僵硬固定填空模板、油腻尬演口癖、原博主姓名/IP 梗/个人背景/旧案例、保录/包过/绝对化违规报价词、脱离画面完全听不懂的纯肢体表演桥段。

### Step 5：落盘标准 4 件套 + 自动校验 + HITL 人工确认
在目标风格包目录（开发期测试路径如 `style_packs/<pack_id>/`）按 `references/schemas_and_templates.md` 规范生成 4 个文件：
1. `manifest.yaml`（画像、原型、字数/断句参数、呈现格式、防串台黑名单）
2. `patterns.yaml`（钩子、承接桥/切入点、3–5 套主干架构、呼吸阀/反转机制、比喻手法）
3. `oral_style_bank.yaml`（分槽口语/台词衔接词、微动作、书面转口语改写对照）
4. `golden_anchors.json`（反套话规则、2–3 篇我方业务黄金示范稿、3–5 组一题一收尾）

落盘后**必须运行自动校验脚本**：
```powershell
& "C:\code\个人资料\code\自媒体营销agent平台\文案生成+link\小红书文稿文档\code-dev\.venv\Scripts\python.exe" `
  "C:\Users\Ultra7-265K\.gemini\config\skills\creator-disassembly\scripts\validate_style_pack.py" `
  "<style_pack_dir>"
```
校验 0 报错后，将《拆解体检单》+ 4 件套要点呈现给用户做 **1 次 HITL 勾选确认**。

### Step 6：3 题异构盲测验收（阶段 1 评审门禁）
使用我方真实业务底座（不混入原博主任何事实），用刚生成的新风格包跑 **3 篇不同类型测试题**（例如：政策/规则拆解 + 费用/性价比算账 + 反常识避坑/案例决策），并与「小Lin说」同题出稿并排对照，验收 4 条硬标准：
1. **区分度**：听感、篇幅、节奏与「小Lin说」明显不同，神似目标对标博主；
2. **归属度**：事实、案例、人设 100% 归属我方业务底座，**0 原博主串台词**；
3. **合规度**：0 违禁词、0 保录/绝对化承诺、0 AI 报幕腔；
4. **可用度**：断句与呈现形态（单人提词器 / 多角色台本）可直接用于拍摄或导出。

---

## 三、开发期与上线期采集衔接（零返工契约）

- **开发期（阶段 1，¥0）**：
  - 通过 Gemini 浏览器打开用户指定的小红书对标博主主页，收集 15–25 篇高赞作品元数据（`note_id`、标题、点赞、类型、配文、视频直链或本地已下载视频路径）组装为 `CreatorSampleBundle` JSON；
  - 若为本地已有逐字稿文件夹（`.txt/.md/.docx`），直接打包为 `source_adapter = "local_upload"` 的 `CreatorSampleBundle` JSON。
- **上线期（阶段 3，商用）**：
  - 采集层无缝切换为 `SocialDataX` 20–30 篇高赞漏斗适配器，输出字段 100% 一致的 `CreatorSampleBundle` JSON，本 Skill 与下游 4 件套拆解逻辑零改动。

---

## 四、本机 RTX 3080 `FunASR` 转写与缓存工具调用

当样本包含视频需要提取真实口播逐字稿时，调用 `code-dev` 下的隔离 GPU 转写工具（自动走 `code-dev\.local_data\asr_cache\` 按 `note_id` 永久缓存，同一条视频永不重复转写）：

```powershell
# 1. 对 CreatorSampleBundle JSON 中所有缺失逐字稿的视频批量转写并回填
& "C:\code\个人资料\code\自媒体营销agent平台\文案生成+link\小红书文稿文档\code-dev\.venv-asr\Scripts\python.exe" `
  "C:\code\个人资料\code\自媒体营销agent平台\文案生成+link\小红书文稿文档\code-dev\tools\asr\transcribe_bundle.py" `
  --bundle "<path\to\bundle.json>" --output "<path\to\bundle_transcribed.json>"

# 2. 若目标博主为多人对话/情景短剧型，追加 --diarize 开启说话人分离
& "C:\code\个人资料\code\自媒体营销agent平台\文案生成+link\小红书文稿文档\code-dev\.venv-asr\Scripts\python.exe" `
  "C:\code\个人资料\code\自媒体营销agent平台\文案生成+link\小红书文稿文档\code-dev\tools\asr\transcribe_bundle.py" `
  --bundle "<path\to\bundle.json>" --output "<path\to\bundle_transcribed.json>" --diarize

# 3. 直接转写本地单个音视频文件或整个文件夹（快速测试）
& "C:\code\个人资料\code\自媒体营销agent平台\文案生成+link\小红书文稿文档\code-dev\.venv-asr\Scripts\python.exe" `
  "C:\code\个人资料\code\自媒体营销agent平台\文案生成+link\小红书文稿文档\code-dev\tools\asr\transcribe_bundle.py" `
  --media "<path\to\video_or_dir>" --output "<path\to\out_bundle.json>"
```
