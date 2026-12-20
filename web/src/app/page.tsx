"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { X } from "lucide-react";
import { AuditLogView } from "@/components/audit-log-view";
import { ArchitectureDrawer, CreateStudio } from "@/components/create-studio";
import { HistoryView } from "@/components/history-view";
import { KnowledgeBaseView } from "@/components/knowledge-base-view";
import { MemberAccountsView } from "@/components/member-accounts-view";
import { RedlineCheckerView } from "@/components/redline-checker-view";
import { RulesAdminView } from "@/components/rules-admin-view";
import { WorkbenchShell, type NavPageId, type WorkbenchDestination } from "@/components/workbench-shell";
import { deleteHistory, fetchHealth, fetchHistory, fetchKbCategories, fetchMeta, getStoredOperatorName,
  hasDismissedOperatorPrompt, loginAdmin, loginMember, markDismissedOperatorPrompt, saveHistory, setStoredOperatorName, switchToMember, type ApiMode, type HealthResponse, type KBOverview,
  type StoredScriptRecordPayload, type StyleProfileMeta } from "@/lib/api-client";
import type { DynamicRedlineConfig } from "@/lib/redline-checker";
import {
  ARCHITECTURES, INITIAL_HISTORY_SCRIPTS, KNOWLEDGE_BASE_CATEGORIES, type Architecture, type Country, type HistoryScript,
} from "@/data/preview-data";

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
  const mustLogIn = !isAdmin && memberLoginRequired && !authenticatedMember;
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
  const [dynamicRedlineConfig, setDynamicRedlineConfig] = useState<DynamicRedlineConfig | null>(null);
  const [schoolsCount, setSchoolsCount] = useState(0);
  const [activePage, setActivePage] = useState<NavPageId>("create");
  const currentPage = useRef(activePage);
  const historyRequest = useRef(0);
  const knowledgeRequest = useRef(0);
  const [currentCreateStep, setCurrentCreateStep] = useState(0);
  const [activeKnowledgeCategoryId, setActiveKnowledgeCategoryId] = useState<string>();
  const [activeKnowledgeFile, setActiveKnowledgeFile] = useState<string>();
  const [kbOverview, setKbOverview] = useState<KBOverview | null>(null);
  const [knowledgeVisit, setKnowledgeVisit] = useState(0);
  const [historyScripts, setHistoryScripts] = useState<StoredScriptRecordPayload[]>(() =>
    [...INITIAL_HISTORY_SCRIPTS].sort((a, b) => b.updatedAt.localeCompare(a.updatedAt)));
  const [loadedScript, setLoadedScript] = useState<HistoryScript | null>(null);
  const [createResetSignal, setCreateResetSignal] = useState(0);
  const [architecture, setArchitecture] = useState<Architecture | null>(null);
  const [toast, setToast] = useState<{ message: string } | null>(null);

  useEffect(() => { currentPage.current = activePage; }, [activePage]);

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
      const meta = await fetchMeta();
      setCountries(meta.countries);
      if (meta.style_profiles) setStyleProfiles(meta.style_profiles);
      setDynamicRedlineConfig({
        numeric_limits: meta.numeric_limits,
        ban_word_lists: meta.dynamic_ban_words,
      });
    } catch { /* 下次同步时重试 */ }
  }, []);

  useEffect(() => {
    if (nicknameModalOpen) nicknameDialog.current?.showModal();
  }, [nicknameModalOpen]);

  useEffect(() => {
    if (mustLogIn) {
      setSwitchTab("member");
      setNicknameModalOpen(false);
      setAccountSwitchOpen(true);
    }
  }, [mustLogIn]);

  useEffect(() => {
    if (accountSwitchOpen) accountDialog.current?.showModal();
  }, [accountSwitchOpen]);

  useEffect(() => {
    setMounted(true);
    let active = true;
    let connected = false;
    let syncing = false;
    async function syncConnection() {
      if (syncing || document.visibilityState !== "visible") return;
      syncing = true;
      try {
        let health: HealthResponse;
        if (connected) {
          [health] = await Promise.all([
            fetchHealth(), refreshHistory(), currentPage.current === "knowledge" && refreshKnowledge(),
          ]);
          if (!active) return;
          if (!health.has_gemini_key) setApiMode("mock");
        } else {
          const [initialHealth, meta, history, overview] = await Promise.all([
            fetchHealth(), fetchMeta(), fetchHistory(), fetchKbCategories(),
          ]);
          if (!active) return;
          health = initialHealth;
          setCountries(meta.countries);
          if (meta.style_profiles) setStyleProfiles(meta.style_profiles);
          setDynamicRedlineConfig({
            numeric_limits: meta.numeric_limits,
            ban_word_lists: meta.dynamic_ban_words,
          });
          setSchoolsCount(health.schools_count);
          setApiMode(health.default_mode);
          setHistoryScripts(history);
          setKbOverview(overview);
          setApiConnected(true);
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
        if (!health.is_admin) setActivePage(page => page === "audit" || page === "members" || page === "rules" ? "create" : page);
      } catch {
        if (!active) return;
        connected = false;
        historyRequest.current++;
        knowledgeRequest.current++;
        setIsAdmin(false);
        setActivePage(page => page === "audit" || page === "members" || page === "rules" ? "create" : page);
        setApiConnected(false);
        setKbOverview(null);
      } finally {
        syncing = false;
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
  }, [refreshHistory, refreshKnowledge]);

  useEffect(() => {
    if (!toast) return;
    const timer = window.setTimeout(() => setToast(null), 2600);
    return () => window.clearTimeout(timer);
  }, [toast]);

  function notify(message: string) {
    setToast({ message });
  }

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
    if (switchingAccount) return;
    setSwitchingAccount(true);
    try {
      let requiresPassword = memberLoginRequired;
      if (apiConnected) {
        if (isAdmin) requiresPassword = Boolean((await fetchHealth()).member_login_required);
        await switchToMember();
      }
      setMemberLoginRequired(requiresPassword);
      setIsAdmin(false);
      setAuthenticatedMember(false);
      setActivePage(page => page === "audit" || page === "members" || page === "rules" ? "create" : page);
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
      notify("已切换为成员账号" + (name ? " · " + name : ""));
    } catch (reason) {
      notify(reason instanceof Error ? reason.message : "切换成员账号失败");
    } finally {
      setSwitchingAccount(false);
    }
  }

  async function handleMemberPasswordLogin() {
    if (switchingAccount) return;
    setSwitchingAccount(true);
    setMemberLoginError("");
    try {
      const res = await loginMember(memberLoginUser.trim(), memberLoginPass);
      const nextIsAdmin = Boolean(res.is_admin);
      const label = res.operator_name || res.username || "";
      setIsAdmin(nextIsAdmin);
      setAuthenticatedMember(true);
      setOperatorName(label);
      if (!nextIsAdmin) {
        setActivePage(page => page === "audit" || page === "members" || page === "rules" ? "create" : page);
      }
      setMemberLoginPass("");
      setAdminPasscodeInput("");
      setAccountSwitchOpen(false);
      notify(nextIsAdmin ? "已登录管理员账号 · " + label : "已登录成员账号 · " + label);
    } catch (reason) {
      setMemberLoginError(reason instanceof Error ? reason.message : "成员账号登录失败");
    } finally {
      setSwitchingAccount(false);
    }
  }

  async function handleAdminLogin() {
    if (switchingAccount) return;
    setSwitchingAccount(true);
    setAdminLoginError("");
    try {
      await loginAdmin(adminPasscodeInput.trim());
      setIsAdmin(true);
      setAuthenticatedMember(false);
      setOperatorName(getStoredOperatorName());
      setMemberLoginPass("");
      setAdminPasscodeInput("");
      setAccountSwitchOpen(false);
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
      const result = await deleteHistory(script.id);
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
    setCurrentCreateStep(2);
    setLoadedScript({ ...script });
    setActivePage("create");
    notify("已打开《" + script.title + "》");
  }

  function newScript() {
    setCurrentCreateStep(0);
    setLoadedScript(null);
    setCreateResetSignal(value => value + 1);
    setActivePage("create");
  }

  async function saveScript(script: StoredScriptRecordPayload) {
    const saved = apiConnected ? await saveHistory(script) : script;
    historyRequest.current++;
    setHistoryScripts(previous => [saved, ...previous.filter(item => item.id !== saved.id)]);
    if (apiConnected) notify("已保存到本地历史库");
  }

  function handleOpenPage(page: NavPageId, destination?: WorkbenchDestination) {
    switch (destination?.kind) {
      case "home":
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
    setActivePage(page);
    if (page === "history") void refreshHistory();
    if (page === "knowledge") void refreshKnowledge();
  }

  return <WorkbenchShell page={activePage} history={historyScripts} onNavigate={handleOpenPage}
    isAdmin={isAdmin} operatorName={mounted ? operatorName : ""} clientIp={clientIp}
    onChangeOperatorName={memberLoginRequired ? undefined : handleSaveOperatorName}
    onOpenAccountSwitch={openAccountSwitch} onSwitchToMember={() => handleSwitchToMember()}
    kbCategories={kbOverview?.categories}
    apiConnected={apiConnected} hasGeminiKey={hasGeminiKey} apiMode={apiMode} activeModel={activeModel}
    schoolsCount={schoolsCount} onChangeApiMode={setApiMode}
    isHomeAtmosphere={activePage === "create" && currentCreateStep === 0}>
    <div hidden={activePage !== "create"}>
      <CreateStudio loadedScript={loadedScript} resetSignal={createResetSignal} countries={countries}
        styleProfiles={styleProfiles} dynamicRedlineConfig={dynamicRedlineConfig} isAdmin={isAdmin}
        operatorName={mounted ? operatorName : ""}
        apiConnected={apiConnected} apiMode={apiMode} activeModel={activeModel}
        recentScripts={historyScripts.slice(0, 3)} onOpenHistoryScript={openScript}
        onOpenPage={handleOpenPage} onStepChange={setCurrentCreateStep}
        onSaveToHistory={saveScript} onRulesChanged={refreshMeta} onNotify={notify} />
    </div>
    {activePage === "knowledge" && <KnowledgeBaseView key={knowledgeVisit}
      initialCategoryId={activeKnowledgeCategoryId} initialFile={activeKnowledgeFile} onNotify={notify}
      apiConnected={apiConnected} kbOverview={kbOverview} onKbOverviewChange={setKbOverview} />}
    {activePage === "history" && <HistoryView scripts={historyScripts}
      onEdit={openScript} onNew={newScript} onNotify={notify} onDelete={handleDeleteScript} />}
    {activePage === "rules" && isAdmin && <RulesAdminView onNotify={notify} onRulesChanged={refreshMeta} />}
    {activePage === "audit" && isAdmin && <AuditLogView onNotify={notify} />}
    {activePage === "members" && isAdmin && <MemberAccountsView onNotify={notify} />}
    {activePage === "checker" && <RedlineCheckerView onNotify={notify} apiConnected={apiConnected} />}
    {architecture && <ArchitectureDrawer architecture={architecture} onClose={() => setArchitecture(null)} />}
    {accountSwitchOpen && <dialog ref={accountDialog} className="wb-dialog wb-import-dialog wb-switch-dialog" aria-label="切换账号"
      onCancel={event => { event.preventDefault(); if (!switchingAccount && !mustLogIn) setAccountSwitchOpen(false); }}>
      <div className="wb-audit-head">
        <h2>切换账号</h2>
        {!mustLogIn && <button className="wb-icon-btn" aria-label="关闭切换账号" disabled={switchingAccount}
          onClick={() => setAccountSwitchOpen(false)}><X size={18} /></button>}
      </div>
      <div className="wb-tabs" role="tablist" aria-label="账号类型">
        <button id="wb-member-tab" role="tab" aria-selected={switchTab === "member"} disabled={switchingAccount}
          onClick={() => setSwitchTab("member")}>成员账号</button>
        <button id="wb-admin-tab" role="tab" aria-selected={switchTab === "admin"} disabled={switchingAccount}
          onClick={() => setSwitchTab("admin")}>管理员登录</button>
      </div>
      {switchTab === "member" ? <form key="member" className="wb-switch-form" role="tabpanel" aria-labelledby="wb-member-tab"
        onSubmit={event => {
          event.preventDefault();
          if (memberLoginRequired) void handleMemberPasswordLogin();
          else void handleSwitchToMember(memberNameInput);
        }}>
        {memberLoginRequired ? <>
          <input aria-label="成员账号" placeholder="登录账号" autoComplete="username" required
            value={memberLoginUser} disabled={switchingAccount} onChange={event => setMemberLoginUser(event.target.value)} />
          <input type="password" aria-label="成员密码" placeholder="登录密码" autoComplete="current-password" required
            value={memberLoginPass} disabled={switchingAccount} onChange={event => setMemberLoginPass(event.target.value)} />
          {memberLoginError && <p className="wb-switch-error" role="alert">{memberLoginError}</p>}
          <button type="submit" className="wb-primary" disabled={switchingAccount || !memberLoginUser.trim() || !memberLoginPass}>登录成员账号</button>
        </> : <>
          <input aria-label="免密昵称" placeholder="免密昵称" maxLength={32} value={memberNameInput} disabled={switchingAccount}
            onChange={event => setMemberNameInput(event.target.value)} />
          <button type="submit" className="wb-primary" disabled={switchingAccount}>切换为成员账号</button>
        </>}
      </form> : <form key="admin" className="wb-switch-form" role="tabpanel" aria-labelledby="wb-admin-tab"
        onSubmit={event => { event.preventDefault(); void handleAdminLogin(); }}>
        <input type="password" aria-label="管理员口令" placeholder="管理员口令" autoComplete="current-password"
          value={adminPasscodeInput} disabled={switchingAccount} onChange={event => setAdminPasscodeInput(event.target.value)} />
        {adminLoginError && <p className="wb-switch-error" role="alert">{adminLoginError}</p>}
        <button type="submit" className="wb-primary" disabled={switchingAccount || !adminPasscodeInput.trim()}>验证并切换为管理员</button>
      </form>}
    </dialog>}
    {nicknameModalOpen && <dialog ref={nicknameDialog} className="wb-dialog wb-nickname-modal"
      aria-labelledby="wb-nickname-title" aria-describedby="wb-nickname-description"
      onCancel={event => { event.preventDefault(); dismissNicknamePrompt(); }}>
      <h2 id="wb-nickname-title">欢迎使用留学文稿工作台</h2>
      <p id="wb-nickname-description">填一下你的名字，方便团队区分文稿（免密码，下次自动带入）</p>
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
