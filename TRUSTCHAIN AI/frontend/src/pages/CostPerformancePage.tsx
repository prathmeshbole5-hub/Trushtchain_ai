import React, { useEffect, useState } from 'react';
import { motion } from 'framer-motion';
import { Coins, Cpu, Zap, Database } from 'lucide-react';
import { KpiCard } from '../components/KpiCard';
import { StatusBadge } from '../components/StatusBadge';

export const CostPerformancePage: React.FC = () => {
  const [data, setData] = useState<any>(null);

  useEffect(() => {
    fetch('/api/analytics/llm-usage')
      .then((r) => (r.ok ? r.json() : null))
      .then(setData);
  }, []);

  return (
    <motion.div initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} className="space-y-6">
      <div>
        <p className="text-xs font-semibold uppercase tracking-wider text-[#2E8B8B]">
          Cost &amp; Efficiency Optimization
        </p>
        <h1 className="mt-1 text-2xl font-bold text-[#1B263B] sm:text-3xl">
          AI Cost, Routing &amp; Cache Performance
        </h1>
      </div>

      {data && (
        <>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <KpiCard
              label="Total Tokens"
              value={data.total_tokens}
              subtitle={`${data.total_calls} tracked call(s)`}
              icon={Cpu}
              accentColor="blue"
            />
            <KpiCard
              label="Estimated Cost (USD)"
              value={`$${data.total_estimated_cost_usd}`}
              subtitle={`Pricing: ${data.pricing_table_version}`}
              icon={Coins}
              accentColor="mustard"
            />
            <KpiCard
              label="Avg Model Latency"
              value={`${data.avg_duration_ms} ms`}
              subtitle="Per recorded execution"
              icon={Zap}
              accentColor="teal"
            />
            <KpiCard
              label="Cache Hits"
              value={data.cache_hits}
              subtitle={`${data.cache_entries} versioned cache entries`}
              icon={Database}
              accentColor="green"
            />
          </div>

          <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-3">
            <h3 className="text-base font-semibold text-[#1B263B]">Model Routing Policy</h3>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3 text-xs">
              {Object.entries(data.routing_examples || {}).map(([task, info]: [string, any]) => (
                <div key={task} className="rounded-lg border border-[#F0ECE3] bg-[#FCFBF8] p-3">
                  <p className="font-semibold text-[#1B263B]">{task}</p>
                  <p className="mt-1 font-mono text-[#526075]">
                    {info.route} &bull; {info.model}
                  </p>
                </div>
              ))}
            </div>
          </div>

          <div className="overflow-hidden rounded-xl border border-[#E7E2D8] bg-white shadow-card">
            <div className="border-b border-[#E7E2D8] px-5 py-4">
              <h3 className="text-base font-semibold text-[#1B263B]">Recent Usage Records</h3>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead className="bg-[#FCFBF8] text-xs font-semibold uppercase text-[#526075]">
                  <tr>
                    <th className="px-5 py-3">Task Type</th>
                    <th className="px-5 py-3">Provider / Model</th>
                    <th className="px-5 py-3">Tokens</th>
                    <th className="px-5 py-3">Est. Cost</th>
                    <th className="px-5 py-3">Duration</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#F0ECE3]">
                  {data.recent_records.map((r: any) => (
                    <tr key={r.id}>
                      <td className="px-5 py-3 text-xs font-semibold">{r.task_type}</td>
                      <td className="px-5 py-3 text-xs text-[#526075]">
                        <StatusBadge label={`${r.provider}:${r.model_name}`} />
                      </td>
                      <td className="px-5 py-3 tabular-nums text-xs">{r.tokens}</td>
                      <td className="px-5 py-3 font-mono text-xs">${r.estimated_cost_usd}</td>
                      <td className="px-5 py-3 tabular-nums text-xs">{r.duration_ms} ms</td>
                    </tr>
                  ))}
                  {data.recent_records.length === 0 && (
                    <tr>
                      <td colSpan={5} className="px-5 py-6 text-center text-xs text-[#64748B]">
                        No cost records logged yet.
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </>
      )}
    </motion.div>
  );
};
