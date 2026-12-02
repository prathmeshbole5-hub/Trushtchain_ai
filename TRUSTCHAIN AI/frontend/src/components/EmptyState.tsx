import React from 'react';
import { LucideIcon } from 'lucide-react';

interface EmptyStateProps {
  icon: LucideIcon;
  title: string;
  description: string;
  action?: React.ReactNode;
}

export const EmptyState: React.FC<EmptyStateProps> = ({
  icon: Icon,
  title,
  description,
  action,
}) => {
  return (
    <div className="flex flex-col items-center justify-center rounded-xl border border-dashed border-[#D8D1C4] bg-[#FCFBF8] px-6 py-12 text-center">
      <div className="flex h-12 w-12 items-center justify-center rounded-full bg-[#EFEAE0] text-[#4A6FA5]">
        <Icon className="h-6 w-6" />
      </div>
      <h3 className="mt-4 text-base font-semibold text-[#1B263B]">{title}</h3>
      <p className="mt-1.5 max-w-md text-sm text-[#526075]">{description}</p>
      {action && <div className="mt-5">{action}</div>}
    </div>
  );
};
