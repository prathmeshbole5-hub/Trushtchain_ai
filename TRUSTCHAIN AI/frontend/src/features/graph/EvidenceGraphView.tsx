import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  ReactFlow,
  Background,
  Controls,
  MiniMap,
  Node,
  Edge,
  Handle,
  Position,
  MarkerType,
  useNodesState,
  useEdgesState,
  NodeProps,
} from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import { RotateCcw, Search, Sparkles, X } from 'lucide-react';
import { api } from '../../services/api';
import { EvidenceGraph, GraphNodeData } from '../../types/audit';
import { StatusBadge } from '../../components/StatusBadge';

interface EvidenceGraphViewProps {
  auditId: string;
  onOpenPage?: (page: number) => void;
}

const NODE_STYLE_MAP: Record<
  string,
  { bg: string; border: string; badge: string; text: string; tag: string }
> = {
  report: {
    bg: 'bg-[#23354D]',
    border: 'border-[#19273A]',
    badge: 'bg-white/20 text-white',
    text: 'text-white',
    tag: 'Report',
  },
  claim: {
    bg: 'bg-[#F3F7FC]',
    border: 'border-[#4A6FA5]',
    badge: 'bg-[#4A6FA5] text-white',
    text: 'text-[#1B263B]',
    tag: 'Claim',
  },
  evidence_supporting: {
    bg: 'bg-[#EDF7F2]',
    border: 'border-[#3A8E6B]',
    badge: 'bg-[#3A8E6B] text-white',
    text: 'text-[#1B263B]',
    tag: 'Supporting',
  },
  evidence_contradicting: {
    bg: 'bg-[#FDF0ED]',
    border: 'border-[#C8644B]',
    badge: 'bg-[#C8644B] text-white',
    text: 'text-[#1B263B]',
    tag: 'Contradicting',
  },
  evidence_neutral: {
    bg: 'bg-[#F4F7FA]',
    border: 'border-[#7E96B5]',
    badge: 'bg-[#7E96B5] text-white',
    text: 'text-[#1B263B]',
    tag: 'Evidence',
  },
  source: {
    bg: 'bg-[#EBF6F6]',
    border: 'border-[#2E8B8B]',
    badge: 'bg-[#2E8B8B] text-white',
    text: 'text-[#1B263B]',
    tag: 'Source',
  },
  contradiction: {
    bg: 'bg-[#FCECE8]',
    border: 'border-[#C8644B]',
    badge: 'bg-[#C8644B] text-white',
    text: 'text-[#1B263B]',
    tag: 'Contradiction',
  },
  missing_info: {
    bg: 'bg-[#FBF3E2]',
    border: 'border-[#D49A35]',
    badge: 'bg-[#D49A35] text-white',
    text: 'text-[#1B263B]',
    tag: 'Missing Info',
  },
  assessment: {
    bg: 'bg-[#F3F0FA]',
    border: 'border-[#6B5B95]',
    badge: 'bg-[#6B5B95] text-white',
    text: 'text-[#1B263B]',
    tag: 'Assessment',
  },
};

const CustomGraphNode: React.FC<NodeProps> = React.memo(({ data, selected }) => {
  const nodeData = data as unknown as GraphNodeData & { styleKey: string; dimmed?: boolean };
  const palette = NODE_STYLE_MAP[nodeData.styleKey] || NODE_STYLE_MAP.claim;

  return (
    <div
      className={`w-56 rounded-xl border-2 px-3 py-2.5 shadow-sm transition-all ${palette.bg} ${palette.border} ${
        selected ? 'ring-4 ring-[#4A6FA5]/30 shadow-md' : ''
      } ${nodeData.dimmed ? 'opacity-25' : 'opacity-100'}`}
    >
      <Handle type="target" position={Position.Left} className="!h-2 !w-2 !bg-[#526075]" />
      <div className="flex items-center justify-between gap-2">
        <span className={`rounded px-1.5 py-0.5 text-[10px] font-bold uppercase ${palette.badge}`}>
          {palette.tag}
        </span>
      </div>
      <p className={`mt-1.5 truncate text-xs font-bold ${palette.text}`}>{nodeData.label}</p>
      {nodeData.subtitle && (
        <p
          className={`mt-0.5 line-clamp-2 text-[11px] leading-snug ${
            nodeData.node_type === 'report' ? 'text-white/80' : 'text-[#526075]'
          }`}
        >
          {nodeData.subtitle}
        </p>
      )}
      <Handle type="source" position={Position.Right} className="!h-2 !w-2 !bg-[#526075]" />
    </div>
  );
});

const nodeTypes = { trustNode: CustomGraphNode };

function computeLayeredLayout(
  graph: EvidenceGraph,
  categoryFilter: string,
  relFilter: string,
  searchQuery: string,
  highlightMode: 'all' | 'supporting' | 'contradicting'
): { nodes: Node[]; edges: Edge[] } {
  const q = searchQuery.trim().toLowerCase();

  // Filter claims first if category or search is active
  const visibleNodeIds = new Set<string>();
  const claimNodes = graph.nodes.filter((n) => n.node_type === 'claim');
  const matchingClaimIds = new Set<string>();

  for (const cn of claimNodes) {
    const catOk = categoryFilter === 'all' || cn.data?.category === categoryFilter;
    const textOk =
      !q ||
      cn.label.toLowerCase().includes(q) ||
      (cn.subtitle || '').toLowerCase().includes(q) ||
      String(cn.data?.full_text || '').toLowerCase().includes(q);
    if (catOk && textOk) {
      matchingClaimIds.add(cn.id);
    }
  }

  for (const n of graph.nodes) {
    if (n.node_type === 'report' || n.node_type === 'assessment' || n.node_type === 'source') {
      visibleNodeIds.add(n.id);
    } else if (n.node_type === 'claim') {
      if (matchingClaimIds.has(n.id)) visibleNodeIds.add(n.id);
    } else if (n.node_type === 'evidence') {
      const rel = String(n.data?.relationship_type || '');
      const relOk = relFilter === 'all' || rel === relFilter;
      const connectedToVisibleClaim = graph.edges.some(
        (e) => e.source === n.id && matchingClaimIds.has(e.target)
      );
      if (relOk && connectedToVisibleClaim) visibleNodeIds.add(n.id);
    } else {
      // contradictions & missing info
      const connected = graph.edges.some(
        (e) =>
          (e.source === n.id && matchingClaimIds.has(e.target)) ||
          (e.target === n.id && matchingClaimIds.has(e.source)) ||
          (e.target === n.id && e.source.startsWith('report-'))
      );
      if (connected || (categoryFilter === 'all' && !q)) {
        visibleNodeIds.add(n.id);
      }
    }
  }

  // Group visible nodes into horizontal columns by semantic role
  const columns: Record<string, GraphNodeData[]> = {
    col0: [], // Report
    col1: [], // Evidence & Contradictions
    col2: [], // Claims
    col3: [], // Sources & Missing Info
    col4: [], // Assessment
  };

  for (const n of graph.nodes) {
    if (!visibleNodeIds.has(n.id)) continue;
    if (n.node_type === 'report') columns.col0.push(n);
    else if (n.node_type === 'evidence' || n.node_type === 'contradiction') columns.col1.push(n);
    else if (n.node_type === 'claim') columns.col2.push(n);
    else if (n.node_type === 'source' || n.node_type === 'missing_info') columns.col3.push(n);
    else columns.col4.push(n);
  }

  const colX: Record<string, number> = {
    col0: 40,
    col1: 330,
    col2: 640,
    col3: 950,
    col4: 1260,
  };

  const rfNodes: Node[] = [];
  Object.entries(columns).forEach(([colKey, list]) => {
    const x = colX[colKey];
    list.forEach((n, idx) => {
      let styleKey: string = n.node_type;
      if (n.node_type === 'evidence') {
        const rel = String(n.data?.relationship_type || '');
        styleKey =
          rel === 'Supporting'
            ? 'evidence_supporting'
            : rel === 'Contradicting'
            ? 'evidence_contradicting'
            : 'evidence_neutral';
      }

      let dimmed = false;
      if (highlightMode === 'supporting') {
        dimmed = !(
          n.node_type === 'claim' ||
          styleKey === 'evidence_supporting' ||
          n.node_type === 'assessment'
        );
      } else if (highlightMode === 'contradicting') {
        dimmed = !(
          n.node_type === 'claim' ||
          styleKey === 'evidence_contradicting' ||
          n.node_type === 'contradiction'
        );
      }

      rfNodes.push({
        id: n.id,
        type: 'trustNode',
        position: { x, y: 60 + idx * 125 },
        data: { ...n, styleKey, dimmed },
      });
    });
  });

  const rfEdges: Edge[] = graph.edges
    .filter((e) => visibleNodeIds.has(e.source) && visibleNodeIds.has(e.target))
    .map((e) => {
      let stroke = '#94A3B8';
      let strokeWidth = 1.5;
      let animated = false;
      if (e.edge_type === 'supports') {
        stroke = '#3A8E6B';
        strokeWidth = 2.2;
      } else if (e.edge_type === 'contradicts') {
        stroke = '#C8644B';
        strokeWidth = 2.4;
        animated = true;
      } else if (e.edge_type === 'missing') {
        stroke = '#D49A35';
      } else if (e.edge_type === 'references') {
        stroke = '#2E8B8B';
      } else if (e.edge_type === 'contributes') {
        stroke = '#6B5B95';
      }

      const dimmed =
        (highlightMode === 'supporting' && e.edge_type !== 'supports') ||
        (highlightMode === 'contradicting' && e.edge_type !== 'contradicts');

      return {
        id: e.id,
        source: e.source,
        target: e.target,
        label: e.label,
        animated,
        markerEnd: { type: MarkerType.ArrowClosed, color: stroke },
        style: {
          stroke,
          strokeWidth,
          opacity: dimmed ? 0.15 : 0.85,
        },
        labelStyle: { fontSize: 10, fill: '#526075', fontWeight: 600 },
        labelBgStyle: { fill: '#FCFBF8', fillOpacity: 0.9 },
      };
    });

  return { nodes: rfNodes, edges: rfEdges };
}

export const EvidenceGraphView: React.FC<EvidenceGraphViewProps> = ({ auditId, onOpenPage }) => {
  const [graphData, setGraphData] = useState<EvidenceGraph | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [categoryFilter, setCategoryFilter] = useState('all');
  const [relFilter, setRelFilter] = useState('all');
  const [searchQuery, setSearchQuery] = useState('');
  const [highlightMode, setHighlightMode] = useState<'all' | 'supporting' | 'contradicting'>('all');
  const [selectedNode, setSelectedNode] = useState<GraphNodeData | null>(null);

  const [nodes, setNodes, onNodesChange] = useNodesState<Node>([]);
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>([]);

  useEffect(() => {
    let active = true;
    setLoading(true);
    api
      .getEvidenceGraph(auditId)
      .then((res) => {
        if (active) {
          setGraphData(res);
          setError(null);
        }
      })
      .catch((err) => {
        if (active) setError(err instanceof Error ? err.message : 'Failed to load evidence graph');
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [auditId]);

  const categories = useMemo(() => {
    if (!graphData) return [];
    const cats = new Set<string>();
    graphData.nodes
      .filter((n) => n.node_type === 'claim' && n.data?.category)
      .forEach((n) => cats.add(String(n.data.category)));
    return Array.from(cats);
  }, [graphData]);

  const applyLayout = useCallback(() => {
    if (!graphData) return;
    const layout = computeLayeredLayout(
      graphData,
      categoryFilter,
      relFilter,
      searchQuery,
      highlightMode
    );
    setNodes(layout.nodes);
    setEdges(layout.edges);
  }, [graphData, categoryFilter, relFilter, searchQuery, highlightMode, setNodes, setEdges]);

  useEffect(() => {
    applyLayout();
  }, [applyLayout]);

  if (loading) {
    return <div className="h-[540px] animate-pulse rounded-xl border border-[#E7E2D8] bg-white" />;
  }

  if (error || !graphData) {
    return (
      <div className="rounded-xl border border-[#F3CBC1] bg-[#FCECE8] p-5 text-sm text-[#A84832]">
        {error || 'Unable to build evidence graph.'}
      </div>
    );
  }

  return (
    <div className="space-y-4">
      {/* Controls & Filters */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[#E7E2D8] bg-white p-4 shadow-card">
        <div className="flex flex-wrap items-center gap-2.5">
          <div className="relative">
            <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[#64748B]" />
            <input
              type="text"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Search claims..."
              className="w-44 rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] py-1.5 pl-8 pr-2.5 text-xs text-[#1B263B]"
            />
          </div>
          <select
            value={categoryFilter}
            onChange={(e) => setCategoryFilter(e.target.value)}
            className="rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] px-2.5 py-1.5 text-xs font-medium text-[#1B263B]"
          >
            <option value="all">All Claim Categories</option>
            {categories.map((c) => (
              <option key={c} value={c}>
                {c}
              </option>
            ))}
          </select>
          <select
            value={relFilter}
            onChange={(e) => setRelFilter(e.target.value)}
            className="rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] px-2.5 py-1.5 text-xs font-medium text-[#1B263B]"
          >
            <option value="all">All Evidence Relationships</option>
            <option value="Supporting">Supporting</option>
            <option value="Contradicting">Contradicting</option>
            <option value="Neutral">Neutral</option>
            <option value="Insufficient to determine">Insufficient to determine</option>
          </select>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            onClick={() =>
              setHighlightMode((m) => (m === 'supporting' ? 'all' : 'supporting'))
            }
            className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-semibold transition-colors ${
              highlightMode === 'supporting'
                ? 'border-[#3A8E6B] bg-[#E7F4EE] text-[#286B4F]'
                : 'border-[#E0D9CC] bg-[#FCFBF8] text-[#526075]'
            }`}
          >
            <Sparkles className="h-3.5 w-3.5" />
            Highlight Supporting
          </button>
          <button
            onClick={() =>
              setHighlightMode((m) => (m === 'contradicting' ? 'all' : 'contradicting'))
            }
            className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-semibold transition-colors ${
              highlightMode === 'contradicting'
                ? 'border-[#C8644B] bg-[#FCECE8] text-[#A84832]'
                : 'border-[#E0D9CC] bg-[#FCFBF8] text-[#526075]'
            }`}
          >
            Highlight Contradictions
          </button>
          <button
            onClick={() => {
              setCategoryFilter('all');
              setRelFilter('all');
              setSearchQuery('');
              setHighlightMode('all');
              applyLayout();
            }}
            className="inline-flex items-center gap-1.5 rounded-lg border border-[#E0D9CC] bg-white px-2.5 py-1.5 text-xs font-semibold text-[#23354D] hover:bg-[#F7F5EF]"
          >
            <RotateCcw className="h-3.5 w-3.5" />
            Reset Layout
          </button>
        </div>
      </div>

      {/* Graph Canvas + Legend + Inspector */}
      <div className="relative h-[580px] overflow-hidden rounded-xl border border-[#E7E2D8] bg-[#FCFBF8] shadow-card">
        <ReactFlow
          nodes={nodes}
          edges={edges}
          onNodesChange={onNodesChange}
          onEdgesChange={onEdgesChange}
          nodeTypes={nodeTypes}
          onNodeClick={(_, node) => setSelectedNode(node.data as unknown as GraphNodeData)}
          fitView
          minZoom={0.25}
          maxZoom={1.75}
        >
          <Background color="#E7E2D8" gap={20} />
          <Controls />
          <MiniMap
            nodeColor={(n) => {
              const sk = (n.data as Record<string, string>)?.styleKey;
              if (sk === 'report') return '#23354D';
              if (sk === 'evidence_supporting') return '#3A8E6B';
              if (sk === 'evidence_contradicting' || sk === 'contradiction') return '#C8644B';
              if (sk === 'source') return '#2E8B8B';
              if (sk === 'missing_info') return '#D49A35';
              if (sk === 'assessment') return '#6B5B95';
              return '#4A6FA5';
            }}
            maskColor="rgba(247, 245, 239, 0.7)"
          />
        </ReactFlow>

        {/* Legend */}
        <div className="pointer-events-auto absolute bottom-3 left-14 z-10 flex flex-wrap items-center gap-3 rounded-lg border border-[#E7E2D8] bg-white/95 px-3 py-2 text-[11px] font-medium text-[#526075] shadow-sm">
          {[
            { label: 'Report', color: '#23354D' },
            { label: 'Claim', color: '#4A6FA5' },
            { label: 'Supporting', color: '#3A8E6B' },
            { label: 'Contradicting', color: '#C8644B' },
            { label: 'Source', color: '#2E8B8B' },
            { label: 'Missing Info', color: '#D49A35' },
            { label: 'Assessment', color: '#6B5B95' },
          ].map((item) => (
            <span key={item.label} className="flex items-center gap-1.5">
              <span
                className="h-2.5 w-2.5 rounded-full"
                style={{ backgroundColor: item.color }}
              />
              {item.label}
            </span>
          ))}
        </div>

        {/* Node Inspector Drawer */}
        {selectedNode && (
          <div className="absolute right-3 top-3 z-20 w-80 rounded-xl border border-[#E7E2D8] bg-white p-4 shadow-lg">
            <div className="flex items-start justify-between gap-2">
              <div>
                <StatusBadge label={selectedNode.node_type.replace('_', ' ')} />
                <h4 className="mt-1.5 text-sm font-bold text-[#1B263B]">{selectedNode.label}</h4>
              </div>
              <button
                onClick={() => setSelectedNode(null)}
                className="rounded p-1 text-[#526075] hover:bg-[#F7F5EF]"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <p className="mt-2 text-xs leading-relaxed text-[#526075]">
              {String(selectedNode.data?.full_text || selectedNode.data?.description || selectedNode.subtitle || '')}
            </p>
            <div className="mt-3 space-y-1 border-t border-[#F0ECE3] pt-2.5 text-xs text-[#526075]">
              {selectedNode.data?.page_number !== undefined && selectedNode.data?.page_number !== null && (
                <div className="flex items-center justify-between">
                  <span>Source Page:</span>
                  {onOpenPage ? (
                    <button
                      onClick={() => onOpenPage(Number(selectedNode.data.page_number))}
                      className="font-semibold text-[#4A6FA5] underline"
                    >
                      Open Page {String(selectedNode.data.page_number)}
                    </button>
                  ) : (
                    <span className="font-semibold">Page {String(selectedNode.data.page_number)}</span>
                  )}
                </div>
              )}
              {Boolean(selectedNode.data?.verification_status) && (
                <div className="flex items-center justify-between gap-2">
                  <span>Verification:</span>
                  <span className="font-semibold text-[#1B263B]">
                    {String(selectedNode.data.verification_status)}
                  </span>
                </div>
              )}
              {selectedNode.data?.similarity_score !== undefined && (
                <div className="flex items-center justify-between">
                  <span>TF-IDF Similarity:</span>
                  <span className="font-semibold text-[#1B263B]">
                    {(Number(selectedNode.data.similarity_score) * 100).toFixed(0)}%
                  </span>
                </div>
              )}
            </div>
          </div>
        )}
      </div>
    </div>
  );
};
