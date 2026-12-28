export type RedlineStatus = "pass" | "warn" | "veto";

export interface RedlineCheckItem {
  id: "hook" | "conclusion" | "rhythm" | "style" | "compliance";
  name: string;
  status: RedlineStatus;
  detail: string;
  matches: string[];
}

export interface RedlineReport {
  overallScore: number;
  passed: boolean;
  vetoCount: number;
  items: RedlineCheckItem[];
  stats: {
    charCount: number;
    titleCharCount: number;
    estimatedSeconds: number;
    longSentenceCount: number;
    longSentenceRatio: number;
  };
}

const spokenAlternatives: Record<string, string> = {
  首先: "先说个事", 其次: "再看", 此外: "还有",
  综上所述: "说白了", 值得一提的是: "还有个细节", 值得注意的是: "注意啊",
  不仅如此: "这还没完", 总而言之: "说到底", 层面: "这块", 赋能: "帮一把", 格局: "眼界",
  全聚德: "全被拒了", 心里咯噔一下: "按本篇场景现造互动提问", 你现在翻开成绩单看一眼: "按本篇场景现造互动提问",
  Bonjour: "咱们开聊", 笨猪: "朋友",
  学术含金量: "分数硬不硬", 立体评估: "综合来看", 学术画像: "学习情况",
  打分尺度: "给分松紧", 投入产出账: "划不划算的账", 表面波动: "表面风吹草动",
  政策口径: "官网规定", 成本压力: "多掏的钱", 内卷赛道: "扎堆竞争",
  暂豁免: "放开了限制", 成绩单结构: "成绩单里的课", 基础档位: "门槛线",
  量化筛选: "按专业课难度筛人", 定量分析背景: "数学和统计基础", 后劲不足: "后面跟不上",
  硬核高分: "实打实的专业高分", 直接硬撞: "硬着头皮直接申",
  政策红利: "政策给的优惠", 硬指标: "绕不开的条件", 技术门槛: "硬性要求",
  情况一: "你要是这种情形", 情况二: "反过来如果是", 核心痛点: "最头疼的地方",
  降维打击: "直接拉开差距", 综合来看: "说白了", 显著提升: "明显变好",
};
const oralTransitionSlots = [
  ["讲实在的", "说句大实话", "说白了", "咱说点实际的", "我直说吧", "说句心里话"],
  ["很多同学不知道", "有一点容易看漏", "这儿有个细节", "你可能没留意", "再往下看一行", "还有一层得看清"],
  ["这里要划重点", "先看这一条", "这句话得留意", "咱们停一下", "重点看哪儿呢", "最要紧的是这点"],
  ["你可能想问", "那你肯定要问了", "听到这儿你会想", "那问题来了", "你是不是也在想", "这么看就行了吗"],
  ["咱们算笔账", "拿课表来看", "你想这么个场景", "打个比方", "咱拿一门课来说", "把这两项摆一块看"],
  ["那就先做一件事", "我的建议很简单", "先从这步来", "这么选就清楚了", "落到你手上", "回去先看看"],
];
const oldScriptBanPhrases = ["关注李博士获得更多留学干货", "关注李颖博士获得更多留学干货"];
const aiStageBanPhrases = [
  "案发现场", "案子破到这儿", "咱当回侦探", "用1.0到5.0搭积木", "搭积木",
  "重头戏来了", "先看第一层", "这就到了第二层", "第三层才是", "讲到第四层",
  "交叉验真", "底层逻辑",
];
const styleWords = Object.keys(spokenAlternatives);
const complianceWords = [
  "保录", "100%", "百分百", "内部名额", "稳进", "全包", "全程带",
  "加我微信", "私聊微信", "扫码进群", "私信报价", "留联系方式",
  "不卡分数", "不限背景", "无需语言", "低分录取", "免中介费送iPad", "先录后付",
  "厚台丝我", "厚台滴滴我", "丝您了",
];
const unavailableMagnetPromise =
  /(?:(?:整理好了|汇总好了|准备好了|免费领|评论区领|评论区回复.{0,12}发).{0,24}(?:总表|对比表|对照表|打分表|清单|资料包|攻略表|模板))|(?:(?:把|一份).{0,24}(?:总表|对比表|对照表|打分表|清单|资料包|攻略表|模板).{0,8}(?:整理好了|汇总好了|准备好了|发给你|送给你))/u;
const positiveFoundationPromo = /(?:推荐|建议|首选|适合去|可以直接读).{0,8}预科/u;
const negatedFoundation = /别|不要|不建议|避免|警惕|智商税|坑|反对|除了/u;
const pureOrganicCtaLeak =
  /(?:私信(?:发我|问我|告诉我|找我|聊|评估|咨询|领)|(?:发我|私信我).{0,12}(?:背景|均分|预算|专业|成绩|院校|情况)|评论区(?:留一下|留言|报一下|发一下|扣|问我|聊聊)|帮你(?:做一次|做个)?(?:背景评估|定校诊断|文书把关|划掉坑|排掉风险|把把关|算清楚))/u;

function charLength(value: string) {
  return Array.from(value.replace(/\s/gu, "")).length;
}

export interface DynamicRedlineStylePackConfig {
  pack_id?: string;
  display_name?: string;
  format_type?: string;
  is_default?: boolean;
  length_policy?: {
    min_chars?: number;
    target_min_chars?: number;
    target_max_chars?: number;
    max_chars?: number;
    max_sentence_chars?: number;
    max_title_chars?: number;
  };
  forbidden_identity_terms?: string[];
  transition_slots?: { phrases: string[] }[];
}

export interface DynamicRedlineConfig {
  numeric_limits?: {
    max_title_chars_exclusive?: number;
    min_body_chars?: number;
    max_body_chars?: number;
    max_real_cases?: number;
  };
  ban_word_lists?: {
    written_jargon?: string[];
    unexplained_jargon?: string[];
    prompt_example_echo?: string[];
  };
  style_pack?: DynamicRedlineStylePackConfig | null;
  traffic_mode?: "pure_organic" | "organic_soft_hook" | null;
}

export function analyzeScriptRedlines(text: string, title = "", dynamicConfig?: DynamicRedlineConfig | null): RedlineReport {
  const activePack = dynamicConfig?.style_pack ?? null;
  const isCustomPack = Boolean(activePack && activePack.pack_id && activePack.pack_id !== "xiaolin" && !activePack.is_default);
  const maxTitleExclusive = isCustomPack
    ? ((activePack?.length_policy?.max_title_chars ?? 19) + 1)
    : (dynamicConfig?.numeric_limits?.max_title_chars_exclusive ?? 20);
  const minBodyChars = isCustomPack
    ? (activePack?.length_policy?.min_chars ?? 300)
    : (dynamicConfig?.numeric_limits?.min_body_chars ?? 650);
  const maxBodyChars = isCustomPack
    ? (activePack?.length_policy?.max_chars ?? 650)
    : (dynamicConfig?.numeric_limits?.max_body_chars ?? 850);
  const maxClauseChars = isCustomPack
    ? Math.max(activePack?.length_policy?.max_sentence_chars ?? 22, 20)
    : 28;
  const fullDraftThreshold = isCustomPack
    ? Math.max(120, Math.floor(minBodyChars * 0.7))
    : 520;
  const activeTransitionSlots = isCustomPack && activePack?.transition_slots?.length
    ? activePack.transition_slots.map(slot => slot.phrases).filter(phrases => phrases.length > 0)
    : oralTransitionSlots;
  const dynamicBanWords = Array.from(new Set([
    ...(dynamicConfig?.ban_word_lists?.written_jargon ?? []),
    ...(dynamicConfig?.ban_word_lists?.unexplained_jargon ?? []),
    ...(dynamicConfig?.ban_word_lists?.prompt_example_echo ?? []),
  ].filter(Boolean)));
  const mergedStyleWords = Array.from(new Set([...styleWords, ...dynamicBanWords]));
  const compact = text.replace(/\s/gu, "");
  const charCount = Array.from(compact).length;
  const opening = Array.from(compact).slice(0, 25).join("");
  const sentences = text.split(/[。！？!?；;\n]+|(?<!\d)\.|\.(?!\d)/u).map(part => part.trim()).filter(Boolean);
  // 按逗号/顿号/句号自然呼吸停顿测算口播气口，避免把连贯自然句误判成超长句。
  const clauses = text.split(/[，、,。！？!?；;\n]+/u).map(part => part.trim()).filter(Boolean);
  const plainOpening = /^[“「"‘]*(?:大家好|欢迎来到|今天我们来聊|今天给大家分享|哈喽|同学们好)/u.test(opening);
  const hasHook = !plainOpening && /\d|[？?？！!]|难道|凭什么|你以为|怎么|为什么|谁能想到|反而|却|竟然|别|踩坑|坑|亏|涨价|被拒|预算|负担|焦虑|来不及|到底|其实|难/u.test(opening);
  const conclusions = sentences.slice(0, 3).join(" ").match(/说白了|核心|只砍|赢麻|关键|本质|真相|直接|其实|我的判断|结论|原因|不是|而是|规则|门槛|窗口|翻倍|缩水|涨|跌|[？?]/gu) ?? [];
  const longSentenceCount = clauses.filter(clause => charLength(clause) > maxClauseChars).length;
  const longSentenceRatio = clauses.length ? longSentenceCount / clauses.length : 0;
  const analogies = compact.match(/好比|好像|就像|就跟|打个比方|相当于|筛子|跳板|跟.{1,10}一样/gu) ?? [];
  const turns = compact.match(/没想到|这还没完|不过|可是|反而|偏偏|结果|你猜|但|哎|却|错啦|其实|别慌|别急|反转/gu) ?? [];
  const scannedAll = (title + "\n" + text).normalize("NFKC").toLowerCase();
  const scannedCompactAll = scannedAll.replace(/\s/gu, "");
  const bodyCompact = compact.normalize("NFKC").toLowerCase();
  const formatHits: string[] = [];
  if (activePack?.format_type === "solo_teleprompter" && /^\s*\[[^\]]{1,12}\]/m.test(text)) {
    formatHits.push("单人口播稿混入多角色台本标签");
  }
  const styleHits = [
    ...mergedStyleWords.filter(word => scannedAll.includes(word.toLowerCase())),
    ...oldScriptBanPhrases.filter(word => scannedAll.includes(word.toLowerCase())),
    ...aiStageBanPhrases.filter(word => bodyCompact.includes(word.toLowerCase())),
    ...formatHits,
  ];
  const magnetPromiseHit = text.match(unavailableMagnetPromise)?.[0];
  const foundationStanceHit = sentences.find(s => positiveFoundationPromo.test(s) && !negatedFoundation.test(s));
  const identityLeakHits = (activePack?.forbidden_identity_terms ?? [])
    .filter(term => term && scannedCompactAll.includes(term.normalize("NFKC").toLowerCase().replace(/\s/gu, "")))
    .map(term => "原博主串台词：" + term);
  const pureOrganicTail = text.length > 140 ? text.slice(-140) : text;
  const pureOrganicLeakHit = dynamicConfig?.traffic_mode === "pure_organic"
    ? pureOrganicTail.match(pureOrganicCtaLeak)?.[0]
    : undefined;
  const complianceHits = [
    ...complianceWords.filter(word => scannedCompactAll.includes(word.toLowerCase())),
    ...identityLeakHits,
    ...(pureOrganicLeakHit ? ["纯自然流模式残留引流词：" + pureOrganicLeakHit] : []),
    ...(magnetPromiseHit ? ["未落地资料承诺：" + magnetPromiseHit] : []),
    ...(foundationStanceHit ? ["立场提醒（商业预科）：" + foundationStanceHit.slice(0, 18)] : []),
  ];
  const tooLong = charCount > maxBodyChars;
  const tooShort = charCount >= fullDraftThreshold && charCount < minBodyChars;
  const matchedSlots = activeTransitionSlots.map(slot => slot.filter(phrase => text.includes(phrase)));
  const tooFewTransitions = charCount >= fullDraftThreshold && matchedSlots.filter(slot => slot.length > 0).length < 2;
  const repeatedTransitions = matchedSlots.flat().filter(phrase => text.includes(phrase, text.indexOf(phrase) + phrase.length));
  const titleChars = charLength(title);
  const titleTooLong = titleChars >= maxTitleExclusive;
  const rhythmDetailParts = [
    "自然停顿气口超 " + maxClauseChars + " 字占 " + Math.round(longSentenceRatio * 100) + "%",
    "正文 " + charCount + " 字",
    analogies.length ? "含自然比喻" : "直给口语",
  ];
  if (titleTooLong) rhythmDetailParts.push("标题偏长（" + titleChars + "字，须少于" + maxTitleExclusive + "字）");
  if (tooLong) rhythmDetailParts.push("篇幅偏长（建议 " + minBodyChars + "–" + maxBodyChars + " 字，硬上限 " + maxBodyChars + " 字）");
  if (tooShort) rhythmDetailParts.push("篇幅偏短（低于 " + minBodyChars + " 字），可展开核心判断");
  if (tooFewTransitions) rhythmDetailParts.push("口头衔接偏少，命中的功能槽不足两类");
  if (repeatedTransitions.length) rhythmDetailParts.push("重复使用同一口头禅：" + repeatedTransitions.join("、"));

  const items: RedlineCheckItem[] = [
    { id: "compliance", name: "小红书合规、立场与现货承诺", status: complianceHits.length ? "veto" : "pass",
      detail: complianceHits.length ? "建议立即修改：" + complianceHits.join("、") : "未发现违禁导流词、立场冲突或未落地资料表承诺。", matches: complianceHits },
    { id: "style", name: "书面语、AI 报幕词与旧口癖", status: styleHits.length ? "veto" : "pass",
      detail: styleHits.length ? "建议清理或改写：" + styleHits.join("、") : "未发现书面套话、AI 报幕词或旧口癖。", matches: styleHits },
    { id: "hook", name: "开头开场（参考）", status: plainOpening ? "veto" : hasHook ? "pass" : "warn",
      detail: plainOpening ? "开头包含寒暄，建议删去直接切入问题。" : hasHook ? "开头直接切入重点。" : "可考虑在前 25 字增强人群或反差提示（仅参考）。", matches: [] },
    { id: "conclusion", name: "前三句判断（参考）", status: conclusions.length ? "pass" : "warn",
      detail: conclusions.length ? "开篇已亮明判断。" : "可考虑在前三句更早点出结论（仅参考）。", matches: conclusions },
    { id: "rhythm", name: "标题、篇幅与口播气口（参考）", status: (tooLong || tooShort || titleTooLong || tooFewTransitions || repeatedTransitions.length) ? "warn" : "pass",
      detail: rhythmDetailParts.join("，") + "。",
      matches: [...new Set([...analogies, ...turns])] },
  ];
  const hardAlertCount = items.filter(item => item.status === "veto").length;
  return {
    overallScore: charCount ? items.reduce((score, item) => score + ({ pass: 20, warn: 15, veto: 0 }[item.status]), 0) : 0,
    passed: hardAlertCount === 0,
    vetoCount: hardAlertCount,
    items,
    stats: { charCount, titleCharCount: titleChars, estimatedSeconds: Math.ceil(charCount / 4), longSentenceCount, longSentenceRatio },
  };
}

export function autoCleanAiStyle(text: string): string {
  let cleaned = styleWords.reduce((result, word) => result.replace(new RegExp(word, "gi"), spokenAlternatives[word]), text);
  for (const phrase of [...oldScriptBanPhrases, ...aiStageBanPhrases]) {
    cleaned = cleaned.replace(new RegExp(phrase.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "gi"), "");
  }
  return cleaned;
}
