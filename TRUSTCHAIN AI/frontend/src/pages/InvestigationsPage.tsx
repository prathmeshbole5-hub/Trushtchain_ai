import React, { useEffect, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { motion } from 'framer-motion';
import { FolderKanban, Plus, ArrowUpRight, FileText } from 'lucide-react';
import { investigationApi } from '../services/investigationApi';
import { InvestigationItem } from '../types/investigation';
import { StatusBadge } from '../components/StatusBadge';
import { EmptyState } from '../components/EmptyState';

export const InvestigationsPage: React.FC = () => {
  const navigate = useNavigate();
  const [list, setList] = useState<InvestigationItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [showForm, setShowForm] = useState(false);
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [creating, setCreating] = useState(false);

  useEffect(() => {
    investigationApi
      .listInvestigations()
      .then(setList)
      .finally(() => setLoading(false));
  }, []);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim() || creating) return;
    setCreating(true);
    try {
      const created = await investigationApi.createInvestigation(name.trim(), description.trim() || undefined);
      navigate(`/investigations/${created.id}`);
    } finally {
      setCreating(false);
    }
  };

  return (
    <motion.div
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.22 }}
      className="space-y-6"
    >
      <div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-center">
        <div>
          <p className="text-xs font-semibold uppercase tracking-wider text-[#2E8B8B]">
            Multi-Document Intelligence
          </p>
          <h1 className="mt-1 text-2xl font-bold tracking-tight text-[#1B263B] sm:text-3xl">
            Investigation Workspaces
          </h1>
          <p className="mt-1 text-sm text-[#526075]">
            Analyze related proposals, financial reports, and vendor quotes collectively.
          </p>
        </div>
        <button
          onClick={() => setShowForm((s) => !s)}
          className="inline-flex items-center gap-2 rounded-lg bg-[#23354D] px-4 py-2.5 text-sm font-semibold text-white hover:bg-[#19273A]"
        >
          <Plus className="h-4 w-4" />
          New Investigation
        </button>
      </div>

      {showForm && (
        <form
          onSubmit={handleCreate}
          className="rounded-xl border border-[#DCE5EE] bg-white p-5 shadow-card space-y-4"
        >
          <h3 className="text-base font-semibold text-[#1B263B]">Create Investigation Workspace</h3>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <div>
              <label className="block text-xs font-semibold text-[#526075]">Investigation Name</label>
              <input
                type="text"
                required
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="e.g., Campus Solar Vendor & Cost Audit"
                className="mt-1 w-full rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] px-3 py-2 text-sm"
              />
            </div>
            <div>
              <label className="block text-xs font-semibold text-[#526075]">Description (Optional)</label>
              <input
                type="text"
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                placeholder="Scope, stakeholders, or review objective"
                className="mt-1 w-full rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] px-3 py-2 text-sm"
              />
            </div>
          </div>
          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={() => setShowForm(false)}
              className="rounded-lg border border-[#E0D9CC] px-3.5 py-2 text-xs font-semibold text-[#526075]"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={creating}
              className="rounded-lg bg-[#2E8B8B] px-4 py-2 text-xs font-semibold text-white hover:bg-[#257373]"
            >
              {creating ? 'Creating...' : 'Create Workspace'}
            </button>
          </div>
        </form>
      )}

      {loading ? (
        <div className="h-48 animate-pulse rounded-xl border border-[#E7E2D8] bg-white" />
      ) : list.length > 0 ? (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          {list.map((inv) => (
            <Link
              key={inv.id}
              to={`/investigations/${inv.id}`}
              className="group rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card transition-all hover:shadow-cardHover"
            >
              <div className="flex items-start justify-between gap-3">
                <div>
                  <span className="font-mono text-xs font-semibold text-[#4A6FA5]">{inv.id}</span>
                  <h3 className="mt-1 text-base font-bold text-[#1B263B] group-hover:text-[#2E8B8B]">
                    {inv.name}
                  </h3>
                </div>
                <StatusBadge label={inv.assessment || inv.processing_status} />
              </div>
              {inv.description && (
                <p className="mt-1.5 line-clamp-2 text-xs text-[#526075]">{inv.description}</p>
              )}
              <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-[#F0ECE3] pt-3 text-xs text-[#526075]">
                <span className="flex items-center gap-1.5">
                  <FileText className="h-3.5 w-3.5" />
                  {inv.documents.length} document(s) &bull; {inv.findings_count} cross-doc finding(s)
                </span>
                <span className="inline-flex items-center gap-1 font-semibold text-[#23354D]">
                  Open Workspace <ArrowUpRight className="h-3.5 w-3.5" />
                </span>
              </div>
            </Link>
          ))}
        </div>
      ) : (
        <EmptyState
          icon={FolderKanban}
          title="No multi-document investigations yet"
          description="Create an investigation workspace to upload multiple reports and detect cross-document discrepancies."
          action={
            <button
              onClick={() => setShowForm(true)}
              className="rounded-lg bg-[#23354D] px-4 py-2 text-sm font-semibold text-white"
            >
              Create First Investigation
            </button>
          }
        />
      )}
    </motion.div>
  );
};
