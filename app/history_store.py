"""本地历史文稿与逐版正文快照。"""

import json
import os
import time
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import RLock

from pydantic import BaseModel, Field, model_serializer


class StoredParagraph(BaseModel):
    id: str
    label: str
    text: str
    locked: bool = False


class StoredOfficialFinding(BaseModel):
    domain: str
    url: str
    summary: str
    conflictNote: str = ""


class StoredScriptVersion(BaseModel):
    version: int
    label: str
    createdAt: str
    paragraphs: list[StoredParagraph]


class KnowledgeSource(BaseModel):
    title: str
    sentence: str
    kind: str | None = None
    grade: str | None = None
    note: str | None = None
    url: str | None = None

    @model_serializer(mode="wrap")
    def _serialize(self, handler):
        data = handler(self)
        return {k: v for k, v in data.items() if k in ("title", "sentence") or v}


class ClaimWarning(BaseModel):
    type: str
    sentence: str
    message: str


class StoredScriptRecord(BaseModel):
    knowledgeSources: list[KnowledgeSource] = Field(default_factory=list)
    claimWarnings: list[ClaimWarning] = Field(default_factory=list)
    id: str
    title: str
    topic: str = ""
    country: str = "英国"
    countries: list[str] = Field(default_factory=list)
    schools: list[str] = Field(default_factory=list)
    audience: str = "留学申请学生及家长"
    architectureId: str = "onion_four_layers"
    stylePackId: str = "xiaolin"
    stylePackName: str = ""
    ipProfileId: str = ""
    ipAccessVersion: int = 0
    evidenceVersion: str = ""
    canEdit: bool = False
    canExport: bool = False
    tenantId: str = "default"
    industryId: str = "study_abroad"
    updatedAt: str = ""
    currentVersion: int = 1
    versions: list[StoredScriptVersion] = Field(default_factory=list)
    paragraphs: list[StoredParagraph] = Field(default_factory=list)
    officialFindings: list[StoredOfficialFinding] = Field(default_factory=list)
    criticScore: int = 100
    criticPassed: bool = True
    modeUsed: str = "mock"
    costCny: float | None = None
    ownerKey: str = ""
    ownerName: str = ""


def _benchmark() -> StoredScriptRecord:
    sections = [
        ("开头与承接桥", "英国官宣每人每年收925镑留学生税！你以为全英国大学都要一起涨价？说白了，这刀只砍英格兰，苏格兰反而赢麻了！我是做高端留学规划9年的李颖博士。刚帮大家扒完英国政府官网最新落地方案。先别被网传消息吓慌了，咱一层层剥开看。"),
        ("第一层·政策表面", "先看第一层：这税到底怎么收？很多人以为，是办签证时直接扣咱们925镑。错啦！按英国官网规定，这笔钱是向大学收的。时间卡在2028年8月1日正式生效。只要你在英格兰高校读书，按人头收925镑一年。折合人民币差不多9000块，还会随通胀上涨。不过政府留了个小口子：每校前220名国际生免税。说白了，就是保护小规模专业院校。官网最新测算，首年要收走约4.45亿英镑。比去年媒体猜的3.3亿镑足足高了一大截！那收上去的钱干嘛呢？全拿去补贴英国本土困难学生的助学金了。"),
        ("第二层·比喻沙盘", "听到这儿，聪明人可能要问了：“老师，向大学收税，关我学生啥事？”哎，问到点上了！这就到了第二层：算大学的账！这事儿就好比一家全国连锁餐厅。老板突然通知，以后每来一桌外地客人，门店交一笔服务税。你猜店长会自己咬牙吞了这笔钱吗？绝对不可能！看看英国高校现在的家底就明白了。英国监管机构OfS报告显示，40%的英国大学在亏钱！其中43所学校，已经连续三年财政赤字了。咱拿曼彻斯特大学算一笔明白账。曼大差不多有1.45万名国际生。刨掉免税的220人，一年要多掏1300多万英镑！你想啊，本来日子就紧巴，现在又凭空多出千万账单。大学只剩三条路：涨学费、砍奖学金，或者缩招。羊毛出在羊身上，最后大概率还是转嫁到学费里。"),
        ("第三层·深层反转", "这还没完，第三层才是真正的反转！前面我为什么说苏格兰大学赢麻了？因为英国的高等教育是分地区自治管理的。这笔925镑留学生税，只收英格兰地区！苏格兰、威尔士和北爱尔兰，全都不在征收范围！苏格兰政府已经明确表态，不跟进收这个税。还是刚才那家连锁餐厅。英格兰门店集体加服务费，隔壁苏格兰门店一分不加。客人会往哪儿跑？像爱丁堡、格拉斯哥这类苏格兰名校，性价比瞬间拉满！不过咱也得泼盆冷水，别光顾着乐。如果申请人都往苏格兰挤，未来门槛肯定也会水涨船高。"),
        ("呼吸阀·工签红线", "而且，想留英找工作的同学，还有个时间红线。听晕没关系，咱就抓一个官网最新截止日！按英国移民局HC 1333新规，工签也要变短了。2027年1月1日起递交毕业生工签，从2年缩成18个月。注意啊，卡的是你网上递签付费那天，不是毕业那天！博士毕业不受影响，依然给满3年。你想啊，英国大厂招聘动辄3到6个月。工签少半年，容错率直接少一半！"),
        ("第四层·实操破局", "那讲到第四层，咱们普通家庭到底怎么破局？我带了9年学生，见过太多盲目追排名的教训。之前有位同学，花四五十万读UCL传媒硕士。回国做运营月薪8000，算下来真不划算。但也有双非均分82的同学，卡准降分窗口进了利兹传媒。所以面对这波新政，记住三条实操策略就够了！第一，卡准免税窗口期。26Fall和27Fall入学，正好避开2028年加税落地。目标在英格兰的家庭，规划和语言别再拖了。第二，选校别只盯英格兰，把苏格兰拉进备选池。爱丁堡的计算机和生物、格拉斯哥的商科都很能打。第三，选校先算就业账，别光看QS数字。同样是QS前百，回国认可度、本土口碑和开销差得很远。"),
        ("结尾轻互动", "我把QS 50到100英国大学的五维度对比表整理好了。里面写清了回国认可度、本土口碑、性价比和治安排序。准备申英国又拿不准的同学，评论区留你的预算和均分。记住，政策越变，越拼谁提前看懂规则！"),
    ]
    return StoredScriptRecord(
        id="seed-uk-925-v1", title="英国925镑留学生税：苏格兰为何反而赢麻了",
        topic="英国925镑留学生税", countries=["UK"], schools=["manchester", "edinburgh"],
        paragraphs=[
            StoredParagraph(id=f"p{i}", label=label, text=text, locked=i == 1)
            for i, (label, text) in enumerate(sections, 1)
        ],
        officialFindings=[StoredOfficialFinding(
            domain="gov.uk", url="https://www.gov.uk/",
            summary="2028年8月起，英格兰高校按国际学生人数缴费，每人每年925英镑，每校前220人豁免。",
            conflictNote="V1 稿引用首年4.45亿英镑，本地事实表保留此前约3.3亿英镑的估算。",
        )],
    )


class HistoryStore:
    _lock = RLock()

    def __init__(self, path: Path | None = None, seed_if_empty: bool = True):
        self.path = path or Path(os.getenv("SCRIPTGEN_HISTORY_PATH") or ".local_data/history_scripts.json")
        with self._lock:
            if seed_if_empty and not self.path.exists():
                self.upsert_script(_benchmark(), "V1 标杆口播")

    def _read(self) -> list[StoredScriptRecord]:
        if not self.path.exists():
            return []
        return [StoredScriptRecord.model_validate(item)
                for item in json.loads(self.path.read_text(encoding="utf-8"))]

    def _write(self, records: list[StoredScriptRecord]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        stream = NamedTemporaryFile(mode="w", dir=self.path.parent, encoding="utf-8", delete=False)
        temp = Path(stream.name)
        try:
            with stream:
                json.dump([r.model_dump() for r in records], stream, ensure_ascii=False, indent=2)
            for attempt in range(5):
                try:
                    temp.replace(self.path)
                    break
                except PermissionError:
                    if attempt == 4:
                        raise
                    time.sleep(0.02 * (attempt + 1))
        finally:
            temp.unlink(missing_ok=True)

    def list_scripts(self) -> list[StoredScriptRecord]:
        with self._lock:
            return sorted(self._read(), key=lambda r: r.updatedAt, reverse=True)

    def get_script(self, script_id: str) -> StoredScriptRecord | None:
        with self._lock:
            return next((r for r in self._read() if r.id == script_id), None)

    def import_legacy(self, record: StoredScriptRecord):
        with self._lock:
            records = self._read()
            previous = next((row for row in records if row.id == record.id), None)
            if previous and previous != record:
                raise ValueError("历史文稿已存在，未覆盖")
            if not previous:
                self._write([record, *records])

    def save_owned(self, record: StoredScriptRecord, owner: str, name: str, team: str) -> StoredScriptRecord:
        # 归属校验和落盘在同一临界区，防止两个首次保存并发抢占相同 ID。
        with self._lock:
            existing = self.get_script(record.id)
            if existing and (existing.ownerKey != owner or existing.tenantId != team):
                raise PermissionError
            return self.upsert_script(record.model_copy(update={
                "ownerKey": owner, "ownerName": name, "tenantId": team,
                "canEdit": False, "canExport": False,
            }))

    def delete_owned(self, script_id: str, owner: str, team: str) -> bool:
        with self._lock:
            existing = self.get_script(script_id)
            if not existing:
                return False
            if existing.ownerKey != owner or existing.tenantId != team:
                raise PermissionError
            return self.delete_script(script_id)

    def upsert_script(self, record: StoredScriptRecord,
                      version_label: str | None = None) -> StoredScriptRecord:
        with self._lock:
            records = self._read()
            prior = next((r for r in records if r.id == record.id), None)
            versions = list(prior.versions) if prior else []
            number = prior.currentVersion if prior else 0
            now = datetime.now().strftime("%Y-%m-%d %H:%M")
            if prior is None or record.paragraphs != prior.paragraphs:
                number += 1
                versions.append(StoredScriptVersion(
                    version=number, label=version_label or f"V{number}", createdAt=now,
                    paragraphs=record.paragraphs,
                ))
            saved = record.model_copy(update={
                "currentVersion": number,
                "updatedAt": now,
                "versions": versions,
                "ownerKey": record.ownerKey or (prior.ownerKey if prior else ""),
                "ownerName": record.ownerName or (prior.ownerName if prior else ""),
            }, deep=True)
            self._write([saved, *(r for r in records if r.id != saved.id)])
            return saved

    def delete_script(self, script_id: str) -> bool:
        with self._lock:
            records = self._read()
            keep = [r for r in records if r.id != script_id]
            if len(keep) == len(records):
                return False
            self._write(keep)
            return True
