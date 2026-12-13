"use client";

import { useEffect, useState } from "react";
import { ArchitectureDrawer, CreateStudio } from "@/components/create-studio";
import { HistoryView } from "@/components/history-view";
import { KnowledgeBaseView } from "@/components/knowledge-base-view";
import { RedlineCheckerView } from "@/components/redline-checker-view";
import { WorkbenchShell, type NavPageId, type WorkbenchDestination } from "@/components/workbench-shell";
import {
  ARCHITECTURES, INITIAL_HISTORY_SCRIPTS, KNOWLEDGE_BASE_CATEGORIES, type Architecture, type HistoryScript,
} from "@/data/preview-data";

export default function WorkbenchPage() {
  const [activePage, setActivePage] = useState<NavPageId>("create");
  const [currentCreateStep, setCurrentCreateStep] = useState(0);
  const [activeKnowledgeCategoryId, setActiveKnowledgeCategoryId] = useState<string>();
  const [knowledgeVisit, setKnowledgeVisit] = useState(0);
  const [historyScripts, setHistoryScripts] = useState(() =>
    [...INITIAL_HISTORY_SCRIPTS].sort((a, b) => b.updatedAt.localeCompare(a.updatedAt)));
  const [loadedScript, setLoadedScript] = useState<HistoryScript | null>(null);
  const [createResetSignal, setCreateResetSignal] = useState(0);
  const [architecture, setArchitecture] = useState<Architecture | null>(null);
  const [toast, setToast] = useState<{ message: string } | null>(null);

  useEffect(() => {
    if (!toast) return;
    const timer = window.setTimeout(() => setToast(null), 2600);
    return () => window.clearTimeout(timer);
  }, [toast]);

  function notify(message: string) {
    setToast({ message });
  }

  function openScript(script: HistoryScript) {
    setCurrentCreateStep(3);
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

  function saveScript(script: HistoryScript) {
    setHistoryScripts(previous => [script, ...previous.filter(item => item.id !== script.id)]);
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
        const category = KNOWLEDGE_BASE_CATEGORIES.find(item => item.id === destination.id);
        if (category) {
          setActiveKnowledgeCategoryId(category.id);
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
    isHomeAtmosphere={activePage === "create" && currentCreateStep === 0}>
    <div hidden={activePage !== "create"}>
      <CreateStudio loadedScript={loadedScript} resetSignal={createResetSignal}
        recentScripts={historyScripts.slice(0, 3)} onOpenHistoryScript={openScript}
        onOpenPage={handleOpenPage} onStepChange={setCurrentCreateStep}
        onSaveToHistory={saveScript} onNotify={notify} />
    </div>
    {activePage === "knowledge" && <KnowledgeBaseView key={knowledgeVisit}
      initialCategoryId={activeKnowledgeCategoryId} onNotify={notify} />}
    {activePage === "history" && <HistoryView scripts={historyScripts}
      onEdit={openScript} onNew={newScript} onNotify={notify} />}
    {activePage === "checker" && <RedlineCheckerView onNotify={notify} />}
    {architecture && <ArchitectureDrawer architecture={architecture} onClose={() => setArchitecture(null)} />}
    {toast && <div className="wb-toast" role="status">{toast.message}</div>}
  </WorkbenchShell>;
}
