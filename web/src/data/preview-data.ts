export interface School { id: string; name: string; official_domains: string[] }
export interface Country { id: string; name: string; schools: School[] }
export interface Audience { id: string; name: string }
export interface Architecture {
  id: string;
  name: string;
  tagline: string;
  bestFor: string;
  xiaolinRef: string;
  stages: string[];
  exampleTitle: string;
  exampleMeta: string;
  exampleParagraphs: string[];
}
export interface HookType {
  id: string;
  name: string;
  template: string;
  psychology: string;
  xiaolinExample: string;
}
export interface BridgeType {
  id: string;
  name: string;
  solvesFlaw: string;
  logic: string;
  xiaolinExample: string;
}
export interface ScriptParagraph { id: string; label: string; text: string; locked: boolean }
export interface OfficialFinding { domain: string; url: string; summary: string; conflictNote: string }
export interface OpeningOption { id: string; hookId: string; bridgeId: string; text: string }
export interface PresetTopic {
  id: string;
  title: string;
  defaultCountries: string[];
  defaultSchools: string[];
  defaultAudienceIds: string[];
  recommendedArchId: string;
  officialFindings: OfficialFinding[];
  openingOptions: OpeningOption[];
  paragraphs: ScriptParagraph[];
}
export interface KnowledgeCategory {
  id: string;
  name: string;
  fileCount: number;
  status: "ready_for_sync" | "pending_import";
  subfolders: string[];
  files: string[];
}
export interface HistoryScript {
  criticScore?: number;
  criticPassed?: boolean;
  canEdit?: boolean;
  canExport?: boolean;
  ownerName?: string;
  id: string;
  ipProfileId?: string;
  title: string;
  country: string;
  updatedAt: string;
  architectureId: string;
  stylePackId?: string;
  stylePackName?: string;
  paragraphs: ScriptParagraph[];
}

export const COUNTRIES_AND_SCHOOLS: Country[] = [
  {
    id: "UK",
    name: "英国",
    schools: [
      {
        id: "oxford",
        name: "牛津大学",
        official_domains: ["ox.ac.uk"]
      },
      {
        id: "ucl",
        name: "伦敦大学学院",
        official_domains: ["ucl.ac.uk"]
      },
      {
        id: "edinburgh",
        name: "爱丁堡大学",
        official_domains: ["ed.ac.uk"]
      },
      {
        id: "manchester",
        name: "曼彻斯特大学",
        official_domains: ["manchester.ac.uk"]
      },
      {
        id: "glasgow",
        name: "格拉斯哥大学",
        official_domains: ["gla.ac.uk"]
      }
    ]
  },
  {
    id: "HK",
    name: "中国香港",
    schools: [
      {
        id: "hku",
        name: "香港大学",
        official_domains: ["hku.hk"]
      },
      {
        id: "cuhk",
        name: "香港中文大学",
        official_domains: ["cuhk.edu.hk"]
      },
      {
        id: "hkust",
        name: "香港科技大学",
        official_domains: ["hkust.edu.hk"]
      },
      {
        id: "cityu",
        name: "香港城市大学",
        official_domains: ["cityu.edu.hk"]
      },
      {
        id: "polyu",
        name: "香港理工大学",
        official_domains: ["polyu.edu.hk"]
      }
    ]
  },
  {
    id: "SG",
    name: "新加坡",
    schools: [
      {
        id: "nus",
        name: "新加坡国立大学",
        official_domains: ["nus.edu.sg"]
      },
      {
        id: "ntu",
        name: "南洋理工大学",
        official_domains: ["ntu.edu.sg"]
      }
    ]
  },
  {
    id: "AU",
    name: "澳大利亚",
    schools: [
      {
        id: "unimelb",
        name: "墨尔本大学",
        official_domains: ["unimelb.edu.au"]
      },
      {
        id: "usyd",
        name: "悉尼大学",
        official_domains: ["sydney.edu.au"]
      },
      {
        id: "unsw",
        name: "新南威尔士大学",
        official_domains: ["unsw.edu.au"]
      },
      {
        id: "anu",
        name: "澳大利亚国立大学",
        official_domains: ["anu.edu.au"]
      },
      {
        id: "uq",
        name: "昆士兰大学",
        official_domains: ["uq.edu.au"]
      }
    ]
  },
  {
    id: "NZ",
    name: "新西兰",
    schools: [
      {
        id: "auckland",
        name: "奥克兰大学",
        official_domains: ["auckland.ac.nz"]
      },
      {
        id: "canterbury",
        name: "坎特伯雷大学",
        official_domains: ["canterbury.ac.nz"]
      }
    ]
  },
  {
    id: "US",
    name: "美国",
    schools: [
      {
        id: "harvard",
        name: "哈佛大学",
        official_domains: ["harvard.edu"]
      },
      {
        id: "mit",
        name: "麻省理工学院",
        official_domains: ["mit.edu"]
      },
      {
        id: "stanford",
        name: "斯坦福大学",
        official_domains: ["stanford.edu"]
      },
      {
        id: "cmu",
        name: "卡耐基梅隆大学",
        official_domains: ["cmu.edu"]
      },
      {
        id: "ucb",
        name: "加州大学伯克利分校",
        official_domains: ["berkeley.edu", "universityofcalifornia.edu"]
      }
    ]
  },
  {
    id: "MO",
    name: "中国澳门",
    schools: [
      {
        id: "um",
        name: "澳门大学",
        official_domains: ["um.edu.mo"]
      },
      {
        id: "must",
        name: "澳门科技大学",
        official_domains: ["must.edu.mo"]
      }
    ]
  },
  {
    id: "CA",
    name: "加拿大",
    schools: [
      {
        id: "utoronto",
        name: "多伦多大学",
        official_domains: ["utoronto.ca"]
      },
      {
        id: "ubc",
        name: "不列颠哥伦比亚大学",
        official_domains: ["ubc.ca"]
      },
      {
        id: "mcgill",
        name: "麦吉尔大学",
        official_domains: ["mcgill.ca"]
      },
      {
        id: "ecuad",
        name: "艾米丽卡尔艺术与设计大学",
        official_domains: ["ecuad.ca"]
      }
    ]
  },
  {
    id: "EU_CH_ASIA",
    name: "欧陆/瑞士/日韩/马来西亚（高性价比与特色区）",
    schools: [
      {
        id: "eth_zurich",
        name: "苏黎世联邦理工学院",
        official_domains: ["ethz.ch"]
      },
      {
        id: "epfl",
        name: "洛桑联邦理工学院",
        official_domains: ["epfl.ch"]
      },
      {
        id: "polimi",
        name: "意大利米兰理工大学",
        official_domains: ["polimi.it"]
      },
      {
        id: "tudelft",
        name: "代尔夫特理工大学",
        official_domains: ["tudelft.nl"]
      },
      {
        id: "tum",
        name: "慕尼黑工业大学",
        official_domains: ["tum.de"]
      }
    ]
  }
];

export const TARGET_AUDIENCES: Audience[] = [
  {
    id: "budget",
    name: "预算敏感中产家长"
  },
  {
    id: "masters",
    name: "双非逆袭申硕党"
  },
  {
    id: "undergrad",
    name: "英美名校本申家庭"
  },
  {
    id: "jobs",
    name: "留英/澳求职党"
  },
  {
    id: "research",
    name: "申博科研党"
  }
];

export const ARCHITECTURES: Architecture[] = [
  {
    id: "evolution_blocks",
    name: "1.0到5.0搭积木进化",
    bestFor: "申请制度、材料审核或资助链条逐步形成的过程。",
    xiaolinRef: "003 从借老王100块到IPO",
    stages: ["从最原始的需求建1.0模型", "遇到新痛点", "引入角色解决问题形成2.0", "反复由新痛点推动3.0至5.0", "回到现实全景"],
    tagline: "把科研预算拆到研究计划",
    exampleTitle: "英国砸下92亿英镑，申博的人怎么找课题？",
    exampleMeta: "UKRI 预算 · 跨方向申博",
    exampleParagraphs: [
      "92亿英镑摆在桌上，你能申请哪一笔？关键得看钱最后流进谁的课题。咱拿一位土木硕士的申请走一遍。",
      "先搭第一块。UKRI四年预算合计386亿英镑，92亿是头一年。把它想成一张采购单。清洁能源、生命科学、先进制造都在单子上。",
      "可轮到写研究计划，光抄采购单没用。这位同学想从土木转城市规划。把基建经验摊开，挑出自己做过的定量分析，再对上导师研究的问题。",
      "最后一块才是材料。让导师看到，你手里的数据能回答哪个城市规划问题。这位同学拿到了博士录取。至于谁出学费，得再看项目的资助条款。"
    ]
  },
  {
    id: "detective_flashback",
    name: "双线游戏任务与侦探倒叙",
    bestFor: "真实录取、拒录、就业或博士考核个案。",
    xiaolinRef: "010 万达A股上市主线和海外收购支线",
    stages: ["从意外结局开场", "交代人物底色", "确立主线与支线目标", "升级危机并呈现行动", "揭示崩盘或反转", "回扣结局与成因"],
    tagline: "从录取结果倒查材料",
    exampleTitle: "均分82拿到利兹传媒，这份申请赶上了什么？",
    exampleMeta: "利兹传媒 · CASE-01",
    exampleParagraphs: [
      "均分82，利兹传媒给了录取。你猜关键在哪儿？把日历往前翻，当年部分学院把均分要求往下调了5分。",
      "这位同学是双非本科。门槛一动，原先够不着的申请才有了递出去的机会。可门开了，进去交什么作业？",
      "传媒方向看得见的是实践。这份申请把做过的事和要读的方向连了起来。就像面试时递出作品，对方能顺着作品追问你负责了哪一步。",
      "回看那封录取信，窗口和材料得一块儿看。换成你的申请季，先找到学院当年的要求，再挑一项最能说明你适合这个方向的实践。"
    ]
  },
  {
    id: "ideal_model_plus_friction",
    name: "极简理想模型逐层加入现实摩擦",
    bestFor: "留学回报测算、学制与工签、奖学金条件。",
    xiaolinRef: "013 奶茶国模型、六大影响、囚徒困境与300年贸易史",
    stages: ["先用约一分钟跑通理想假设", "转折提醒现实更复杂", "逐项引入成本、人性、政策与博弈变量", "用实际历史或案例复盘"],
    tagline: "从一笔明账加进时间成本",
    exampleTitle: "四五十万元读传媒，要用多久挣回来？",
    exampleMeta: "UCL 传媒 · CASE-04",
    exampleParagraphs: [
      "四五十万元读完硕士，月薪八千，要攒多久？关键是八千里头，还有房租和饭钱。",
      "咱把工资先全放进存钱罐。上海这位做运营的UCL传媒毕业生，一年工资粗算九万六。就算一分都不花，填平留学开支也要好几年。",
      "可存钱罐还有个出口。每个月付完生活费，剩下的才是能攒的钱。要是出国前手里有工作机会，读书那段时间的收入也得单列。",
      "选专业前，把目标岗位写到纸上。问清工资区间，再用家里的实际开支算一遍。这位毕业生的账，只能替你示范算法。"
    ]
  },
  {
    id: "onion_four_layers",
    name: "剥洋葱四层递进",
    bestFor: "热门项目异动、院校财政或留学政策变化。",
    xiaolinRef: "033 AI需求、40年内存周期、海力士十年押注HBM、高定制高估值",
    stages: ["抛出反常现象", "第一层解释表面直接原因", "第二层拆底层机制或财报", "第三层揭隐形推手或反转", "第四层讨论周期与未来格局"],
    tagline: "顺着一个数字剥开四层影响",
    exampleTitle: "英国925镑留学生税，谁会接过账单？",
    exampleMeta: "英国政策 · V1 标杆口播",
    exampleParagraphs: [
      "英国官宣每人每年收925镑留学生税！你以为全英国大学都要一起涨价？说白了，这刀只砍英格兰，苏格兰反而赢麻了！我是做高端留学规划9年的李颖博士。刚帮大家扒完英国政府官网最新落地方案。先别被网传消息吓慌了，咱一层层剥开看。",
      "先看第一层：这税到底怎么收？很多人以为，是办签证时直接扣咱们925镑。错啦！按英国官网规定，这笔钱是向大学收的。时间卡在2028年8月1日正式生效。只要你在英格兰高校读书，按人头收925镑一年。折合人民币差不多9000块，还会随通胀上涨。不过政府留了个小口子：每校前220名国际生免税。说白了，就是保护小规模专业院校。官网最新测算，首年要收走约4.45亿英镑。比去年媒体猜的3.3亿镑足足高了一大截！那收上去的钱干嘛呢？全拿去补贴英国本土困难学生的助学金了。",
      "听到这儿，聪明人可能要问了：“老师，向大学收税，关我学生啥事？”哎，问到点上了！这就到了第二层：算大学的账！这事儿就好比一家全国连锁餐厅。老板突然通知，以后每来一桌外地客人，门店交一笔服务税。你猜店长会自己咬牙吞了这笔钱吗？绝对不可能！看看英国高校现在的家底就明白了。英国监管机构OfS报告显示，40%的英国大学在亏钱！其中43所学校，已经连续三年财政赤字了。咱拿曼彻斯特大学算一笔明白账。曼大差不多有1.45万名国际生。刨掉免税的220人，一年要多掏1300多万英镑！你想啊，本来日子就紧巴，现在又凭空多出千万账单。大学只剩三条路：涨学费、砍奖学金，或者缩招。羊毛出在羊身上，最后大概率还是转嫁到学费里。",
      "这还没完，第三层才是真正的反转！前面我为什么说苏格兰大学赢麻了？因为英国的高等教育是分地区自治管理的。这笔925镑留学生税，只收英格兰地区！苏格兰、威尔士和北爱尔兰，全都不在征收范围！苏格兰政府已经明确表态，不跟进收这个税。还是刚才那家连锁餐厅。英格兰门店集体加服务费，隔壁苏格兰门店一分不加。客人会往哪儿跑？像爱丁堡、格拉斯哥这类苏格兰名校，性价比瞬间拉满！不过咱也得泼盆冷水，别光顾着乐。如果申请人都往苏格兰挤，未来门槛肯定也会水涨船高。",
      "而且，想留英找工作的同学，还有个时间红线。听晕没关系，咱就抓一个官网最新截止日！按英国移民局HC 1333新规，工签也要变短了。2027年1月1日起递交毕业生工签，从2年缩成18个月。注意啊，卡的是你网上递签付费那天，不是毕业那天！博士毕业不受影响，依然给满3年。你想啊，英国大厂招聘动辄3到6个月。工签少半年，容错率直接少一半！",
      "那讲到第四层，咱们普通家庭到底怎么破局？我带了9年学生，见过太多盲目追排名的教训。之前有位同学，花四五十万读UCL传媒硕士。回国做运营月薪8000，算下来真不划算。但也有双非均分82的同学，卡准降分窗口进了利兹传媒。所以面对这波新政，记住三条实操策略就够了！第一，卡准免税窗口期。26Fall和27Fall入学，正好避开2028年加税落地。目标在英格兰的家庭，规划和语言别再拖了。第二，选校别只盯英格兰，把苏格兰拉进备选池。爱丁堡的计算机和生物、格拉斯哥的商科都很能打。第三，选校先算就业账，别光看QS数字。同样是QS前百，回国认可度、本土口碑和开销差得很远。",
      "我把QS 50到100英国大学的五维度对比表整理好了。里面写清了回国认可度、本土口碑、性价比和治安排序。准备申英国又拿不准的同学，评论区留你的预算和均分。记住，政策越变，越拼谁提前看懂规则！"
    ]
  },
  {
    id: "multi_entity_comparison",
    name: "多主体或多国横向对比",
    bestFor: "围绕同一个申请决定横评院校、国家、专业或路径。",
    xiaolinRef: "029 外汇四大玩家",
    stages: ["抛出统领全局的问题", "分出3至5个主体", "每个主体配鲜明标签与一个高记忆点案例", "总结共通规律"],
    tagline: "把不同选择放在一张表里",
    exampleTitle: "三所英国大学，哪一所该进你的选校表？",
    exampleMeta: "英国选校 · 预算与专业",
    exampleParagraphs: [
      "同样挑英国学校，一年预算能差出二十多万？其实先写下想学什么，表里的顺序就会变。",
      "先看华威。瞄着商科的家庭可以先翻WBS的课程，再算一年四十五到五十万元的开支。学费和生活费都得往里放。",
      "换到爱丁堡，目标如果是计算机或生物，那张课程表就更值得细看。就像看配料表，项目名字差不多，里面的课能差很远。",
      "再看伦敦国王学院。人文社科是它的看点，可住在伦敦，一年开支可能到七十万元。拿这笔钱和华威的预算放在一起，再问一句，哪门课值得这份差价？"
    ]
  }
];

export const HOOK_TYPES: HookType[] = [
  {
    id: "counterintuitive_data",
    name: "反常识数据或价差暴击",
    template: "你以为【常识A】？其实【极端反差数据B】！连零头都不到！",
    psychology: "用直觉与可核验数字的冲突制造认知失调。",
    xiaolinExample: "005 面霜差价1700，关税不到10元"
  },
  {
    id: "escalating_anomalies",
    name: "三连反常层叠",
    template: "【事件A】已经很离谱了，更奇怪的是【反常B】，最离谱的是【反常C】！",
    psychology: "连续抬高悬念，让听众想找到能同时解释三件事的原因。",
    xiaolinExample: "007 五厂罚35亿，拼多多独罚15亿，京东违规最多却罚得少，罚完股价没跌"
  },
  {
    id: "extreme_scene",
    name: "极奢或极端画面定格",
    template: "【时间/地点】发生了魔幻一幕：【具象视觉细节】……你能想到这背后竟然是【反转真相】吗？",
    psychology: "先给出看得见的动作，把听众拉进现场再揭示反转。",
    xiaolinExample: "001 布兰妮从蛋糕里蹦出，一晚花数百万"
  },
  {
    id: "lived_pain",
    name: "痛点、社死或恐慌代入",
    template: "你有没有遇到过/想过一个问题：【具体生活场景】？这真不是段子，刚刚发生了……",
    psychology: "把宏观问题换成听众马上可能碰到的具体麻烦。",
    xiaolinExample: "003 选金融却分不清投行、券商和基金"
  },
  {
    id: "public_figure_reversal",
    name: "顶流八卦与人物落差",
    template: "昔日风光无限的【顶流人物/巨头】，如今竟然【惨烈/荒诞现状】！",
    psychology: "用熟悉人物的身份与处境反差降低进入门槛。",
    xiaolinExample: "004 默多克防邓文迪、贾跃亭甩20亿债"
  },
  {
    id: "interactive_quiz",
    name: "互动测验与盲猜破冰",
    template: "来考你个问题/猜一下：【具体却容易答错的日常现象】，给你1秒钟思考……",
    psychology: "给出看似简单却难以答准的问题，触发答题欲。",
    xiaolinExample: "006 1秒分清英国、大不列颠与英格兰"
  },
  {
    id: "conclusion_first",
    name: "结论前置或权威对立",
    template: "【热点问题】到底怎么回事？我不卖关子，一句话核心本质就是【锋利结论】！",
    psychology: "前三句就给出判断或摆出观点冲突，让听众带着为什么往下听。",
    xiaolinExample: "012 恒大2万亿债，一句话就是太会借钱"
  }
];

export const BRIDGE_TYPES: BridgeType[] = [
  {
    id: "one_sentence_diagnosis",
    name: "一句话缩骨定性",
    solvesFlaw: "钩子抛得热闹，结论却放得太晚。",
    logic: "在三秒内用大白话给乱象定性，留下它究竟怎么发生的悬念。",
    xiaolinExample: "001 复杂手段合伙做一件简单的事：偷钱"
  },
  {
    id: "challenge_first_guess",
    name: "破除浅层误解",
    solvesFlaw: "听众以为自己早已知道答案。",
    logic: "说出最直观解释，立即指出它解释不了的细节。",
    xiaolinExample: "036 迪拜靠石油？那你就草率了，占比不到1%"
  },
  {
    id: "hidden_connection",
    name: "八竿子打不着的暗线串联",
    solvesFlaw: "新闻八卦和深度主题之间缺少因果联系。",
    logic: "找出两件看似无关的事共同指向的机制，让钩子自然引出主题。",
    xiaolinExample: "066 马斯克和特朗普争吵与穆迪降级，连着同一个法案"
  },
  {
    id: "promise_framework",
    name: "先抛极简工具或框架承诺",
    solvesFlaw: "听众预期干货复杂枯燥而划走。",
    logic: "交代听完能带走的公式或阶段框架。",
    xiaolinExample: "003 从1.0到5.0聊明白金融"
  },
  {
    id: "source_work",
    name: "替你啃完厚材料",
    solvesFlaw: "听众看不出继续听能省下什么功夫。",
    logic: "以实际完成的阅读和梳理交代内容价值。",
    xiaolinExample: "002 看了上百种洗钱方法和上百个案例"
  },
  {
    id: "enter_sandbox",
    name: "立刻扔进极简沙盘",
    solvesFlaw: "用定义强行转入科普。",
    logic: "直接让人物在日常场景里行动，边看过程边理解。",
    xiaolinExample: "013 奶茶国和隔壁奶牛国演关税"
  }
];

export const KNOWLEDGE_BASE_CATEGORIES: KnowledgeCategory[] = [
  {
    id: "liying_scripts",
    name: "李颖留学稿件文档修改",
    fileCount: 147,
    status: "ready_for_sync",
    subfolders: ["拍摄稿件", "文稿整合"],
    files: [
      "拍摄稿件/AI等敏感专业留学避坑指南.docx",
      "拍摄稿件/STEM 敏感专业留学避坑指南上.docx",
      "拍摄稿件/STEM专业 留学避坑指南下.docx",
      "拍摄稿件/Top-up之后的留学主申地区选择.docx",
      "拍摄稿件/修改版 中美贸易战再加码，对美国留学的影响.docx",
      "拍摄稿件/今天要探讨的是一个正在悄然改变流行格局的现象海外大学的财政危机.docx",
      "文稿整合/12.10改稿-美本申请越来越难.docx",
      "文稿整合/12.11改稿 英国留学生税.docx",
      "文稿整合/12.12改稿 中国教育部发声.docx",
      "文稿整合/12.12改稿南洋理工扩招.docx",
      "文稿整合/12.18港大改稿.docx",
      "文稿整合/1定稿 澳洲留学硕士学制对比（1年制）.docx"
    ]
  },
  {
    id: "essay_archive",
    name: "文书存档",
    fileCount: 0,
    status: "pending_import",
    subfolders: ["留学文书/cv", "留学文书/rl", "留学文书/英国", "留学文书/美国", "留学文书/加拿大", "留学文书/港新"],
    files: []
  },
  {
    id: "study_library",
    name: "留学资料库",
    fileCount: 0,
    status: "pending_import",
    subfolders: ["留学国家资料", "留学择校表", "留学院校排名表"],
    files: []
  },
  {
    id: "consultant_training",
    name: "顾问培训",
    fileCount: 0,
    status: "pending_import",
    subfolders: [
      "专升硕项目",
      "合作院校整理",
      "国内外合作办学项目",
      "文件Sample",
      "新加坡学习",
      "澳洲学习",
      "爱尔兰学习",
      "申请专业领域",
      "留学资料",
      "留学顾问",
      "美国学习",
      "英国学习",
      "资料文件",
      "院校排名",
      "香港"
    ],
    files: []
  }
];

function paragraphs(texts: string[], labels: string[]): ScriptParagraph[] {
  return texts.map((text, index) => ({
    id: "p" + (index + 1),
    label: labels[index],
    text,
    locked: index === 0,
  }));
}

const levyScript = ARCHITECTURES.find(item => item.id === "onion_four_layers")!.exampleParagraphs;
const researchScript = ARCHITECTURES.find(item => item.id === "evolution_blocks")!.exampleParagraphs;
const visaScript = [
  "同样申澳洲学生签证，怎么排进了三条队？关键看院校年度国际新生配额用到了哪一步。咱拿排队取号打个比方。",
  "把学校想成三个窗口。按本地资料里的MD115口径，使用率不到80%排第一档，80%到115%是第二档，超过115%进第三档。看的是学校这块牌子。",
  "博士、研究型硕士等还有优先安排。轮到你时，先看申请类别，再核对所申院校和递签时的规则。",
  "队伍走得慢，不能由此推算拒签。把递签、开课和最晚报到日画在一条线上，时间紧就提前问学校报到安排。",
];

export const PRESET_TOPICS: PresetTopic[] = [
  {
    id: "uk-levy", title: "英国925镑留学生税",
    defaultCountries: ["UK"], defaultSchools: ["manchester", "edinburgh"],
    defaultAudienceIds: ["budget", "masters"], recommendedArchId: "onion_four_layers",
    officialFindings: [
      { domain: "gov.uk", url: "https://www.gov.uk/", summary: "2028年8月起，英格兰高校按国际学生人数缴费，每人每年925英镑，每校前220人豁免。", conflictNote: "V1 稿引用首年4.45亿英镑，本地事实表保留此前约3.3亿英镑的估算。" },
      { domain: "officeforstudents.org.uk", url: "https://www.officeforstudents.org.uk/", summary: "本地材料援引 OfS 数据，40%的高校出现赤字，43所连续三年赤字。", conflictNote: "高校税负与学生未来学费属于不同口径。" },
    ],
    openingOptions: [
      { id: "levy-1", hookId: "counterintuitive_data", bridgeId: "source_work", text: levyScript[0] },
      { id: "levy-2", hookId: "interactive_quiz", bridgeId: "challenge_first_guess", text: "曼大和爱丁堡，哪所要交这笔925镑？看税单上的地区，两家的账就分开了。" },
      { id: "levy-3", hookId: "lived_pain", bridgeId: "enter_sandbox", text: "明年学费要多备925镑吗？把大学想成一家店，先看看这张账单寄给谁。" },
    ],
    paragraphs: paragraphs(levyScript, ["开头与承接桥", "第一层·政策表面", "第二层·比喻沙盘", "第三层·深层反转", "呼吸阀·工签红线", "第四层·实操破局", "结尾轻互动"]),
  },
  {
    id: "au-md115", title: "澳洲MD115签证审批分层",
    defaultCountries: ["AU"], defaultSchools: ["unimelb", "usyd"],
    defaultAudienceIds: ["jobs"], recommendedArchId: "ideal_model_plus_friction",
    officialFindings: [
      { domain: "homeaffairs.gov.au", url: "https://immi.homeaffairs.gov.au/", summary: "MD115按院校年度国际新生配额使用率划分境外500类签证的审理优先级，部分申请类别优先。", conflictNote: "优先级影响处理顺序，不能据此推算签证结果。" },
    ],
    openingOptions: [
      { id: "md-1", hookId: "interactive_quiz", bridgeId: "enter_sandbox", text: visaScript[0] },
      { id: "md-2", hookId: "lived_pain", bridgeId: "challenge_first_guess", text: "同学拿到签证了，你的还在排队？先看院校那条队，再看自己的签证类别。" },
      { id: "md-3", hookId: "counterintuitive_data", bridgeId: "promise_framework", text: "80%和115%，这两个数字怎么影响澳洲递签？画三条队，一眼就能看明白。" },
    ],
    paragraphs: paragraphs(visaScript, ["开头与承接桥", "三档排队", "优先类别", "入学时间表"]),
  },
  {
    id: "ukri", title: "英国UKRI砸92亿英镑科研与申博机会",
    defaultCountries: ["UK"], defaultSchools: ["oxford", "ucl"],
    defaultAudienceIds: ["research"], recommendedArchId: "evolution_blocks",
    officialFindings: [
      { domain: "ukri.org", url: "https://www.ukri.org/", summary: "本地资料列2026–27至2029–30四年合计386亿英镑，首年92亿英镑，涵盖博士培养与多个科研方向。", conflictNote: "机构预算与具体项目可向申请人提供的资助需要分别核对。" },
    ],
    openingOptions: [
      { id: "ukri-1", hookId: "counterintuitive_data", bridgeId: "promise_framework", text: researchScript[0] },
      { id: "ukri-2", hookId: "interactive_quiz", bridgeId: "challenge_first_guess", text: "猜猜这92亿里，哪笔能付你的博士学费？先翻项目页，找到资助对象那一行。" },
      { id: "ukri-3", hookId: "lived_pain", bridgeId: "hidden_connection", text: "土木硕士想读城市规划博士，怎么跟导师开口？从自己做过的基建数据说起。" },
    ],
    paragraphs: paragraphs(researchScript, ["开头与承接桥", "预算方向", "课题匹配", "申请材料"]),
  },
];

export const INITIAL_HISTORY_SCRIPTS: HistoryScript[] = [
  ...PRESET_TOPICS.map((topic, index) => ({
    id: topic.id, title: topic.title, country: topic.defaultCountries[0],
    updatedAt: ["2026-12-12", "2026-12-11", "2026-12-10"][index],
    architectureId: topic.recommendedArchId, paragraphs: topic.paragraphs,
  })),
  {
    id: "leeds-media", title: "均分82获利兹传媒录取", country: "UK",
    updatedAt: "2026-12-09", architectureId: "detective_flashback",
    paragraphs: paragraphs(ARCHITECTURES.find(item => item.id === "detective_flashback")!.exampleParagraphs, ["开头", "背景", "实践材料", "回扣"]),
  },
];

export const SAMPLE_BAD_DRAFT = "大家好，今天我们来聊聊留学申请。首先，我们可以从多个层面为申请人赋能。其次，值得一提的是，我们有内部名额，100%保录。综上所述，想稳进名校就加我微信。";
