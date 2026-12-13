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
    estimatedSeconds: number;
    longSentenceCount: number;
    longSentenceRatio: number;
  };
}

const spokenAlternatives: Record<string, string> = {
  首先: "先说个事", 其次: "再看", 此外: "还有",
  综上所述: "说白了", 值得一提的是: "还有个细节", 值得注意的是: "注意啊",
  不仅如此: "这还没完", 层面: "这块", 赋能: "帮一把", 格局: "眼界",
  Bonjour: "咱们开聊", 笨猪: "朋友",
};
const styleWords = Object.keys(spokenAlternatives);
const complianceWords = ["保录", "100%", "百分百", "内部名额", "稳进", "全包", "全程带", "加我微信", "私聊微信"];

function charLength(value: string) {
  return Array.from(value.replace(/\s/gu, "")).length;
}

export function analyzeScriptRedlines(text: string, title = ""): RedlineReport {
  const compact = text.replace(/\s/gu, "");
  const charCount = Array.from(compact).length;
  const opening = Array.from(compact).slice(0, 25).join("");
  const sentences = text.split(/[。！？!?；;\n]+|(?<!\d)\.|\.(?!\d)/u).map(part => part.trim()).filter(Boolean);
  const plainOpening = /^[“「"‘]*(?:大家好|今天我们来聊聊)/u.test(opening);
  const hasHook = !plainOpening && /\d|[？?]|难道|凭什么|你以为|怎么|为什么|谁能想到|反而|却|竟然|别被|踩坑|亏|涨价|被拒|预算|负担|焦虑|来不及|到底/u.test(opening);
  const conclusions = sentences.slice(0, 3).join(" ").match(/说白了|核心|只砍|赢麻|关键|本质|真相|直接|其实|我的判断|结论/gu) ?? [];
  const longSentenceCount = sentences.filter(sentence => charLength(sentence) > 25).length;
  const longSentenceRatio = sentences.length ? longSentenceCount / sentences.length : 0;
  const analogies = compact.match(/好比|好像|就像|就跟|打个比方|相当于|跟.{1,10}一样/gu) ?? [];
  const turns = compact.match(/没想到|这还没完|不过|可是|反而|偏偏|结果|你猜|但|哎|却|错啦/gu) ?? [];
  const scanned = (title + "\n" + text).normalize("NFKC").toLowerCase();
  const styleHits = styleWords.filter(word => scanned.includes(word.toLowerCase()));
  const complianceHits = complianceWords.filter(word => scanned.includes(word));
  const items: RedlineCheckItem[] = [
    { id: "hook", name: "前 25 字钩子", status: hasHook ? "pass" : "warn",
      detail: hasHook ? "开头已亮出钩子。" : "把数字、反问、痛点或反差放进前 25 字。", matches: [] },
    { id: "conclusion", name: "前三句核心结论", status: conclusions.length ? "pass" : "warn",
      detail: conclusions.length ? "前三句已出现判断。" : "在前三句说清你对这件事的判断。", matches: conclusions },
    { id: "rhythm", name: "短句、比喻与情绪", status: sentences.length && longSentenceRatio <= .35 && analogies.length && turns.length ? "pass" : "warn",
      detail: ["超过 25 字的句子占 " + Math.round(longSentenceRatio * 100) + "%", analogies.length ? "有生活比喻" : "缺少生活比喻", turns.length ? "有情绪转折" : "缺少情绪转折"].join("，") + "。",
      matches: [...new Set([...analogies, ...turns])] },
    { id: "style", name: "书面语与旧口癖", status: styleHits.length ? "veto" : "pass",
      detail: styleHits.length ? "需要改写：" + styleHits.join("、") : "未发现指定书面语或旧口癖。", matches: styleHits },
    { id: "compliance", name: "小红书合规", status: complianceHits.length ? "veto" : "pass",
      detail: complianceHits.length ? "需要移除：" + complianceHits.join("、") : "未发现指定违规用语。", matches: complianceHits },
  ];
  return {
    overallScore: charCount ? items.reduce((score, item) => score + ({ pass: 20, warn: 10, veto: 0 }[item.status]), 0) : 0,
    passed: items.every(item => item.status === "pass"),
    vetoCount: items.filter(item => item.status === "veto").length,
    items,
    stats: { charCount, estimatedSeconds: Math.ceil(charCount / 4), longSentenceCount, longSentenceRatio },
  };
}

export function autoCleanAiStyle(text: string): string {
  return styleWords.reduce((result, word) => result.replace(new RegExp(word, "gi"), spokenAlternatives[word]), text);
}
