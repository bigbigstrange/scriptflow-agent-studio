"use client";

import { useEffect, useState } from "react";
import { ArchitectureDrawer, CreateStudio } from "@/components/create-studio";
import { HistoryView } from "@/components/history-view";
import { KnowledgeBaseView } from "@/components/knowledge-base-view";
import { RedlineCheckerView } from "@/components/redline-checker-view";
import { WorkbenchShell, type NavPageId, type WorkbenchDestination } from "@/components/workbench-shell";
import { fetchHealth, fetchHistory, fetchKbCategories, fetchMeta, saveHistory, type ApiMode, type KBOverview,
  type StoredScriptRecordPayload } from "@/lib/api-client";
import {
  ARCHITECTURES, INITIAL_HISTORY_SCRIPTS, KNOWLEDGE_BASE_CATEGORIES, type Architecture, type Country, type HistoryScript,
} from "@/data/preview-data";

export default function WorkbenchPage() {
  const [apiConnected, setApiConnected] = useState(false);
  const [hasGeminiKey, setHasGeminiKey] = useState(false);
  const [activeModel, setActiveModel] = useState<string>("gemini-4-hydrogen-medium");
  const [apiMode, setApiMode] = useState<ApiMode>("auto");
  const [countries, setCountries] = useState<Country[]>();
  const [schoolsCount, setSchoolsCount] = useState(0);
  const [activePage, setActivePage] = useState<NavPageId>("create");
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

  useEffect(() => {
    let active = true;
    let connected = false;
    let timer: number;
    async function syncConnection() {
      try {
        if (connected) {
          const health = await fetchHealth();
          if (!active) return;
          setHasGeminiKey(health.has_gemini_key);
          if (health.active_model) setActiveModel(health.active_model);
          if (!health.has_gemini_key) setApiMode("mock");
        } else {
          const [health, meta, history, overview] = await Promise.all([
            fetchHealth(), fetchMeta(), fetchHistory(), fetchKbCategories(),
          ]);
          if (!active) return;
          setCountries(meta.countries);
          setSchoolsCount(health.schools_count);
          setHasGeminiKey(health.has_gemini_key);
          if (health.active_model) setActiveModel(health.active_model);
          setApiMode(health.default_mode);
          setHistoryScripts(history);
          setKbOverview(overview);
          setApiConnected(true);
          connected = true;
        }
      } catch {
        if (!active) return;
        connected = false;
        setApiConnected(false);
        setKbOverview(null);
      } finally {
        if (active) timer = window.setTimeout(syncConnection, 15000);
      }
    }
    void syncConnection();
    return () => { active = false; window.clearTimeout(timer); };
  }, []);

  useEffect(() => {
    if (!toast) return;
    const timer = window.setTimeout(() => setToast(null), 2600);
    return () => window.clearTimeout(timer);
  }, [toast]);

  function notify(message: string) {
    setToast({ message });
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
  }

  return <WorkbenchShell page={activePage} history={historyScripts} onNavigate={handleOpenPage}
    kbCategories={kbOverview?.categories}
    apiConnected={apiConnected} hasGeminiKey={hasGeminiKey} apiMode={apiMode} activeModel={activeModel}
    schoolsCount={schoolsCount} onChangeApiMode={setApiMode}
    isHomeAtmosphere={activePage === "create" && currentCreateStep === 0}>
    <div hidden={activePage !== "create"}>
      <CreateStudio loadedScript={loadedScript} resetSignal={createResetSignal} countries={countries} apiConnected={apiConnected} apiMode={apiMode} activeModel={activeModel}
        recentScripts={historyScripts.slice(0, 3)} onOpenHistoryScript={openScript}
        onOpenPage={handleOpenPage} onStepChange={setCurrentCreateStep}
        onSaveToHistory={saveScript} onNotify={notify} />
    </div>
    {activePage === "knowledge" && <KnowledgeBaseView key={knowledgeVisit}
      initialCategoryId={activeKnowledgeCategoryId} initialFile={activeKnowledgeFile} onNotify={notify}
      apiConnected={apiConnected} kbOverview={kbOverview} onKbOverviewChange={setKbOverview} />}
    {activePage === "history" && <HistoryView scripts={historyScripts}
      onEdit={openScript} onNew={newScript} onNotify={notify} />}
    {activePage === "checker" && <RedlineCheckerView onNotify={notify} apiConnected={apiConnected} />}
    {architecture && <ArchitectureDrawer architecture={architecture} onClose={() => setArchitecture(null)} />}
    {toast && <div className="wb-toast" role="status">{toast.message}</div>}
  </WorkbenchShell>;
}
