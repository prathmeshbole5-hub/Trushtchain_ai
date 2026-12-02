import React, { useEffect, useState } from 'react';
import { motion } from 'framer-motion';
import { Users, Building2, UserPlus, Trash2, Shield } from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { StatusBadge } from '../components/StatusBadge';

interface MemberItem {
  membership_id: string;
  user_id: string;
  email: string;
  full_name: string;
  role: string;
  created_at: string;
}

export const AdminPage: React.FC = () => {
  const { activeOrgId, activeRole, refreshProfile } = useAuth();
  const [members, setMembers] = useState<MemberItem[]>([]);
  const [inviteEmail, setInviteEmail] = useState('');
  const [inviteRole, setInviteRole] = useState('Auditor');
  const [newOrgName, setNewOrgName] = useState('');
  const [retentionDays, setRetentionDays] = useState(365);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const loadMembers = async () => {
    if (!activeOrgId) return;
    const res = await fetch(`/api/organizations/${activeOrgId}/members`);
    if (res.ok) {
      setMembers(await res.json());
    }
  };

  useEffect(() => {
    loadMembers();
  }, [activeOrgId]);

  const handleInvite = async (e: React.FormEvent) => {
    e.preventDefault();
    setErr(null);
    setMsg(null);
    const res = await fetch(`/api/organizations/${activeOrgId}/members`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ email: inviteEmail, role: inviteRole }),
    });
    if (!res.ok) {
      const d = await res.json().catch(() => ({}));
      setErr(d.detail || 'Failed to invite member');
      return;
    }
    setInviteEmail('');
    setMsg('Member added / role updated.');
    await loadMembers();
  };

  const handleCreateOrg = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newOrgName.trim()) return;
    const res = await fetch('/api/organizations', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: newOrgName.trim(), retention_days: retentionDays }),
    });
    if (res.ok) {
      setNewOrgName('');
      setMsg('New organization created.');
      await refreshProfile();
    }
  };

  const handleSaveRetention = async () => {
    setErr(null);
    const res = await fetch(`/api/organizations/${activeOrgId}/retention`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ retention_days: retentionDays }),
    });
    if (res.ok) {
      setMsg(`Retention policy updated to ${retentionDays} days.`);
    } else {
      const d = await res.json().catch(() => ({}));
      setErr(d.detail || 'Permission denied');
    }
  };

  return (
    <motion.div
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.22 }}
      className="space-y-6"
    >
      <div>
        <p className="text-xs font-semibold uppercase tracking-wider text-[#2E8B8B]">
          Access Control &amp; Multi-Tenancy
        </p>
        <h1 className="mt-1 text-2xl font-bold tracking-tight text-[#1B263B] sm:text-3xl">
          Organization &amp; Role Administration
        </h1>
        <p className="mt-1 text-sm text-[#526075]">
          Active Organization: <span className="font-mono font-semibold">{activeOrgId}</span> &bull; Your Role:{' '}
          <StatusBadge label={activeRole} variant="info" />
        </p>
      </div>

      {msg && (
        <div className="rounded-xl border border-[#C6E5D6] bg-[#E7F4EE] p-3.5 text-xs font-semibold text-[#286B4F]">
          {msg}
        </div>
      )}
      {err && (
        <div className="rounded-xl border border-[#F3CBC1] bg-[#FCECE8] p-3.5 text-xs font-semibold text-[#A84832]">
          {err}
        </div>
      )}

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        {/* Invite Member */}
        <form onSubmit={handleInvite} className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-4">
          <div className="flex items-center gap-2 text-base font-semibold text-[#1B263B]">
            <UserPlus className="h-4 w-4 text-[#2E8B8B]" />
            Assign Member &amp; Role
          </div>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <input
              type="email"
              required
              value={inviteEmail}
              onChange={(e) => setInviteEmail(e.target.value)}
              placeholder="colleague@company.com"
              className="rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] px-3 py-2 text-sm"
            />
            <select
              value={inviteRole}
              onChange={(e) => setInviteRole(e.target.value)}
              className="rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] px-3 py-2 text-sm"
            >
              <option value="Organization Admin">Organization Admin</option>
              <option value="Auditor">Auditor</option>
              <option value="Reviewer">Reviewer</option>
              <option value="Viewer">Viewer</option>
            </select>
          </div>
          <button
            type="submit"
            className="rounded-lg bg-[#23354D] px-4 py-2 text-xs font-semibold text-white hover:bg-[#19273A]"
          >
            Add / Update Member
          </button>
        </form>

        {/* Create Organization & Retention */}
        <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-4">
          <div className="flex items-center gap-2 text-base font-semibold text-[#1B263B]">
            <Building2 className="h-4 w-4 text-[#4A6FA5]" />
            Organization &amp; Data Retention
          </div>
          <form onSubmit={handleCreateOrg} className="flex gap-2">
            <input
              type="text"
              value={newOrgName}
              onChange={(e) => setNewOrgName(e.target.value)}
              placeholder="New organization name..."
              className="flex-1 rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] px-3 py-2 text-sm"
            />
            <button
              type="submit"
              className="rounded-lg bg-[#2E8B8B] px-3.5 py-2 text-xs font-semibold text-white"
            >
              Create Org
            </button>
          </form>
          <div className="flex items-center gap-3 border-t border-[#F0ECE3] pt-3">
            <label className="text-xs font-semibold text-[#526075]">Retention (days):</label>
            <input
              type="number"
              min={1}
              max={3650}
              value={retentionDays}
              onChange={(e) => setRetentionDays(Number(e.target.value))}
              className="w-24 rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] px-2.5 py-1.5 text-sm"
            />
            <button
              type="button"
              onClick={handleSaveRetention}
              className="rounded-lg border border-[#E0D9CC] px-3 py-1.5 text-xs font-semibold text-[#23354D] hover:bg-[#F7F5EF]"
            >
              Save Policy
            </button>
          </div>
        </div>
      </div>

      {/* Members Table */}
      <div className="overflow-hidden rounded-xl border border-[#E7E2D8] bg-white shadow-card">
        <div className="flex items-center gap-2 border-b border-[#E7E2D8] px-5 py-4">
          <Users className="h-4 w-4 text-[#4A6FA5]" />
          <h3 className="text-base font-semibold text-[#1B263B]">Organization Members ({members.length})</h3>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead className="bg-[#FCFBF8] text-xs font-semibold uppercase text-[#526075]">
              <tr>
                <th className="px-5 py-3">Name</th>
                <th className="px-5 py-3">Email</th>
                <th className="px-5 py-3">Role</th>
                <th className="px-5 py-3 text-right">Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#F0ECE3]">
              {members.map((m) => (
                <tr key={m.membership_id}>
                  <td className="px-5 py-3 font-medium text-[#1B263B]">{m.full_name}</td>
                  <td className="px-5 py-3 text-[#526075]">{m.email}</td>
                  <td className="px-5 py-3">
                    <StatusBadge label={m.role} variant="info" />
                  </td>
                  <td className="px-5 py-3 text-right">
                    <button
                      onClick={async () => {
                        await fetch(`/api/organizations/${activeOrgId}/members/${m.membership_id}`, {
                          method: 'DELETE',
                        });
                        loadMembers();
                      }}
                      className="rounded p-1 text-[#64748B] hover:text-[#C8644B]"
                      title="Remove member"
                    >
                      <Trash2 className="h-4 w-4" />
                    </button>
                  </td>
                </tr>
              ))}
              {members.length === 0 && (
                <tr>
                  <td colSpan={4} className="px-5 py-6 text-center text-xs text-[#64748B]">
                    <Shield className="mx-auto mb-1 h-5 w-5 text-[#94A3B8]" />
                    Member list requires Organization Admin or Super Admin role.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </motion.div>
  );
};
