export interface KgEntity {
  id: string;
  investigation_id?: string;
  entity_type: string;
  name: string;
  source_documents: string[];
  metadata?: Record<string, unknown>;
}

export interface KgRelationship {
  id: string;
  investigation_id?: string;
  source_entity_id: string;
  target_entity_id: string;
  relationship_type: string;
  confidence: number;
  is_possible_match: boolean;
  evidence_reference?: string | null;
}

export interface KgDocumentRecord {
  key: string;
  auditId: string | null;
  filename: string;
  fileType: string;
  pageCount: number | null;
  processingStatus: string;
  assessment: string | null;
  claimsCount: number;
  documentRole: string | null;
  investigationIds: string[];
  investigationNames: string[];
  addedOrUploadedAt: string | null;
  entityCount: number;
  relationshipCount: number;
}

export interface KgClaimLookupItem {
  id: string;
  audit_id: string;
  document_filename: string;
  claim_code: string;
  text: string;
  category: string;
  page_number: number | null;
  status: string;
}

export type KgTabKey = 'documents' | 'entities' | 'relationships';

export type KgSelection =
  | { kind: 'document'; key: string }
  | { kind: 'entity'; id: string }
  | { kind: 'relationship'; id: string }
  | null;

export const COMMON_ENTITY_TYPES = [
  'Document',
  'Organization',
  'Vendor',
  'Person',
  'Invoice',
  'Purchase Order',
  'FinancialValue',
  'Date',
  'Obligation',
  'Regulation',
  'Claim',
] as const;

export const ENTITY_TYPE_PALETTE: Record<
  string,
  { badge: string; border: string; bg: string; nodeBg: string; tagBg: string }
> = {
  Document: {
    badge: 'bg-[#23354D] text-white',
    border: 'border-[#23354D]',
    bg: 'bg-[#F1F4F8]',
    nodeBg: 'bg-[#23354D] text-white',
    tagBg: 'bg-white/20 text-white',
  },
  Organization: {
    badge: 'bg-[#E6F4F4] text-[#1D6B6B] border border-[#B8DFDF]',
    border: 'border-[#2E8B8B]',
    bg: 'bg-[#F0F9F9]',
    nodeBg: 'bg-[#F0F9F9] text-[#1B263B]',
    tagBg: 'bg-[#2E8B8B] text-white',
  },
  Vendor: {
    badge: 'bg-[#E6F4F4] text-[#1D6B6B] border border-[#B8DFDF]',
    border: 'border-[#2E8B8B]',
    bg: 'bg-[#F0F9F9]',
    nodeBg: 'bg-[#F0F9F9] text-[#1B263B]',
    tagBg: 'bg-[#2E8B8B] text-white',
  },
  Person: {
    badge: 'bg-[#EBF3FB] text-[#2F5586] border border-[#C3D8EE]',
    border: 'border-[#4A6FA5]',
    bg: 'bg-[#F4F8FD]',
    nodeBg: 'bg-[#F4F8FD] text-[#1B263B]',
    tagBg: 'bg-[#4A6FA5] text-white',
  },
  Claim: {
    badge: 'bg-[#EEF3FA] text-[#325282] border border-[#C5D6EE]',
    border: 'border-[#4A6FA5]',
    bg: 'bg-[#F4F7FC]',
    nodeBg: 'bg-[#F4F7FC] text-[#1B263B]',
    tagBg: 'bg-[#4A6FA5] text-white',
  },
  FinancialValue: {
    badge: 'bg-[#FEF6E6] text-[#9A5B13] border border-[#F2D59B]',
    border: 'border-[#C5862B]',
    bg: 'bg-[#FFFBF2]',
    nodeBg: 'bg-[#FFFBF2] text-[#1B263B]',
    tagBg: 'bg-[#C5862B] text-white',
  },
  Invoice: {
    badge: 'bg-[#FEF6E6] text-[#9A5B13] border border-[#F2D59B]',
    border: 'border-[#C5862B]',
    bg: 'bg-[#FFFBF2]',
    nodeBg: 'bg-[#FFFBF2] text-[#1B263B]',
    tagBg: 'bg-[#C5862B] text-white',
  },
  'Purchase Order': {
    badge: 'bg-[#FEF6E6] text-[#9A5B13] border border-[#F2D59B]',
    border: 'border-[#C5862B]',
    bg: 'bg-[#FFFBF2]',
    nodeBg: 'bg-[#FFFBF2] text-[#1B263B]',
    tagBg: 'bg-[#C5862B] text-white',
  },
  Regulation: {
    badge: 'bg-[#F3EFFA] text-[#5B4785] border border-[#D4C8EC]',
    border: 'border-[#6B5B95]',
    bg: 'bg-[#F8F5FC]',
    nodeBg: 'bg-[#F8F5FC] text-[#1B263B]',
    tagBg: 'bg-[#6B5B95] text-white',
  },
  Obligation: {
    badge: 'bg-[#F3EFFA] text-[#5B4785] border border-[#D4C8EC]',
    border: 'border-[#6B5B95]',
    bg: 'bg-[#F8F5FC]',
    nodeBg: 'bg-[#F8F5FC] text-[#1B263B]',
    tagBg: 'bg-[#6B5B95] text-white',
  },
  Date: {
    badge: 'bg-[#F3F4F6] text-[#475569] border border-[#CBD5E1]',
    border: 'border-[#64748B]',
    bg: 'bg-[#F8FAFC]',
    nodeBg: 'bg-[#F8FAFC] text-[#1B263B]',
    tagBg: 'bg-[#64748B] text-white',
  },
};

export function getEntityPalette(entityType: string) {
  return (
    ENTITY_TYPE_PALETTE[entityType] || {
      badge: 'bg-[#F4F1EA] text-[#334155] border border-[#DDD7C8]',
      border: 'border-[#7E96B5]',
      bg: 'bg-[#FAF9F5]',
      nodeBg: 'bg-white text-[#1B263B]',
      tagBg: 'bg-[#526075] text-white',
    }
  );
}
