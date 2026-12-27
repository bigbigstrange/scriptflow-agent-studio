# 标准输入契约与 4 件套风格包规范（Schema & Templates）

本文件定义了采集层与拆解层的解耦契约 `CreatorSampleBundle`，以及拆解产出的标准 4 件套风格包（`manifest.yaml`、`patterns.yaml`、`oral_style_bank.yaml`、`golden_anchors.json`）模板。

---

## 一、采集层标准输入契约：`CreatorSampleBundle` JSON

无论来自开发期 Gemini 浏览器采集、本地逐字稿整理，还是上线期 SocialDataX API，送入拆解前均必须符合以下格式：

```json
{
  "schema_version": "1.0",
  "source_adapter": "browser | socialdatax | local_upload",
  "collected_at": "2026-12-27T14:00:00+08:00",
  "creator": {
    "platform": "xiaohongshu",
    "creator_id": "xhs_creator_unique_id",
    "nickname": "原博主昵称",
    "bio": "原博主主页简介",
    "profile_url": "https://www.xiaohongshu.com/user/profile/..."
  },
  "samples": [
    {
      "note_id": "唯一作品ID（同时作为 FunASR 转写缓存主键）",
      "note_url": "https://www.xiaohongshu.com/explore/...",
      "note_type": "video | image_text",
      "title": "笔记标题",
      "caption_body": "小红书笔记配文（视频笔记绝不可直接用它替代口播稿）",
      "video_url": "视频直链或 null",
      "local_media_path": "可选：本地视频/音频路径",
      "transcript": "视频经 FunASR 转写后的真实口播逐字稿（图文可留 null）",
      "speaker_segments": [
        {
          "speaker": "spk0",
          "start_ms": 0,
          "end_ms": 3200,
          "text": "说话人分离片段（开启 --diarize 时自动填充）"
        }
      ],
      "like_count": 12500,
      "collect_count": 4300,
      "comment_count": 320,
      "publish_time": "2026-12-01T10:00:00+08:00",
      "top_comments": [
        "高赞评论1（仅用于行业痛点库参考，严禁写进风格包）"
      ]
    }
  ]
}
```

---

## 二、标准 4 件套风格包目录与文件模板

目录约定：`style_packs/<pack_id>/`（其中 `<pack_id>` 仅使用小写字母、数字和下划线，如 `xiaolin`、`sharp_avoid_pit_demo`）。

### 1. `manifest.yaml`（画像、原型与防串台硬参数）

```yaml
schema_version: "1.0"
pack_id: "example_creator_pack"
display_name: "示例风格名称（面向前端下拉框展示）"
tenant_id: "default"
industry_tags:
  - "study_abroad"
archetype: "solo_deep_knowledge" # 可选: solo_deep_knowledge | short_sharp_pain | story_dialogue_reversal | structured_carousel_note
format_type: "solo_teleprompter" # 可选: solo_teleprompter | multi_role_script | carousel_cards
source_summary:
  platform: "xiaohongshu"
  sample_total: 25
  sample_selected: 18
  sample_filtered_out: 7
  disassembled_at: "2026-12-27"
length_policy:
  min_chars: 650
  target_min_chars: 700
  target_max_chars: 850
  max_chars: 950
  max_sentence_chars: 25
  max_title_chars: 19
# 强制防串台禁词表：原博主名字、自称、专属梗、原机构名，出稿质检命中即报错
forbidden_identity_terms:
  - "原博主昵称"
  - "原博主专属称谓"
  - "原博主专属IP梗"
# 从原博主高危样本中识别并强制剥离的违规/保录词
stripped_risk_patterns:
  - "保录/包过类绝对化承诺"
  - "未经核验的绝对化排名或夸大报价"
notes: "风格核心特点的一句话概括（供前端卡片与体检单展示）。"
```

### 2. `patterns.yaml`（钩子、承接/切入、主干架构与节奏阀）

```yaml
meta:
  version: "1.0.0"
  updated_at: "2026-12-27"
  archetype: "solo_deep_knowledge"
  description: >-
    该博主最核心的叙事逻辑、情绪节奏与听感特征概括（2–4 句大白话）。
hooks:
  - id: "hook_id_1"
    name: "钩子名称"
    psychology: "为什么前 3 秒能留住人"
    template: "可复用的抽象开场句式模板（不含原博主内容）"
    adaptation_hint: "套用到我方业务选题时的切入指引"
bridges:
  - id: "bridge_id_1"
    name: "承接桥或冲突切入名称"
    solves_flaw: "解决什么衔接断层问题"
    logic: "如何从开头顺滑推进到主体内容"
architectures:
  - id: "arch_id_1"
    name: "主干叙事架构名称（前端卡片标题）"
    best_for: "最适合哪类选题"
    preview_summary: "1 句话说明这套架构的推进爽感（供前端预览）"
    stages:
      - "阶段 1 推进动作"
      - "阶段 2 推进动作"
      - "阶段 3 推进动作"
      - "阶段 4 收束动作"
rhythm_valves:
  - id: "valve_id_1"
    name: "节奏/呼吸阀或反转节点名称"
    mechanism: "触发时机与作用机制"
    triggers_or_phrases:
      - "自然衔接示例短语1"
      - "自然衔接示例短语2"
```

### 3. `oral_style_bank.yaml`（分槽口语/台词指纹与改写对照）

```yaml
meta:
  version: "1.0.0"
  updated_at: "2026-12-27"
  description: "该风格包的口语衔接词/台词特征、微动作与书面转口语改写对照。"
usage_rules:
  - "按当前句子意图自然选用，严禁机械堆砌。"
  - "同一衔接词全篇最多出现 1 次，不同功能槽轮换。"
  - "严格贴合我方 IP 人设分寸，不照搬原博主口癖与身份词。"
# 原型 1 建议 6 槽；原型 2/3 至少 4 槽（如痛点点名/犀利纠偏/角色冲突/顾问破局/收束行动）
transition_slots:
  - slot_id: "slot_1"
    name: "功能槽名称"
    purpose: "该槽位在口播/台词里的说话目的"
    phrases:
      - "自然口语短语1"
      - "自然口语短语2"
      - "自然口语短语3"
cadence_moves:
  - id: "move_1"
    name: "节奏微动作名称"
    technique: "具体怎么用"
    example: "基于我方业务改写的自然示例（不含原博主内容）"
written_to_oral_pairs:
  - before: "生硬书面表达"
    after: "该风格自然大白话表达"
```

### 4. `golden_anchors.json`（反套话规则、黄金示范稿与一题一收尾）

```json
{
  "schema_version": "1.0",
  "version": "1.0.0",
  "updated_at": "2026-12-27",
  "anti_cliche_rules": [
    "严禁出现任何原博主姓名、IP 称谓或专属梗。",
    "严禁出现报幕词（第一层/第二层/首先/其次）。",
    "严禁脱离我方真实业务底座编造案例或夸大保录承诺。"
  ],
  "anchors": [
    {
      "anchor_id": "anchor_01",
      "title": "不超过19字的示范标题",
      "architecture_id": "arch_id_1",
      "avoid_keywords": ["该篇核心主题词1", "该篇核心主题词2"],
      "body": "基于我方真实业务底座写出的完整黄金示范口播稿或分角色台本..."
    },
    {
      "anchor_id": "anchor_02",
      "title": "不超过19字的示范标题2",
      "architecture_id": "arch_id_2",
      "avoid_keywords": ["主题词3", "主题词4"],
      "body": "第二篇不同选题的完整黄金示范稿..."
    }
  ],
  "topic_specific_ending_examples": [
    {
      "topic_type": "选题类型1",
      "decision_point": "本篇对应的听众决策卡点",
      "ending_example": "紧扣该卡点的 1–3 句自然收尾互动话术。"
    },
    {
      "topic_type": "选题类型2",
      "decision_point": "卡点2",
      "ending_example": "对应收尾话术2。"
    },
    {
      "topic_type": "选题类型3",
      "decision_point": "卡点3",
      "ending_example": "对应收尾话术3。"
    }
  ],
  "ending_anti_copy_rule": "严禁原字照抄示例收尾，必须紧扣本篇刚讲完的具体决策卡点现写专属收尾。"
}
```
