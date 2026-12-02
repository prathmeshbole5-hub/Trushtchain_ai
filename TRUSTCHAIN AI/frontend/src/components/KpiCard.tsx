import React from 'react';
import { motion } from 'framer-motion';
import { LucideIcon } from 'lucide-react';

interface KpiCardProps {
  label: string;
  value: number | string;
  subtitle: string;
  icon: LucideIcon;
  accentColor: 'blue' | 'teal' | 'mustard' | 'terracotta' | 'green';
}

const ACCENT_STYLES = {
  blue: {
    iconBg: 'bg-[#EAF1F8]',
    iconText: 'text-[#4A6FA5]',
    topBorder: 'border-t-[#4A6FA5]',
  },
  teal: {
    iconBg: 'bg-[#E6F3F3]',
    iconText: 'text-[#2E8B8B]',
    topBorder: 'border-t-[#2E8B8B]',
  },
  mustard: {
    iconBg: 'bg-[#FBF3E2]',
    iconText: 'text-[#C2841B]',
    topBorder: 'border-t-[#D49A35]',
  },
  terracotta: {
    iconBg: 'bg-[#FCECE8]',
    iconText: 'text-[#C8644B]',
    topBorder: 'border-t-[#C8644B]',
  },
  green: {
    iconBg: 'bg-[#E7F4EE]',
    iconText: 'text-[#3A8E6B]',
    topBorder: 'border-t-[#3A8E6B]',
  },
};

export const KpiCard: React.FC<KpiCardProps> = ({
  label,
  value,
  subtitle,
  icon: Icon,
  accentColor,
}) => {
  const style = ACCENT_STYLES[accentColor];

  return (
    <motion.div
      whileHover={{ y: -2 }}
      transition={{ duration: 0.18 }}
      className={`rounded-xl border border-[#E7E2D8] border-t-2 ${style.topBorder} bg-white p-5 shadow-card transition-shadow hover:shadow-cardHover`}
    >
      <div className="flex items-start justify-between gap-3">
        <div>
          <p className="text-xs font-semibold uppercase tracking-wider text-[#526075]">
            {label}
          </p>
          <p className="mt-2 text-3xl font-bold tracking-tight text-[#1B263B] tabular-nums">
            {value}
          </p>
          <p className="mt-1.5 text-xs text-[#64748B]">{subtitle}</p>
        </div>
        <div className={`flex h-10 w-10 shrink-0 items-center justify-center rounded-lg ${style.iconBg} ${style.iconText}`}>
          <Icon className="h-5 w-5" />
        </div>
      </div>
    </motion.div>
  );
};
