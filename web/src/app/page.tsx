"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { AuditLogView } from "@/components/audit-log-view";
import { AuthLoginCard } from "@/components/auth-login-card";
import { ArchitectureDrawer, CreateStudio } from "@/components/create-studio";
import { DisassemblyStudioView } from "@/components/disassembly-studio-view";
import { MaterialsView } from "@/components/materials-view";
import { JobsView } from "@/components/jobs-view";
import { HistoryView } from "@/components/history-view";
import { KnowledgeBaseView } from "@/components/knowledge-base-view";
import { MemberAccountsView } from "@/components/member-accounts-view";
import { MyRulesDrawer } from "@/components/my-rules-drawer";
import { RulesAdminView } from "@/components/rules-admin-view";
import { WorkbenchShell, type NavPageId, type WorkbenchDestination } from "@/components/workbench-shell";
import { deleteHistory, fetchPendingCounts, fetchHealth, fetchHistory, fetchHistoryDetail, fetchKbCategories, fetchMeta, bindAccount,
  loginMember, saveHistory, switchToMember, type ApiMode, type BatchJobResponse, type HealthResponse, type KBOverview,
  type StoredScriptRecordPayload, type StylePackMeta, type StyleProfileMeta } from "@/lib/api-client";
import type { DynamicRedlineConfig } from "@/lib/redline-checker";
import {
  ARCHITECTURES, type Architecture, type Country, type HistoryScript,
} from "@/data/preview-data";

function identity(health: Pick<HealthResponse, "team_id" | "account_id" | "membership_version">) {
  return health.account_id ? [health.team_id, health.account_id, health.membership_version].join("/") : "";
}

export default function WorkbenchPage() {
  const [isAdmin, setIsAdmin] = useState(false);
  const [clientIp, setClientIp] = useState("");
  const [operatorName, setOperatorName] = useState("");
  const [mounted, setMounted] = useState(false);

  const accountDialog = useRef<HTMLDialogElement>(null);
  const [accountSwitchOpen, setAccountSwitchOpen] = useState(false);

  const [authenticatedMember, setAuthenticatedMember] = useState(false);
  const [memberLoginUser, setMemberLoginUser] = useState("");
  const [memberLoginPass, setMemberLoginPass] = useState("");
  const [memberLoginError, setMemberLoginError] = useState("");
  const [authChecked, setAuthChecked] = useState(false);
  const [currentIp, setCurrentIp] = useState("general_creator");
  const [accountKey, setAccountKey] = useState("");
  const accountRef = useRef<string | null>(null);
  const mustLogIn = !authenticatedMember || !accountKey;

  const [switchingAccount, setSwitchingAccount] = useState(false);

  const [apiConnected, setApiConnected] = useState(false);
  const [hasGeminiKey, setHasGeminiKey] = useState(false);
  const [activeModel, setActiveModel] = useState<string>("gemini-4-hydrogen-medium");
  const [apiMode, setApiMode] = useState<ApiMode>("auto");
  const [countries, setCountries] = useState<Country[]>();
  const [styleProfiles, setStyleProfiles] = useState<StyleProfileMeta[]>();
  const [stylePacks, setStylePacks] = useState<StylePackMeta[]>([]);
  const [dynamicRedlineConfig, setDynamicRedlineConfig] = useState<DynamicRedlineConfig | null>(null);
  const [schoolsCount, setSchoolsCount] = useState(0);
  const [activePage, setActivePage] = useState<NavPageId>("create");
  const currentPage = useRef(activePage);
  const historyRequest = useRef(0);
  const knowledgeRequest = useRef(0);
  const epoch = useRef(0);
  const [profileNames, setProfileNames] = useState<Record<string, string>>({});
  const canLeaveStudio = useRef<() => boolean>(() => true);
  const [currentCreateStep, setCurrentCreateStep] = useState(0);
  const [activeKnowledgeCategoryId, setActiveKnowledgeCategoryId] = useState<string>();
  const [activeKnowledgeFile, setActiveKnowledgeFile] = useState<string>();
  const [pendingCount, setPendingCount] = useState(0);
  const [kbOverview, setKbOverview] = useState<KBOverview | null>(null);
  const [knowledgeVisit, setKnowledgeVisit] = useState(0);
  const [historyScripts, setHistoryScripts] = useState<StoredScriptRecordPayload[]>([]);
  const previewDialog = useRef<HTMLDialogElement>(null);
  const [preview, setPreview] = useState<HistoryScript | null>(null);
  const [resume, setResume] = useState<BatchJobResponse | null>(null);
  const [loadedScript, setLoadedScript] = useState<HistoryScript | null>(null);
  const [createResetSignal, setCreateResetSignal] = useState(0);
  // 跨页面联动信号：由拆解工坊「去写稿」触发，带递增 serial 以便重复选中同一风格包时仍能生效
  const [requestedStylePack, setRequestedStylePack] = useState<{ packId: string; serial: number } | null>(null);
  const [architecture, setArchitecture] = useState<Architecture | null>(null);
  const [myRulesOpen, setMyRulesOpen] = useState(false);
  const [toast, setToast] = useState<{ message: string } | null>(null);

  useEffect(() => { currentPage.current = activePage; }, [activePage]);

  const changeIdentity = useCallback((key: string) => {
    const initial = accountRef.current === null;
    bindAccount(key.split("/")[1] || "");
    setPreview(null);
    setPendingCount(0);
    accountRef.current = key;
    setAccountKey(key);
    if (initial) return;
    canLeaveStudio.current = () => true;
    epoch.current++;
    historyRequest.current++;
    knowledgeRequest.current++;
    setResume(null);
    setLoadedScript(null);
    setRequestedStylePack(null);
    setHistoryScripts([]);
    setStylePacks([]);
    setStyleProfiles(undefined);
    setMemberLoginUser("");
    setMemberLoginPass("");
    setAccountSwitchOpen(false);
    setDynamicRedlineConfig(null);
    setKbOverview(null);
    setCurrentIp("general_creator");
    setProfileNames({});
    setArchitecture(null);
    setActiveKnowledgeCategoryId(undefined);
    setActiveKnowledgeFile(undefined);
    setMyRulesOpen(false);
    setCurrentCreateStep(0);
    setCreateResetSignal(value => value + 1);
    setActivePage("create");
    setToast(null);
  }, []);

  const refreshHistory = useCallback(async () => {
    const request = ++historyRequest.current;
    try {
      const history = await fetchHistory();
      if (request === historyRequest.current) setHistoryScripts(history);
    } catch { /* 下次同步时重试，保留当前文稿。 */ }
  }, []);

  const refreshCounts = useCallback(async () => {
    const generation = epoch.current;
    try {
      const { pending, unclaimed } = await fetchPendingCounts();
      if (generation === epoch.current) setPendingCount(pending + unclaimed);
    } catch { /* 重连时再同步 */ }
  }, []);

  const refreshKnowledge = useCallback(async () => {
    const request = ++knowledgeRequest.current;
    try {
      const overview = await fetchKbCategories();
      if (request === knowledgeRequest.current) setKbOverview(overview);
    } catch { /* 下次同步时重试，保留当前知识库。 */ }
  }, []);

  useEffect(() => {
    if (isAdmin && accountKey) void refreshCounts();
  }, [isAdmin, accountKey, activePage, refreshCounts]);

  const refreshMeta = useCallback(async () => {
    try {
      const generation = epoch.current;
      const meta = await fetchMeta();
      if (generation !== epoch.current) return;
      setCountries(meta.countries);
      if (meta.style_profiles) setStyleProfiles(meta.style_profiles);
      if (meta.style_packs) setStylePacks(meta.style_packs);
      setDynamicRedlineConfig({
        numeric_limits: meta.numeric_limits,
        ban_word_lists: meta.dynamic_ban_words,
      });
    } catch { /* 下次同步时重试 */ }
  }, []);

  useEffect(() => {
    if (preview) previewDialog.current?.showModal();
  }, [preview]);

  useEffect(() => {
    if (accountSwitchOpen && !mustLogIn && accountDialog.current && !accountDialog.current.open) {
      accountDialog.current.showModal();
    }
  }, [accountSwitchOpen, mustLogIn]);

  useEffect(() => {
    setMounted(true);
    let active = true;
    let connected = false;
    let syncing = false;
    async function syncConnection() {
      if (syncing || document.visibilityState !== "visible") return;
      syncing = true;
      const generation = epoch.current;
      try {
        const health = await fetchHealth();
        if (!active || generation !== epoch.current) return;
        const key = identity(health);
        if (key !== accountRef.current) {
          changeIdentity(key);
          connected = false;
        }
        setApiConnected(true);
        const firstLoad = !connected;
        if (connected) {
          if (health.authenticated_member) void refreshHistory();
          if (health.is_admin && currentPage.current === "knowledge") void refreshKnowledge();
          if (!health.has_gemini_key) setApiMode("mock");
        } else {
          setSchoolsCount(health.schools_count);
          setApiMode(health.default_mode);
          if (health.is_admin) void refreshKnowledge();
          connected = true;
        }
        setHasGeminiKey(health.has_gemini_key);
        if (health.active_model) setActiveModel(health.active_model);
        setIsAdmin(Boolean(health.is_admin));

        setAuthenticatedMember(Boolean(health.authenticated_member));
        if (health.authenticated_member && health.operator_name) {
          setOperatorName(health.operator_name);
        }
        setClientIp(health.client_ip || "");
        if (!health.is_admin) {
          setKbOverview(null);
          setActivePage(page => page === "knowledge" || page === "audit" || page === "members" || page === "rules" ? "create" : page);
        }
        if (firstLoad && (health.authenticated_member)) {
          await Promise.all([refreshMeta(), refreshHistory()]);
        }
      } catch {
        if (!active || generation !== epoch.current) return;
        connected = false;
        historyRequest.current++;
        knowledgeRequest.current++;
        setIsAdmin(false);
        setActivePage(page => page === "knowledge" || page === "audit" || page === "members" || page === "rules" ? "create" : page);
        setApiConnected(false);
        setKbOverview(null);
      } finally {
        syncing = false;
        if (active) setAuthChecked(true);
      }
    }
    void syncConnection();
    const timer = window.setInterval(syncConnection, 8000);
    document.addEventListener("visibilitychange", syncConnection);
    return () => {
      active = false;
      historyRequest.current++;
      knowledgeRequest.current++;
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", syncConnection);
    };
  }, [changeIdentity, refreshMeta, refreshHistory, refreshKnowledge]);

  useEffect(() => {
    if (!toast) return;
    const timer = window.setTimeout(() => setToast(null), 2600);
    return () => window.clearTimeout(timer);
  }, [toast]);

  const notify = useCallback((message: string) => {
    setToast({ message });
  }, []);

  function openAccountSwitch() {
    if (switchingAccount) return;

    setMemberLoginPass("");
    setMemberLoginError("");

    setAccountSwitchOpen(true);
  }

  async function handleLogout() {
    if (switchingAccount || !canLeaveStudio.current()) return;
    setSwitchingAccount(true);
    try {
      await switchToMember();
      changeIdentity("");
      setAuthenticatedMember(false);
      setIsAdmin(false);
      setOperatorName("");
    } catch {
      notify("退出失败，请检查连接后重试");
    } finally {
      setSwitchingAccount(false);
    }
  }

  async function handleMemberPasswordLogin() {
    if (switchingAccount || !canLeaveStudio.current()) return;
    setSwitchingAccount(true);
    setMemberLoginError("");
    try {
      const res = await loginMember(memberLoginUser.trim(), memberLoginPass);
      const nextIsAdmin = Boolean(res.is_admin);
      const label = res.operator_name || res.username || "";
      changeIdentity(identity(res));
      setIsAdmin(nextIsAdmin);
      setAuthenticatedMember(true);
      setOperatorName(label);
      void refreshMeta();
      setMemberLoginPass("");

      setAccountSwitchOpen(false);
      void refreshHistory();
      if (nextIsAdmin) void refreshKnowledge();
      notify(nextIsAdmin ? "已登录管理员账号 · " + label : "已登录成员账号 · " + label);
    } catch (reason) {
      setMemberLoginError(reason instanceof Error ? reason.message : "成员账号登录失败");
    } finally {
      setSwitchingAccount(false);
    }
  }

  async function handleDeleteScript(script: HistoryScript) {
    try {
      const generation = epoch.current;
      const result = await deleteHistory(script.id);
      if (generation !== epoch.current) return;
      if (!result.deleted) {
        notify("删除失败，文稿记录未更新");
        return;
      }
      historyRequest.current++;
      setHistoryScripts(previous => previous.filter(item => item.id !== script.id));
      notify("已删除《" + script.title + "》");
    } catch (reason) {
      notify(reason instanceof Error ? reason.message : "删除失败，请重试");
    }
  }

  async function openScript(script: HistoryScript) {
    if (script.canEdit === false) {
      const generation = epoch.current;
      try {
        const detail = await fetchHistoryDetail(script.id);
        if (generation === epoch.current) setPreview(detail);
      } catch {
        if (generation === epoch.current) notify("文稿不存在或无权查看");
      }
      return;
    }
    if (!canLeaveStudio.current()) return;
    setRequestedStylePack(null);
    setCurrentCreateStep(2);
    setResume(null);
    setLoadedScript({ ...script });
    setActivePage("create");
  }

  function newScript() {
    if (!canLeaveStudio.current()) return;
    setRequestedStylePack(null);
    setCurrentCreateStep(0);
    setResume(null);
    setLoadedScript(null);
    setCreateResetSignal(value => value + 1);
    setActivePage("create");
  }

  async function saveScript(script: StoredScriptRecordPayload) {
    if (!apiConnected) throw new Error("连接中断，文稿尚未同步");
    const generation = epoch.current;
    const saved = await saveHistory(script);
    if (generation !== epoch.current) return;
    historyRequest.current++;
    setHistoryScripts(previous => [saved, ...previous.filter(item => item.id !== saved.id)]);
    notify("已同步到历史文稿");
  }

  function handleOpenPage(page: NavPageId, destination?: WorkbenchDestination) {
    switch (destination?.kind) {
      case "home":
        setActivePage("create");
        return;
      case "new":
        newScript();
        return;
      case "script": {
        const script = historyScripts.find(item => item.id === destination.id);
        if (script) openScript(script);
        return;
      }
      case "category": {
        const category = (kbOverview?.categories ?? []).find(item => item.id === destination.id);
        if (category) {
          setActiveKnowledgeCategoryId(category.id);
          setActiveKnowledgeFile(destination.file);
          setKnowledgeVisit(value => value + 1);
          notify(destination.file || category.name);
        }
        break;
      }
      case "architecture": {
        const match = ARCHITECTURES.find(item => item.id === destination.id);
        if (match) {
          setArchitecture(match);
          notify("已打开架构 · " + match.name);
        }
        break;
      }
    }
    if (!isAdmin && (page === "knowledge" || page === "audit" || page === "members" || page === "rules")) {
      return;
    }
    setActivePage(page);
    if (page === "history") void refreshHistory();
    if (page === "knowledge" && isAdmin) void refreshKnowledge();
  }

  const authCardSharedProps = {
    memberLoginUser, memberLoginPass, memberLoginError, switchingAccount,
    onChangeMemberUser: (value: string) => {
      setMemberLoginUser(value);
      if (memberLoginError) setMemberLoginError("");
    },
    onChangeMemberPass: (value: string) => {
      setMemberLoginPass(value);
      if (memberLoginError) setMemberLoginError("");
    },
    onSubmitMember: handleMemberPasswordLogin,
  };

  if (!authChecked) {
    return (
      <main className="wb-auth-screen" aria-busy="true">
        <div className="wb-auth-screen-bg" aria-hidden="true" />
      </main>
    );
  }

  if (mustLogIn) {
    return (
      <main className="wb-auth-screen" aria-label="登录工作台">
        <div className="wb-auth-screen-bg" aria-hidden="true" />
        <div className="wb-auth-screen-inner">
          <AuthLoginCard mode="fullscreen" canClose={false} {...authCardSharedProps} />
        </div>
        {toast && <div className="wb-toast" role="status">{toast.message}</div>}
      </main>
    );
  }

  return <WorkbenchShell pendingCount={isAdmin ? pendingCount : 0} key={accountKey} page={activePage} history={historyScripts} onNavigate={handleOpenPage}
    isAdmin={isAdmin} operatorName={mounted ? operatorName : ""} clientIp={clientIp}

    onOpenAccountSwitch={openAccountSwitch} onSwitchToMember={handleLogout}
    onOpenMyRules={() => setMyRulesOpen(true)}
    kbCategories={isAdmin ? kbOverview?.categories : undefined}
    apiConnected={apiConnected} hasGeminiKey={hasGeminiKey} apiMode={apiMode} activeModel={activeModel}
    schoolsCount={schoolsCount} onChangeApiMode={setApiMode}
    isHomeAtmosphere={activePage === "create" && currentCreateStep === 0}>
    <div hidden={activePage !== "create"}>
      <CreateStudio key={accountKey + (resume?.job_id ?? "")} resume={resume} accountKey={accountKey} canLeave={canLeaveStudio} onCurrentIp={setCurrentIp} onProfiles={setProfileNames} loadedScript={loadedScript} resetSignal={createResetSignal} requestedStylePack={requestedStylePack} countries={countries}
        styleProfiles={styleProfiles} stylePacks={stylePacks} dynamicRedlineConfig={dynamicRedlineConfig} isAdmin={isAdmin}
        operatorName={mounted ? operatorName : ""}
        apiConnected={apiConnected} apiMode={apiMode} activeModel={activeModel}
        recentScripts={[...historyScripts].sort((a, b) => b.updatedAt.localeCompare(a.updatedAt)).slice(0, 3)} onOpenHistoryScript={openScript}
        onOpenPage={handleOpenPage} onStepChange={setCurrentCreateStep}
        onSaveToHistory={saveScript} onRulesChanged={refreshMeta} onNotify={notify} />
    </div>
    {activePage === "materials" && <MaterialsView admin={isAdmin} accountId={accountKey.split("/")[1]}
      openFiles={() => handleOpenPage("knowledge")} onNotify={notify} onChanged={() => {
        void refreshHistory(); void refreshMeta(); if (isAdmin) void refreshCounts();
      }} />}
    {activePage === "jobs" && <JobsView admin={isAdmin} onResume={job => {
      if (!canLeaveStudio.current()) return;
      setLoadedScript(null);
      setRequestedStylePack(null);
      setResume(job);
      setCreateResetSignal(value => value + 1);
      setApiMode(job.mode_used);
      setActivePage("create");
    }} />}
    {activePage === "disassembly" && <DisassemblyStudioView stylePacks={stylePacks}
      accountId={accountKey.split("/")[1]} apiMode={apiMode} isAdmin={isAdmin} onStylePacksChanged={refreshMeta}
      onUseStylePack={packId => {
        if (!canLeaveStudio.current()) return;
        // 清空历史文稿上下文并切回创作首页，通知 CreateStudio 预选刚发布/点击的目标风格包
        setResume(null);
        setLoadedScript(null);
        setCurrentCreateStep(0);
        setRequestedStylePack(prev => ({ packId, serial: (prev?.serial ?? 0) + 1 }));
        setActivePage("create");
      }}
      onNotify={notify} />}
    {activePage === "knowledge" && isAdmin && <KnowledgeBaseView key={knowledgeVisit}
      initialCategoryId={activeKnowledgeCategoryId} initialFile={activeKnowledgeFile} onNotify={notify}
      accountId={accountKey.split("/")[1]} onChanged={() => { void refreshCounts(); void refreshKnowledge(); }}
      apiConnected={apiConnected} kbOverview={kbOverview} onKbOverviewChange={setKbOverview} />}
    <div hidden={activePage !== "history"}><HistoryView profiles={profileNames} key={accountKey} scripts={historyScripts} stylePacks={stylePacks}
      onEdit={openScript} onNew={newScript} onNotify={notify} onDelete={handleDeleteScript} /></div>
    {activePage === "rules" && isAdmin && <RulesAdminView onNotify={notify} onRulesChanged={refreshMeta} />}
    {activePage === "audit" && isAdmin && <AuditLogView onNotify={notify} />}
    {activePage === "members" && isAdmin && <MemberAccountsView onNotify={notify} />}
    <MyRulesDrawer key={currentIp} ipId={currentIp} ipName={profileNames[currentIp] || "当前 IP"} open={myRulesOpen} onClose={() => setMyRulesOpen(false)} onNotify={notify} onRulesChanged={refreshMeta} />
    {architecture && <ArchitectureDrawer architecture={architecture} onClose={() => setArchitecture(null)} />}
    {accountSwitchOpen && <dialog ref={accountDialog} className="wb-dialog wb-auth-dialog" aria-label="切换账号"
      onCancel={event => { event.preventDefault(); if (!switchingAccount) setAccountSwitchOpen(false); }}
      onClick={event => { if (event.target === event.currentTarget && !switchingAccount) setAccountSwitchOpen(false); }}>
      <AuthLoginCard mode="modal" canClose={true} onClose={() => setAccountSwitchOpen(false)} {...authCardSharedProps} />
    </dialog>}
    {preview && <dialog ref={previewDialog} className="wb-dialog" aria-label="文稿只读预览"
      style={{ width: "min(660px, 94vw)", maxHeight: "82dvh", padding: "28px" }}
      onClose={() => setPreview(null)}>
      <button type="button" className="wb-chip" style={{ float: "right" }} onClick={() => previewDialog.current?.close()}>关闭</button>
      <small>{preview.ownerName} · 只读</small>
      <h2>{preview.title}</h2>
      {!!preview.knowledgeSources?.length && <details>
        <summary>企业知识库来源</summary>
        {preview.knowledgeSources.map((s, i) => <p key={i}><strong>{s.title}</strong><br />{s.sentence}</p>)}
      </details>}
      {preview.paragraphs?.map(item => <p key={item.id} style={{ whiteSpace: "pre-wrap", lineHeight: 1.85 }}>{item.text}</p>)}
    </dialog>}
    {toast && <div className="wb-toast" role="status">{toast.message}</div>}
  </WorkbenchShell>;
}
