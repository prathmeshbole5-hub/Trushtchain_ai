import React from 'react';

interface StatusBadgeProps {
  label: string;
  variant?: 'default' | 'success' | 'warning' | 'danger' | 'info' | 'neutral';
  size?: 'sm' | 'md';
}

const VARIANT_CLASSES: Record<NonNullable<StatusBadgeProps['variant']>, string> = {
  default: 'bg-[#F0ECE3] text-[#23354D] border-[#E0D9CC]',
  success: 'bg-[#E7F4EE] text-[#286B4F] border-[#C6E5D6]',
  warning: 'bg-[#FBF3E2] text-[#9A6A16] border-[#F0DCB1]',
  danger: 'bg-[#FCECE8] text-[#A84832] border-[#F3CBC1]',
  info: 'bg-[#EAF1F8] text-[#355A8A] border-[#C9DAEE]',
  neutral: 'bg-[#EEF1F4] text-[#4B5B70] border-[#D8DFE6]',
};

export function inferBadgeVariant(label: string): NonNullable<StatusBadgeProps['variant']> {
  const low = label.toLowerCase();
  if (
    low.includes('evidence-supported') ||
    low.includes('supported by available') ||
    low === 'supporting' ||
    low === 'completed'
  ) {
    return 'success';
  }
  if (
    low.includes('significant concerns') ||
    low.includes('contradicted') ||
    low === 'contradicting' ||
    low === 'failed' ||
    low === 'high'
  ) {
    return 'danger';
  }
  if (
    low.includes('review required') ||
    low.includes('partially supported') ||
    low.includes('insufficient') ||
    low.includes('needs review') ||
    low === 'medium'
  ) {
    return 'warning';
  }
  if (low === 'processing' || low === 'in_progress' || low === 'neutral') {
    return 'info';
  }
  return 'neutral';
}

export const StatusBadge: React.FC<StatusBadgeProps> = ({
  label,
  variant,
  size = 'sm',
}) => {
  const resolved = variant ?? inferBadgeVariant(label);
  const sizeClass =
    size === 'sm' ? 'px-2.5 py-0.5 text-xs' : 'px-3 py-1 text-xs font-semibold';

  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full border font-medium whitespace-nowrap ${sizeClass} ${VARIANT_CLASSES[resolved]}`}
    >
      {label}
    </span>
  );
};
