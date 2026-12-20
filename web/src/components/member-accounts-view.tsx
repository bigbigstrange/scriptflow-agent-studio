"use client";

import { useEffect, useState, type FormEvent } from "react";
import {
  createAdminMember, deleteAdminMember, fetchAdminMembers, updateAdminMember, type MemberAccount,
} from "@/lib/api-client";

export function MemberAccountsView({ onNotify }: { onNotify?: (message: string) => void }) {
  const [members, setMembers] = useState<MemberAccount[]>([]);
  const [refresh, setRefresh] = useState(0);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [editingId, setEditingId] = useState<string | null>(null);
  const [username, setUsername] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [password, setPassword] = useState("");
  const [enabled, setEnabled] = useState(true);
  const [role, setRole] = useState<MemberAccount["role"]>("member");

  useEffect(() => {
    let current = true;
    setLoading(true);
    setError("");
    fetchAdminMembers().then(result => {
      if (current) setMembers(result.members);
    }).catch(err => {
      if (current) setError(err instanceof Error ? err.message : "加载成员账号失败");
    }).finally(() => {
      if (current) setLoading(false);
    });
    return () => { current = false; };
  }, [refresh]);

  function openForm(member?: MemberAccount) {
    setEditingId(member?.id ?? "");
    setUsername(member?.username ?? "");
    setDisplayName(member?.display_name ?? "");
    setEnabled(member?.enabled ?? true);
    setRole(member?.role ?? "member");
    setPassword("");
    setError("");
  }

  function closeForm() {
    setEditingId(null);
    setPassword("");
    setError("");
  }

  async function mutate(action: () => Promise<unknown>, message: string) {
    setSaving(true);
    setError("");
    try {
      await action();
      closeForm();
      setRefresh(value => value + 1);
      onNotify?.(message);
    } catch (err) {
      setError(err instanceof Error ? err.message : "成员账号操作失败");
    } finally {
      setSaving(false);
    }
  }

  function saveAccount(event: FormEvent) {
    event.preventDefault();
    const fields = { username: username.trim(), display_name: displayName.trim(), enabled, role };
    if (!fields.username) {
      setError("请输入登录账号");
      return;
    }
    void mutate(() => editingId
      ? updateAdminMember(editingId, { ...fields, ...(password ? { password } : {}) })
      : createAdminMember({ ...fields, password }), "成员账号已保存");
  }

  function toggleRole(member: MemberAccount) {
    const nextRole = member.role === "admin" ? "member" : "admin";
    const action = nextRole === "admin"
      ? `将「${member.display_name}」设为管理员`
      : `取消「${member.display_name}」的管理员权限`;
    if (window.confirm(`确认${action}？该账号需要重新登录。`)) {
      void mutate(() => updateAdminMember(member.id, { role: nextRole }), `已${action}`);
    }
  }

  return <section className="wb-history">
    <header className="wb-audit-head">
      <div><h1>成员账号管理</h1><p>管理同事登录账号与密码；重置密码、停用或删除后旧登录态立即失效</p></div>
      <div className="wb-chips">
        <button className="wb-chip" disabled={saving} onClick={() => openForm()}>＋ 新增成员账号</button>
        <button className="wb-chip" disabled={loading || saving} onClick={() => setRefresh(value => value + 1)}>刷新</button>
      </div>
    </header>
    {editingId !== null && <form className="wb-member-form" onSubmit={saveAccount}>
      <div className="wb-member-form-grid">
        <label>登录账号<input aria-label="成员登录账号" required value={username} onChange={e => setUsername(e.target.value)} /></label>
        <label>显示姓名<input aria-label="成员显示姓名" value={displayName} onChange={e => setDisplayName(e.target.value)} /></label>
        <label>登录密码<input aria-label="成员登录密码" type="password" autoComplete="new-password" minLength={4}
          required={!editingId} placeholder={editingId ? "留空保留原密码" : "至少 4 位"} value={password}
          onChange={e => setPassword(e.target.value)} /></label>
        <label>账号角色<select aria-label="账号角色" value={role}
          onChange={e => setRole(e.target.value === "admin" ? "admin" : "member")}>
          <option value="member">普通成员</option><option value="admin">管理员</option>
        </select></label>
        <label><input type="checkbox" checked={enabled} onChange={e => setEnabled(e.target.checked)} /> 启用账号</label>
      </div>
      {error && <p className="wb-switch-error" role="alert">{error}</p>}
      <div className="wb-chips">
        <button className="wb-chip" disabled={saving}>保存账号</button>
        <button className="wb-chip" type="button" disabled={saving} onClick={closeForm}>取消</button>
      </div>
    </form>}
    {error && editingId === null && <p className="wb-switch-error" role="alert">{error}</p>}
    <div className="wb-table-wrap"><table className="wb-table" aria-label="成员账号">
      <thead><tr>{["显示姓名", "登录账号", "角色", "状态", "更新时间", "操作"].map(label => <th key={label} scope="col">{label}</th>)}</tr></thead>
      <tbody>{members.map(m => <tr key={m.id}>
        <td>{m.display_name}</td><td>{m.username}</td>
        <td><span className="wb-role-pill" data-role={m.role}>{m.role === "admin" ? "管理员" : "普通成员"}</span></td>
        <td><span className="wb-status-pill" data-enabled={m.enabled}>{m.enabled ? "启用" : "已停用"}</span></td>
        <td><time dateTime={m.updated_at}>{new Date(m.updated_at).toLocaleString("zh-CN")}</time></td>
        <td><div className="wb-chips">
          <button className="wb-chip" disabled={saving || loading} onClick={() => openForm(m)}>编辑 / 改密</button>
          <button className="wb-chip" disabled={saving || loading} onClick={() => toggleRole(m)}>
            {m.role === "admin" ? "取消管理员" : "设为管理员"}
          </button>
          <button className="wb-chip" disabled={saving || loading} onClick={() =>
            void mutate(() => updateAdminMember(m.id, { enabled: !m.enabled }), m.enabled ? "账号已停用" : "账号已启用")
          }>{m.enabled ? "停用" : "启用"}</button>
          <button className="wb-chip" disabled={saving || loading} onClick={() => {
            if (window.confirm(`删除成员账号「${m.username}」？此操作无法撤销，旧登录态将立即失效。`)) {
              void mutate(() => deleteAdminMember(m.id), "成员账号已删除");
            }
          }}>删除</button>
        </div></td>
      </tr>)}</tbody>
    </table>
      {loading ? <div className="wb-empty" role="status">正在加载成员账号…</div>
        : !error && !members.length && <div className="wb-empty">暂无成员账号</div>}
    </div>
  </section>;
}
