import React, { useEffect, useState } from 'react';
import { motion } from 'framer-motion';
import { Network, Search } from 'lucide-react';
import { StatusBadge } from '../components/StatusBadge';

export const KnowledgeGraphPage: React.FC = () => {
  const [entities, setEntities] = useState<any[]>([]);
  const [rels, setRels] = useState<any[]>([]);
  const [entityType, setEntityType] = useState('all');
  const [q, setQ] = useState('');

  const loadGraph = async () => {
    const qs = new URLSearchParams();
    if (entityType !== 'all') qs.set('entity_type', entityType);
    if (q.trim()) qs.set('q', q.trim());
    const [eRes, rRes] = await Promise.all([
      fetch(`/api/knowledge-graph/entities?${qs.toString()}`),
      fetch('/api/knowledge-graph/relationships'),
    ]);
    if (eRes.ok) setEntities(await eRes.json());
    if (rRes.ok) setRels(await rRes.json());
  };

  useEffect(() => {
    loadGraph();
  }, [entityType, q]);

  const entityNameById: Record<string, string> = {};
  entities.forEach((e) => {
    entityNameById[e.id] = e.name;
  });

  return (
    <motion.div
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.22 }}
      className="space-y-6"
    >
      <div>
        <p className="text-xs font-semibold uppercase tracking-wider text-[#2E8B8B]">
          Cross-Investigation Entities
        </p>
        <h1 className="mt-1 text-2xl font-bold tracking-tight text-[#1B263B] sm:text-3xl">
          Knowledge Graph Explorer
        </h1>
        <p className="mt-1 text-sm text-[#526075]">
          Explore resolved entities, obligations, financial figures, and possible-match links across documents.
        </p>
      </div>

      <div className="flex flex-wrap items-center gap-3 rounded-xl border border-[#E7E2D8] bg-white p-4 shadow-card">
        <div className="relative flex-1 min-w-[220px]">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[#64748B]" />
          <input
            type="text"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Search entities..."
            className="w-full rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] py-2 pl-9 pr-3 text-sm"
          />
        </div>
        <select
          value={entityType}
          onChange={(e) => setEntityType(e.target.value)}
          className="rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] px-3 py-2 text-sm"
        >
          <option value="all">All Entity Types</option>
          <option value="Document">Document</option>
          <option value="Organization">Organization</option>
          <option value="Regulation">Regulation</option>
          <option value="FinancialValue">Financial Value</option>
          <option value="Obligation">Obligation</option>
          <option value="Claim">Claim</option>
          <option value="Date">Date</option>
        </select>
      </div>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-3">
          <div className="flex items-center gap-2">
            <Network className="h-4 w-4 text-[#4A6FA5]" />
            <h3 className="text-base font-semibold text-[#1B263B]">Entities ({entities.length})</h3>
          </div>
          <div className="max-h-[460px] space-y-2 overflow-y-auto">
            {entities.map((e) => (
              <div key={e.id} className="rounded-lg border border-[#F0ECE3] bg-[#FCFBF8] p-3 text-xs">
                <div className="flex items-center justify-between gap-2">
                  <StatusBadge label={e.entity_type} variant="info" />
                  <span className="text-[#64748B]">{(e.source_documents || []).length} doc(s)</span>
                </div>
                <p className="mt-1 font-semibold text-[#1B263B]">{e.name}</p>
              </div>
            ))}
          </div>
        </div>

        <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-3">
          <h3 className="text-base font-semibold text-[#1B263B]">Relationships ({rels.length})</h3>
          <div className="max-h-[460px] space-y-2 overflow-y-auto">
            {rels.map((r) => (
              <div key={r.id} className="rounded-lg border border-[#F0ECE3] bg-[#FCFBF8] p-3 text-xs">
                <div className="flex items-center justify-between gap-2">
                  <StatusBadge
                    label={r.relationship_type}
                    variant={r.is_possible_match ? 'warning' : 'default'}
                  />
                  <span className="font-mono text-[#64748B]">Conf: {(r.confidence * 100).toFixed(0)}%</span>
                </div>
                <p className="mt-1 text-[#1B263B]">
                  {entityNameById[r.source_entity_id] || r.source_entity_id} &rarr;{' '}
                  {entityNameById[r.target_entity_id] || r.target_entity_id}
                </p>
              </div>
            ))}
          </div>
        </div>
      </div>
    </motion.div>
  );
};
