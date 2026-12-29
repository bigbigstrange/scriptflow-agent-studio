"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { AuditLogView } from "@/components/audit-log-view";
import { AuthLoginCard } from "@/components/auth-login-card";
import { ArchitectureDrawer, CreateStudio } from "@/components/create-studio";
import { DisassemblyStudioView } from "@/components/disassembly-studio-view";
import { HistoryView } from "@/components/history-view";
import { KnowledgeBaseView } from "@/components/knowledge-base-view";
import { MemberAccountsView } from "@/components/member-accounts-view";
import { MyRulesDrawer } from "@/components/my-rules-drawer";
import { RulesAdminView } from "@/components/rules-admin-view";
import { WorkbenchShell, type NavPageId, type WorkbenchDestination } from "@/components/workbench-shell";
import { deleteHistory, fetchHealth, fetchHistory, fetchKbCategories, fetchMeta, getStoredOperatorName,
  hasDismissedOperatorPrompt, loginAdmin, loginMember, markDismissedOperatorPrompt, saveHistory, setStoredOperatorName, switchToMember, type ApiMode, type HealthResponse, type KBOverview,
  type StoredScriptRecordPayload, type StylePackMeta, type StyleProfileMeta } from "@/lib/api-client";
import type { DynamicRedlineConfig } from "@/lib/redline-checker";
import {
  ARCHITECTURES, KNOWLEDGE_BASE_CATEGORIES, type Architecture, type Country, type HistoryScript,
} from "@/data/preview-data";

function identity(health: Pick<HealthResponse, "username" | "is_admin">) {
  if (health.username) return (health.is_admin ? "admin/" : "member/") + health.username;
  return health.is_admin ? "local-admin" : "";
}

export default function WorkbenchPage() {
  const [isAdmin, setIsAdmin] = useState(false);
  const [clientIp, setClientIp] = useState("");
  const [operatorName, setOperatorName] = useState(() => getStoredOperatorName());
  const [mounted, setMounted] = useState(false);
  const [nicknameModalOpen, setNicknameModalOpen] = useState(false);
  const [nicknameDraft, setNicknameDraft] = useState("");
  const nicknameDialog = useRef<HTMLDialogElement>(null);
  const accountDialog = useRef<HTMLDialogElement>(null);
  const [accountSwitchOpen, setAccountSwitchOpen] = useState(false);
  const [switchTab, setSwitchTab] = useState<"member" | "admin">("member");
  const [memberNameInput, setMemberNameInput] = useState("");
  const [memberLoginRequired, setMemberLoginRequired] = useState(false);
  const [authenticatedMember, setAuthenticatedMember] = useState(false);
  const [memberLoginUser, setMemberLoginUser] = useState("");
  const [memberLoginPass, setMemberLoginPass] = useState("");
  const [memberLoginError, setMemberLoginError] = useState("");
  const [authChecked, setAuthChecked] = useState(false);
  const [accountKey, setAccountKey] = useState("");
  const accountRef = useRef<string | null>(null);
  const mustLogIn = !isAdmin && memberLoginRequired && !authenticatedMember && !accountKey;
  const [adminPasscodeInput, setAdminPasscodeInput] = useState("");
  const [adminLoginError, setAdminLoginError] = useState("");
  const [switchingAccount, setSwitchingAccount] = useState(false);
  const dismissedThisVisit = useRef(false);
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
  const [kbOverview, setKbOverview] = useState<KBOverview | null>(null);
  const [knowledgeVisit, setKnowledgeVisit] = useState(0);
  const [historyScripts, setHistoryScripts] = useState<StoredScriptRecordPayload[]>([]);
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
    accountRef.current = key;
    setAccountKey(key);
    if (initial) return;
    canLeaveStudio.current = () => true;
    epoch.current++;
    historyRequest.current++;
    knowledgeRequest.current++;
    setLoadedScript(null);
    setRequestedStylePack(null);
    setHistoryScripts([]);
    setStylePacks([]);
    setDynamicRedlineConfig(null);
    setKbOverview(null);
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

  const refreshKnowledge = useCallback(async () => {
    const request = ++knowledgeRequest.current;
    try {
      const overview = await fetchKbCategories();
      if (request === knowledgeRequest.current) setKbOverview(overview);
    } catch { /* 下次同步时重试，保留当前知识库。 */ }
  }, []);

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
    if (nicknameModalOpen && nicknameDialog.current && !nicknameDialog.current.open) {
      nicknameDialog.current.showModal();
    }
  }, [nicknameModalOpen]);

  useEffect(() => {
    if (mustLogIn) {
      setSwitchTab("member");
      setNicknameModalOpen(false);
      setAccountSwitchOpen(true);
    }
  }, [mustLogIn]);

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
          if (health.is_admin || health.authenticated_member || !health.member_login_required) void refreshHistory();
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
        setMemberLoginRequired(Boolean(health.member_login_required));
        setAuthenticatedMember(Boolean(health.authenticated_member));
        if (health.authenticated_member && health.operator_name) {
          setOperatorName(health.operator_name);
        }
        setClientIp(health.client_ip || "");
        setNicknameModalOpen(!health.member_login_required && !health.is_admin && !getStoredOperatorName()
          && !dismissedThisVisit.current && !hasDismissedOperatorPrompt());
        if (!health.is_admin) {
          setKbOverview(null);
          setActivePage(page => page === "knowledge" || page === "audit" || page === "members" || page === "rules" ? "create" : page);
        }
        if (firstLoad && (health.is_admin || health.authenticated_member || !health.member_login_required)) {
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
    setSwitchTab("member");
    setMemberNameInput(operatorName);
    setMemberLoginPass("");
    setMemberLoginError("");
    setAdminPasscodeInput("");
    setAdminLoginError("");
    setAccountSwitchOpen(true);
  }

  async function handleSwitchToMember(nextName?: string) {
    if (switchingAccount || !canLeaveStudio.current()) return;
    setSwitchingAccount(true);
    try {
      let requiresPassword = memberLoginRequired;
      if (apiConnected) {
        if (isAdmin) requiresPassword = Boolean((await fetchHealth()).member_login_required);
        await switchToMember();
      }
      changeIdentity("");
      setMemberLoginRequired(requiresPassword);
      setIsAdmin(false);
      setAuthenticatedMember(false);
      setKbOverview(null);
      if (requiresPassword) {
        setOperatorName("");
        openAccountSwitch();
        return;
      }
      const name = nextName?.trim() || operatorName;
      if (nextName?.trim()) {
        setStoredOperatorName(name);
        setOperatorName(name);
      }
      setAccountSwitchOpen(false);
      setAdminPasscodeInput("");
      void refreshMeta();
      void refreshHistory();
      notify("已切换为成员账号" + (name ? " · " + name : ""));
    } catch (reason) {
      notify(reason instanceof Error ? reason.message : "切换成员账号失败");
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
      setAdminPasscodeInput("");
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

  async function handleAdminLogin() {
    if (switchingAccount || !canLeaveStudio.current()) return;
    setSwitchingAccount(true);
    setAdminLoginError("");
    try {
      await loginAdmin(adminPasscodeInput.trim());
      changeIdentity("local-admin");
      setIsAdmin(true);
      setAuthenticatedMember(false);
      setOperatorName(getStoredOperatorName());
      void refreshMeta();
      setMemberLoginPass("");
      setAdminPasscodeInput("");
      setAccountSwitchOpen(false);
      void refreshHistory();
      void refreshKnowledge();
      notify("已切换为管理员账号");
    } catch (reason) {
      setAdminLoginError(reason instanceof Error ? reason.message : "管理员口令错误");
    } finally {
      setSwitchingAccount(false);
    }
  }

  function handleSaveOperatorName(name: string) {
    const trimmed = name.trim();
    if (!trimmed) return;
    try {
      setStoredOperatorName(trimmed);
      setOperatorName(getStoredOperatorName());
      setNicknameModalOpen(false);
      notify("昵称已保存");
    } catch {
      notify("浏览器未能保存昵称，请检查本地存储权限");
    }
  }

  function dismissNicknamePrompt() {
    dismissedThisVisit.current = true;
    setNicknameModalOpen(false);
    try {
      markDismissedOperatorPrompt();
    } catch {
      notify("本次已跳过，浏览器未能记住此选择");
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

  function openScript(script: HistoryScript) {
    if (!canLeaveStudio.current()) return;
    setRequestedStylePack(null);
    setCurrentCreateStep(2);
    setLoadedScript({ ...script });
    setActivePage("create");
  }

  function newScript() {
    if (!canLeaveStudio.current()) return;
    setRequestedStylePack(null);
    setCurrentCreateStep(0);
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
        const category = (kbOverview?.categories ?? KNOWLEDGE_BASE_CATEGORIES).find(item => item.id === destination.id);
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
    switchTab,
    memberLoginRequired,
    memberLoginUser,
    memberLoginPass,
    memberLoginError,
    memberNameInput,
    adminPasscodeInput,
    adminLoginError,
    switchingAccount,
    onChangeTab: (tab: "member" | "admin") => {
      setSwitchTab(tab);
      setMemberLoginError("");
      setAdminLoginError("");
    },
    onChangeMemberUser: (value: string) => {
      setMemberLoginUser(value);
      if (memberLoginError) setMemberLoginError("");
    },
    onChangeMemberPass: (value: string) => {
      setMemberLoginPass(value);
      if (memberLoginError) setMemberLoginError("");
    },
    onChangeMemberName: setMemberNameInput,
    onChangeAdminPasscode: (value: string) => {
      setAdminPasscodeInput(value);
      if (adminLoginError) setAdminLoginError("");
    },
    onSubmitMember: () => {
      if (memberLoginRequired) void handleMemberPasswordLogin();
      else void handleSwitchToMember(memberNameInput);
    },
    onSubmitAdmin: () => void handleAdminLogin(),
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

  return <WorkbenchShell key={accountKey} page={activePage} history={historyScripts} onNavigate={handleOpenPage}
    isAdmin={isAdmin} operatorName={mounted ? operatorName : ""} clientIp={clientIp}
    onChangeOperatorName={memberLoginRequired ? undefined : handleSaveOperatorName}
    onOpenAccountSwitch={openAccountSwitch} onSwitchToMember={() => handleSwitchToMember()}
    onOpenMyRules={() => setMyRulesOpen(true)}
    kbCategories={isAdmin ? kbOverview?.categories : undefined}
    apiConnected={apiConnected} hasGeminiKey={hasGeminiKey} apiMode={apiMode} activeModel={activeModel}
    schoolsCount={schoolsCount} onChangeApiMode={setApiMode}
    isHomeAtmosphere={activePage === "create" && currentCreateStep === 0}>
    <div hidden={activePage !== "create"}>
      <CreateStudio key={accountKey} accountKey={accountKey} canLeave={canLeaveStudio} onProfiles={setProfileNames} loadedScript={loadedScript} resetSignal={createResetSignal} requestedStylePack={requestedStylePack} countries={countries}
        styleProfiles={styleProfiles} stylePacks={stylePacks} dynamicRedlineConfig={dynamicRedlineConfig} isAdmin={isAdmin}
        operatorName={mounted ? operatorName : ""}
        apiConnected={apiConnected} apiMode={apiMode} activeModel={activeModel}
        recentScripts={[...historyScripts].sort((a, b) => b.updatedAt.localeCompare(a.updatedAt)).slice(0, 3)} onOpenHistoryScript={openScript}
        onOpenPage={handleOpenPage} onStepChange={setCurrentCreateStep}
        onSaveToHistory={saveScript} onRulesChanged={refreshMeta} onNotify={notify} />
    </div>
    {activePage === "disassembly" && <DisassemblyStudioView stylePacks={stylePacks}
      apiMode={apiMode} isAdmin={isAdmin} onStylePacksChanged={refreshMeta}
      onUseStylePack={packId => {
        if (!canLeaveStudio.current()) return;
        // 清空历史文稿上下文并切回创作首页，通知 CreateStudio 预选刚发布/点击的目标风格包
        setLoadedScript(null);
        setCurrentCreateStep(0);
        setRequestedStylePack(prev => ({ packId, serial: (prev?.serial ?? 0) + 1 }));
        setActivePage("create");
      }}
      onNotify={notify} />}
    {activePage === "knowledge" && isAdmin && <KnowledgeBaseView key={knowledgeVisit}
      initialCategoryId={activeKnowledgeCategoryId} initialFile={activeKnowledgeFile} onNotify={notify}
      apiConnected={apiConnected} kbOverview={kbOverview} onKbOverviewChange={setKbOverview} />}
    <div hidden={activePage !== "history"}><HistoryView profiles={profileNames} key={accountKey} scripts={historyScripts} stylePacks={stylePacks}
      onEdit={openScript} onNew={newScript} onNotify={notify} onDelete={handleDeleteScript} /></div>
    {activePage === "rules" && isAdmin && <RulesAdminView onNotify={notify} onRulesChanged={refreshMeta} />}
    {activePage === "audit" && isAdmin && <AuditLogView onNotify={notify} />}
    {activePage === "members" && isAdmin && <MemberAccountsView onNotify={notify} />}
    <MyRulesDrawer open={myRulesOpen} onClose={() => setMyRulesOpen(false)} onNotify={notify} onRulesChanged={refreshMeta} />
    {architecture && <ArchitectureDrawer architecture={architecture} onClose={() => setArchitecture(null)} />}
    {accountSwitchOpen && <dialog ref={accountDialog} className="wb-dialog wb-auth-dialog" aria-label="切换账号"
      onCancel={event => { event.preventDefault(); if (!switchingAccount) setAccountSwitchOpen(false); }}
      onClick={event => { if (event.target === event.currentTarget && !switchingAccount) setAccountSwitchOpen(false); }}>
      <AuthLoginCard mode="modal" canClose={true} onClose={() => setAccountSwitchOpen(false)} {...authCardSharedProps} />
    </dialog>}
    {nicknameModalOpen && <dialog ref={nicknameDialog} className="wb-dialog wb-nickname-modal"
      aria-labelledby="wb-nickname-title" aria-describedby="wb-nickname-description"
      onCancel={event => { event.preventDefault(); dismissNicknamePrompt(); }}>
      <h2 id="wb-nickname-title">欢迎使用 Link AI</h2>
      <p id="wb-nickname-description">填一下你的名字，方便区分文稿记录</p>
      <form onSubmit={event => { event.preventDefault(); handleSaveOperatorName(nicknameDraft); }}>
        <input autoFocus aria-label="免密昵称" placeholder="你的名字" maxLength={32} required value={nicknameDraft}
          onChange={event => setNicknameDraft(event.target.value)} />
        <div className="wb-chips">
          <button type="button" className="wb-chip" onClick={dismissNicknamePrompt}>暂不填写</button>
          <button type="submit" className="wb-primary" disabled={!nicknameDraft.trim()}>开始使用</button>
        </div>
      </form>
    </dialog>}
    {toast && <div className="wb-toast" role="status">{toast.message}</div>}
  </WorkbenchShell>;
}
