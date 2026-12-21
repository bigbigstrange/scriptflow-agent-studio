"use client";

import { useState, type FormEvent } from "react";
import { AlertCircle, Eye, EyeOff, KeyRound, Loader2, Lock, Sparkles, User, X } from "lucide-react";

export interface AuthLoginCardProps {
  mode: "fullscreen" | "modal";
  switchTab: "member" | "admin";
  memberLoginRequired: boolean;
  memberLoginUser: string;
  memberLoginPass: string;
  memberLoginError: string;
  memberNameInput: string;
  adminPasscodeInput: string;
  adminLoginError: string;
  switchingAccount: boolean;
  canClose: boolean;
  onChangeTab: (tab: "member" | "admin") => void;
  onChangeMemberUser: (value: string) => void;
  onChangeMemberPass: (value: string) => void;
  onChangeMemberName: (value: string) => void;
  onChangeAdminPasscode: (value: string) => void;
  onSubmitMember: () => void | Promise<void>;
  onSubmitAdmin: () => void | Promise<void>;
  onClose?: () => void;
}

export function AuthLoginCard({
  mode,
  switchTab,
  memberLoginRequired,
  memberLoginUser,
  memberLoginPass,
  memberLoginError,
  memberNameInput,
  adminPasscodeInput,
  adminLoginError,
  switchingAccount,
  canClose,
  onChangeTab,
  onChangeMemberUser,
  onChangeMemberPass,
  onChangeMemberName,
  onChangeAdminPasscode,
  onSubmitMember,
  onSubmitAdmin,
  onClose,
}: AuthLoginCardProps) {
  const [showMemberPass, setShowMemberPass] = useState(false);
  const [showAdminPass, setShowAdminPass] = useState(false);

  const heading = mode === "fullscreen" ? "Link AI" : "切换账号";
  const subtitle = mode === "fullscreen" ? "留学文稿创作平台" : "成员账号或管理员登录";

  function handleMemberSubmit(event: FormEvent) {
    event.preventDefault();
    void onSubmitMember();
  }

  function handleAdminSubmit(event: FormEvent) {
    event.preventDefault();
    void onSubmitAdmin();
  }

  return (
    <div className="wb-auth-card" data-mode={mode}>
      <div className="wb-auth-header">
        <div className="wb-auth-brand">
          <span className="wb-auth-logo" aria-hidden="true">
            <Sparkles size={18} />
          </span>
          <div>
            <h2 className="wb-auth-title">{heading}</h2>
            <p className="wb-auth-subtitle">{subtitle}</p>
          </div>
        </div>
        {canClose && onClose && (
          <button
            type="button"
            className="wb-icon-btn"
            aria-label="关闭切换账号"
            disabled={switchingAccount}
            onClick={onClose}
          >
            <X size={18} />
          </button>
        )}
      </div>

      <div className="wb-auth-segmented" role="tablist" aria-label="账号类型">
        <button
          id="wb-member-tab"
          type="button"
          role="tab"
          aria-selected={switchTab === "member"}
          disabled={switchingAccount}
          onClick={() => onChangeTab("member")}
        >
          成员账号
        </button>
        <button
          id="wb-admin-tab"
          type="button"
          role="tab"
          aria-selected={switchTab === "admin"}
          disabled={switchingAccount}
          onClick={() => onChangeTab("admin")}
        >
          管理员登录
        </button>
      </div>

      {switchTab === "member" ? (
        <form
          key="member"
          className="wb-auth-form"
          role="tabpanel"
          aria-labelledby="wb-member-tab"
          onSubmit={handleMemberSubmit}
        >
          {memberLoginRequired ? (
            <>
              <label className="wb-auth-field">
                <span>账号</span>
                <div className="wb-auth-input-wrap">
                  <User size={16} className="wb-auth-input-icon" aria-hidden="true" />
                  <input
                    autoFocus
                    aria-label="成员账号"
                    placeholder="请输入登录账号"
                    autoComplete="username"
                    required
                    value={memberLoginUser}
                    disabled={switchingAccount}
                    onChange={e => onChangeMemberUser(e.target.value)}
                  />
                </div>
              </label>

              <label className="wb-auth-field">
                <span>密码</span>
                <div className="wb-auth-input-wrap">
                  <Lock size={16} className="wb-auth-input-icon" aria-hidden="true" />
                  <input
                    type={showMemberPass ? "text" : "password"}
                    aria-label="成员密码"
                    placeholder="请输入登录密码"
                    autoComplete="current-password"
                    required
                    value={memberLoginPass}
                    disabled={switchingAccount}
                    onChange={e => onChangeMemberPass(e.target.value)}
                  />
                  <button
                    type="button"
                    className="wb-auth-eye-btn"
                    aria-label={showMemberPass ? "隐藏密码" : "显示密码"}
                    onClick={() => setShowMemberPass(prev => !prev)}
                    tabIndex={-1}
                  >
                    {showMemberPass ? <EyeOff size={15} /> : <Eye size={15} />}
                  </button>
                </div>
              </label>

              {memberLoginError && (
                <div className="wb-auth-error" role="alert">
                  <AlertCircle size={15} aria-hidden="true" />
                  <span>{memberLoginError}</span>
                </div>
              )}

              <button
                type="submit"
                className="wb-primary wb-auth-submit"
                disabled={switchingAccount || !memberLoginUser.trim() || !memberLoginPass}
              >
                {switchingAccount ? (
                  <>
                    <Loader2 size={16} style={{ animation: "spin 1s linear infinite" }} />
                    正在登录…
                  </>
                ) : (
                  "登录成员账号"
                )}
              </button>
            </>
          ) : (
            <>
              <label className="wb-auth-field">
                <span>昵称</span>
                <div className="wb-auth-input-wrap">
                  <User size={16} className="wb-auth-input-icon" aria-hidden="true" />
                  <input
                    autoFocus
                    aria-label="免密昵称"
                    placeholder="输入你的名字（可选）"
                    maxLength={32}
                    value={memberNameInput}
                    disabled={switchingAccount}
                    onChange={e => onChangeMemberName(e.target.value)}
                  />
                </div>
              </label>

              <button type="submit" className="wb-primary wb-auth-submit" disabled={switchingAccount}>
                {switchingAccount ? (
                  <>
                    <Loader2 size={16} style={{ animation: "spin 1s linear infinite" }} />
                    切换中…
                  </>
                ) : (
                  "切换为成员账号"
                )}
              </button>
            </>
          )}
        </form>
      ) : (
        <form
          key="admin"
          className="wb-auth-form"
          role="tabpanel"
          aria-labelledby="wb-admin-tab"
          onSubmit={handleAdminSubmit}
        >
          <label className="wb-auth-field">
            <span>管理员口令</span>
            <div className="wb-auth-input-wrap">
              <KeyRound size={16} className="wb-auth-input-icon" aria-hidden="true" />
              <input
                autoFocus
                type={showAdminPass ? "text" : "password"}
                aria-label="管理员口令"
                placeholder="请输入管理员口令"
                autoComplete="current-password"
                value={adminPasscodeInput}
                disabled={switchingAccount}
                onChange={e => onChangeAdminPasscode(e.target.value)}
              />
              <button
                type="button"
                className="wb-auth-eye-btn"
                aria-label={showAdminPass ? "隐藏口令" : "显示口令"}
                onClick={() => setShowAdminPass(prev => !prev)}
                tabIndex={-1}
              >
                {showAdminPass ? <EyeOff size={15} /> : <Eye size={15} />}
              </button>
            </div>
          </label>

          {adminLoginError && (
            <div className="wb-auth-error" role="alert">
              <AlertCircle size={15} aria-hidden="true" />
              <span>{adminLoginError}</span>
            </div>
          )}

          <button
            type="submit"
            className="wb-primary wb-auth-submit"
            disabled={switchingAccount || !adminPasscodeInput.trim()}
          >
            {switchingAccount ? (
              <>
                <Loader2 size={16} style={{ animation: "spin 1s linear infinite" }} />
                正在验证…
              </>
            ) : (
              "验证并登录管理员"
            )}
          </button>
        </form>
      )}
    </div>
  );
}
