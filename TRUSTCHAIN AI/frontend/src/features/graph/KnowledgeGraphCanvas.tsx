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
  ReactFlowInstance,
} from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import { Focus, RotateCcw } from 'lucide-react';
import {
  getEntityPalette,
  KgEntity,
  KgRelationship,
  KgSelection,
} from '../../types/knowledgeGraph';

interface KnowledgeGraphCanvasProps {
  entities: KgEntity[];
  relationships: KgRelationship[];
  selection: KgSelection;
  onSelectEntity: (entityId: string) => void;
  onSelectRelationship: (relationshipId: string) => void;
  onClearSelection: () => void;
}

interface CanvasNodeData extends Record<string, unknown> {
  label: string;
  entityType: string;
  docCount: number;
  relCount: number;
  dimmed: boolean;
  isNeighbor: boolean;
}

const MAX_CANVAS_NODES = 65;

function getColumnIndex(entityType: string): number {
  switch (entityType) {
    case 'Document':
      return 0;
    case 'Organization':
    case 'Vendor':
    case 'Person':
      return 1;
    case 'Claim':
    case 'Obligation':
    case 'Regulation':
      return 2;
    case 'Invoice':
    case 'Purchase Order':
    case 'FinancialValue':
    case 'Date':
    default:
      return 3;
  }
}

const KgEntityNode: React.FC<NodeProps> = React.memo(({ data, selected }) => {
  const nodeData = data as CanvasNodeData;
  const palette = getEntityPalette(nodeData.entityType);
  const isDoc = nodeData.entityType === 'Document';

  return (
    <div
      className={`w-56 rounded-xl border-2 px-3 py-2.5 shadow-sm transition-all ${palette.nodeBg} ${palette.border} ${
        selected
          ? 'ring-4 ring-[#2E8B8B]/30 shadow-md'
          : nodeData.isNeighbor
            ? 'ring-2 ring-[#4A6FA5]/30'
            : ''
      } ${nodeData.dimmed ? 'opacity-25' : 'opacity-100'}`}
    >
      <Handle type="target" position={Position.Left} className="!h-2 !w-2 !bg-[#526075]" />
      <div className="flex items-center justify-between gap-2">
        <span className={`rounded px-1.5 py-0.5 text-[10px] font-bold uppercase tracking-wide ${palette.tagBg}`}>
          {nodeData.entityType}
        </span>
        <span className={`text-[10px] font-medium tabular-nums ${isDoc ? 'text-white/80' : 'text-[#526075]'}`}>
          {nodeData.relCount} links
        </span>
      </div>
      <p className={`mt-1.5 truncate text-xs font-bold ${isDoc ? 'text-white' : 'text-[#1B263B]'}`} title={nodeData.label}>
        {nodeData.label}
      </p>
      <p className={`mt-0.5 text-[10px] ${isDoc ? 'text-white/75' : 'text-[#526075]'}`}>
        {nodeData.docCount} {nodeData.docCount === 1 ? 'document' : 'documents'}
      </p>
      <Handle type="source" position={Position.Right} className="!h-2 !w-2 !bg-[#526075]" />
    </div>
  );
});
KgEntityNode.displayName = 'KgEntityNode';

const nodeTypes = { kgEntity: KgEntityNode };

const KnowledgeGraphCanvas: React.FC<KnowledgeGraphCanvasProps> = ({
  entities,
  relationships,
  selection,
  onSelectEntity,
  onSelectRelationship,
  onClearSelection,
}) => {
  const [rfInstance, setRfInstance] = useState<ReactFlowInstance | null>(null);
  const [focusNeighborhoodOnly, setFocusNeighborhoodOnly] = useState(false);

  const selectedEntityId = selection?.kind === 'entity' ? selection.id : null;
  const selectedRelId = selection?.kind === 'relationship' ? selection.id : null;

  // Degree count map so most-connected nodes appear first if graph exceeds cap
  const degreeMap = useMemo(() => {
    const counts = new Map<string, number>();
    for (const r of relationships) {
      counts.set(r.source_entity_id, (counts.get(r.source_entity_id) || 0) + 1);
      counts.set(r.target_entity_id, (counts.get(r.target_entity_id) || 0) + 1);
    }
    return counts;
  }, [relationships]);

  // Direct neighbor sets for selected entity or selected relationship
  const { highlightEntityIds, highlightRelIds } = useMemo(() => {
    const entitySet = new Set<string>();
    const relSet = new Set<string>();

    if (selectedEntityId) {
      entitySet.add(selectedEntityId);
      for (const rel of relationships) {
        if (rel.source_entity_id === selectedEntityId || rel.target_entity_id === selectedEntityId) {
          relSet.add(rel.id);
          entitySet.add(rel.source_entity_id);
          entitySet.add(rel.target_entity_id);
        }
      }
    } else if (selectedRelId) {
      const targetRel = relationships.find((r) => r.id === selectedRelId);
      if (targetRel) {
        relSet.add(targetRel.id);
        entitySet.add(targetRel.source_entity_id);
        entitySet.add(targetRel.target_entity_id);
      }
    }

    return { highlightEntityIds: entitySet, highlightRelIds: relSet };
  }, [relationships, selectedEntityId, selectedRelId]);

  const { visibleEntities, visibleRelationships, isCapped } = useMemo(() => {
    const entityById = new Map(entities.map((e) => [e.id, e]));

    // Only keep relationships whose both endpoints exist in provided entities list
    const validRels = relationships.filter(
      (r) => entityById.has(r.source_entity_id) && entityById.has(r.target_entity_id)
    );

    if (focusNeighborhoodOnly && highlightEntityIds.size > 0) {
      const subEntities = entities.filter((e) => highlightEntityIds.has(e.id));
      const subRels = validRels.filter(
        (r) => highlightEntityIds.has(r.source_entity_id) && highlightEntityIds.has(r.target_entity_id)
      );
      return {
        visibleEntities: subEntities,
        visibleRelationships: subRels,
        isCapped: false,
      };
    }

    if (entities.length <= MAX_CANVAS_NODES) {
      return {
        visibleEntities: entities,
        visibleRelationships: validRels,
        isCapped: false,
      };
    }

    // Prioritize selected neighborhood first, then highest degree nodes
    const prioritized = [...entities].sort((a, b) => {
      const aSel = highlightEntityIds.has(a.id) ? 1 : 0;
      const bSel = highlightEntityIds.has(b.id) ? 1 : 0;
      if (aSel !== bSel) return bSel - aSel;
      return (degreeMap.get(b.id) || 0) - (degreeMap.get(a.id) || 0);
    });

    const sliced = prioritized.slice(0, MAX_CANVAS_NODES);
    const slicedIds = new Set(sliced.map((e) => e.id));
    const slicedRels = validRels.filter(
      (r) => slicedIds.has(r.source_entity_id) && slicedIds.has(r.target_entity_id)
    );

    return {
      visibleEntities: sliced,
      visibleRelationships: slicedRels,
      isCapped: true,
    };
  }, [entities, relationships, degreeMap, highlightEntityIds, focusNeighborhoodOnly]);

  const { computedNodes, computedEdges } = useMemo(() => {
    const hasActiveFocus = highlightEntityIds.size > 0;
    const columns: Record<number, KgEntity[]> = { 0: [], 1: [], 2: [], 3: [] };

    for (const entity of visibleEntities) {
      const col = getColumnIndex(entity.entity_type);
      columns[col].push(entity);
    }

    // Sort within columns by degree descending then alphabetically for deterministic layout
    for (const colKey of Object.keys(columns)) {
      const idx = Number(colKey);
      columns[idx].sort((a, b) => {
        const degDiff = (degreeMap.get(b.id) || 0) - (degreeMap.get(a.id) || 0);
        if (degDiff !== 0) return degDiff;
        return a.name.localeCompare(b.name);
      });
    }

    const nonEmptyCols = [0, 1, 2, 3].filter((col) => columns[col].length > 0);
    const colPositions = new Map<number, number>();
    nonEmptyCols.forEach((col, visualIdx) => {
      colPositions.set(col, visualIdx * 310);
    });

    const maxRows = Math.max(1, ...nonEmptyCols.map((c) => columns[c].length));
    const totalHeight = maxRows * 116;

    const nodes: Node[] = [];
    for (const col of nonEmptyCols) {
      const colEntities = columns[col];
      const colHeight = colEntities.length * 116;
      const yOffset = Math.max(0, (totalHeight - colHeight) / 2);

      colEntities.forEach((entity, rowIdx) => {
        const isHighlighted = highlightEntityIds.has(entity.id);
        nodes.push({
          id: entity.id,
          type: 'kgEntity',
          position: {
            x: colPositions.get(col) || 0,
            y: yOffset + rowIdx * 116,
          },
          selected: entity.id === selectedEntityId,
          data: {
            label: entity.name,
            entityType: entity.entity_type,
            docCount: entity.source_documents?.length || 0,
            relCount: degreeMap.get(entity.id) || 0,
            dimmed: hasActiveFocus && !isHighlighted,
            isNeighbor: hasActiveFocus && isHighlighted && entity.id !== selectedEntityId,
          } satisfies CanvasNodeData,
        });
      });
    }

    const edges: Edge[] = visibleRelationships.map((rel) => {
      const isHighlighted = highlightRelIds.has(rel.id);
      const dimmed = hasActiveFocus && !isHighlighted;
      const color = isHighlighted
        ? '#2E8B8B'
        : rel.is_possible_match
          ? '#D49A35'
          : '#7E96B5';

      return {
        id: rel.id,
        source: rel.source_entity_id,
        target: rel.target_entity_id,
        type: 'smoothstep',
        animated: isHighlighted && rel.is_possible_match,
        label: `${rel.relationship_type} (${Math.round((rel.confidence || 0) * 100)}%)`,
        labelStyle: {
          fontSize: 10,
          fontWeight: isHighlighted ? 700 : 500,
          fill: isHighlighted ? '#1B263B' : '#526075',
        },
        labelBgStyle: {
          fill: '#FCFBF8',
          fillOpacity: dimmed ? 0.3 : 0.92,
        },
        labelBgPadding: [4, 2],
        labelBgBorderRadius: 4,
        style: {
          stroke: color,
          strokeWidth: isHighlighted ? 2.5 : 1.5,
          strokeDasharray: rel.is_possible_match ? '5 4' : undefined,
          opacity: dimmed ? 0.18 : 1,
        },
        markerEnd: {
          type: MarkerType.ArrowClosed,
          color,
          width: 16,
          height: 16,
        },
      };
    });

    return { computedNodes: nodes, computedEdges: edges };
  }, [
    visibleEntities,
    visibleRelationships,
    degreeMap,
    highlightEntityIds,
    highlightRelIds,
    selectedEntityId,
  ]);

  const [nodes, setNodes, onNodesChange] = useNodesState(computedNodes);
  const [edges, setEdges, onEdgesChange] = useEdgesState(computedEdges);

  useEffect(() => {
    setNodes(computedNodes);
    setEdges(computedEdges);
  }, [computedNodes, computedEdges, setNodes, setEdges]);

  const handleResetView = useCallback(() => {
    setFocusNeighborhoodOnly(false);
    onClearSelection();
    if (rfInstance) {
      window.setTimeout(() => rfInstance.fitView({ padding: 0.2, duration: 250 }), 40);
    }
  }, [onClearSelection, rfInstance]);

  if (entities.length === 0) {
    return (
      <div className="flex h-64 items-center justify-center rounded-xl border border-dashed border-[#D6D0C4] bg-[#FAF8F4] px-6 text-center text-sm text-[#526075]">
        No matching entities are available to render in the graph canvas.
      </div>
    );
  }

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[#E7E2D8] bg-[#FAF8F4] px-3.5 py-2 text-xs text-[#526075]">
        <div className="flex flex-wrap items-center gap-3">
          <span>
            Showing <strong className="text-[#1B263B] tabular-nums">{visibleEntities.length}</strong> of{' '}
            <strong className="text-[#1B263B] tabular-nums">{entities.length}</strong> entities and{' '}
            <strong className="text-[#1B263B] tabular-nums">{visibleRelationships.length}</strong> connections
          </span>
          {isCapped && (
            <span className="rounded-full bg-[#FEF6E6] px-2 py-0.5 text-[11px] font-medium text-[#9A5B13]">
              Capped at {MAX_CANVAS_NODES} nodes for clarity — filter or select an entity to focus
            </span>
          )}
        </div>

        <div className="flex items-center gap-2">
          {(selectedEntityId || selectedRelId) && (
            <button
              type="button"
              onClick={() => setFocusNeighborhoodOnly((prev) => !prev)}
              className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-xs font-medium transition-colors ${
                focusNeighborhoodOnly
                  ? 'border-[#2E8B8B] bg-[#2E8B8B] text-white'
                  : 'border-[#D6D0C4] bg-white text-[#1B263B] hover:bg-[#F7F5EF]'
              }`}
            >
              <Focus className="h-3.5 w-3.5" aria-hidden="true" />
              {focusNeighborhoodOnly ? 'Showing neighborhood' : 'Focus neighborhood'}
            </button>
          )}
          <button
            type="button"
            onClick={handleResetView}
            className="inline-flex items-center gap-1.5 rounded-lg border border-[#D6D0C4] bg-white px-2.5 py-1 text-xs font-medium text-[#1B263B] transition-colors hover:bg-[#F7F5EF]"
          >
            <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
            Reset view
          </button>
        </div>
      </div>

      <div
        className="h-[520px] w-full overflow-hidden rounded-xl border border-[#E7E2D8] bg-[#FCFBF8]"
        aria-label="Interactive Knowledge Graph visualization"
      >
        <ReactFlow
          nodes={nodes}
          edges={edges}
          nodeTypes={nodeTypes}
          onNodesChange={onNodesChange}
          onEdgesChange={onEdgesChange}
          onInit={setRfInstance}
          onNodeClick={(_, node) => onSelectEntity(node.id)}
          onEdgeClick={(_, edge) => onSelectRelationship(edge.id)}
          onPaneClick={() => {
            if (!focusNeighborhoodOnly) onClearSelection();
          }}
          fitView
          fitViewOptions={{ padding: 0.2 }}
          minZoom={0.2}
          maxZoom={2}
          proOptions={{ hideAttribution: true }}
        >
          <Background color="#DED8CA" gap={20} size={1.2} />
          <Controls showInteractive={false} />
          <MiniMap
            pannable
            zoomable
            nodeBorderRadius={6}
            nodeColor={(node) => {
              const et = String((node.data as CanvasNodeData | undefined)?.entityType || '');
              if (et === 'Document') return '#23354D';
              if (et === 'Organization' || et === 'Vendor') return '#2E8B8B';
              if (et === 'FinancialValue' || et === 'Invoice' || et === 'Purchase Order') return '#C5862B';
              if (et === 'Regulation' || et === 'Obligation') return '#6B5B95';
              return '#4A6FA5';
            }}
            maskColor="rgba(247, 245, 239, 0.72)"
            className="!border !border-[#E7E2D8] !bg-white"
          />
        </ReactFlow>
      </div>

      <div className="flex flex-wrap items-center gap-4 text-[11px] text-[#526075]">
        <span>Click a node to inspect entity details and highlight connected neighbors.</span>
        <span>Click an edge to inspect relationship confidence and supporting evidence.</span>
        <span className="inline-flex items-center gap-1.5">
          <span className="inline-block h-0.5 w-5 border-t-2 border-dashed border-[#D49A35]" />
          Dashed edge = Possible match (requires human review)
        </span>
      </div>
    </div>
  );
};

export default KnowledgeGraphCanvas;
