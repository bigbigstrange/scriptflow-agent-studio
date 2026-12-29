"use client";

import { useState, type FormEvent } from "react";
import { AlertCircle, Eye, EyeOff, Loader2, Lock, Sparkles, User, X } from "lucide-react";

export interface AuthLoginCardProps {
  mode: "fullscreen" | "modal";
  memberLoginUser: string;
  memberLoginPass: string;
  memberLoginError: string;
  switchingAccount: boolean;
  canClose: boolean;
  onChangeMemberUser: (value: string) => void;
  onChangeMemberPass: (value: string) => void;
  onSubmitMember: () => void | Promise<void>;
  onClose?: () => void;
}

export function AuthLoginCard({
  mode,
  memberLoginUser,
  memberLoginPass,
  memberLoginError,
  switchingAccount,
  canClose,
  onChangeMemberUser,
  onChangeMemberPass,
  onSubmitMember,
  onClose,
}: AuthLoginCardProps) {
  const [showMemberPass, setShowMemberPass] = useState(false);

  const heading = mode === "fullscreen" ? "Link AI" : "切换账号";
  const subtitle = mode === "fullscreen" ? "创作工作台" : "团队账号登录";

  function handleMemberSubmit(event: FormEvent) {
    event.preventDefault();
    void onSubmitMember();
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

      <form className="wb-auth-form" onSubmit={handleMemberSubmit} aria-label="团队账号登录">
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
            "登录工作台"
          )}
        </button>
        <small className="wb-auth-subtitle">本团队管理员可查看文稿、个人规则和资料，访问会留痕。</small>
      </form>
    </div>
  );
}
