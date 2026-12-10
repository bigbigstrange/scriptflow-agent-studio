from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


@dataclass(frozen=True)
class BridgeSettings:
    repo_root: Path
    gemini_api_key: str | None
    gemini_model: str
    codex_bin: str
    codex_model: str | None
    codex_sandbox: str
    codex_timeout_seconds: int
    max_retries: int
    max_context_rounds: int
    runs_dir: Path
    gitee_token: str | None = None
    gitee_owner: str = "bigbigstranger"
    gitee_repo: str = "study-abroad-application-essay"
    git_base_branch: str = "master"

    @classmethod
    def load(cls, repo_root: Path | None = None) -> "BridgeSettings":
        root = (repo_root or Path.cwd()).resolve()
        load_dotenv(root / ".env", override=False)

        gemini_key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
        if gemini_key == "your_gemini_api_key_here":
            gemini_key = None

        gitee_token = os.getenv("GITEE_TOKEN", "").strip() or None
        if gitee_token == "your_gitee_personal_access_token_here":
            gitee_token = None

        codex_bin_raw = os.getenv("CODEX_BIN", "codex").strip() or "codex"
        codex_model = os.getenv("CODEX_MODEL", "").strip() or None

        return cls(
            repo_root=root,
            gemini_api_key=gemini_key,
            gemini_model=os.getenv("GEMINI_MODEL", "gemini-2.5-pro").strip(),
            codex_bin=codex_bin_raw,
            codex_model=codex_model,
            codex_sandbox=os.getenv("CODEX_SANDBOX", "workspace-write").strip(),
            codex_timeout_seconds=int(os.getenv("CODEX_TIMEOUT_SECONDS", "300")),
            max_retries=int(os.getenv("BRIDGE_MAX_RETRIES", "2")),
            max_context_rounds=int(os.getenv("BRIDGE_MAX_CONTEXT_ROUNDS", "3")),
            runs_dir=root / ".bridge_runs",
            gitee_token=gitee_token,
            gitee_owner=os.getenv("GITEE_OWNER", "bigbigstranger").strip(),
            gitee_repo=os.getenv("GITEE_REPO", "study-abroad-application-essay").strip(),
            git_base_branch=os.getenv("GIT_BASE_BRANCH", "master").strip() or "master",
        )

    def resolve_codex_executable(self) -> str | None:
        """Resolve codex binary cleanly on Windows (.cmd / .exe) and POSIX."""
        candidates = [self.codex_bin]
        if os.name == "nt" and not self.codex_bin.lower().endswith((".cmd", ".exe", ".bat")):
            candidates.extend([f"{self.codex_bin}.cmd", f"{self.codex_bin}.exe"])

        for candidate in candidates:
            found = shutil.which(candidate)
            if found:
                return found

        if os.name == "nt":
            appdata = os.getenv("APPDATA")
            if appdata:
                for name in ("codex.cmd", "codex.exe"):
                    p = Path(appdata) / "npm" / name
                    if p.exists():
                        return str(p)
        return None
