import React from 'react';

interface PageLoadingFallbackProps {
  label?: string;
  fullScreen?: boolean;
  compact?: boolean;
}

/**
 * Lightweight loading fallback matching TrustChain AI's bright workspace palette.
 * Intentionally avoids heavy animation/icon dependencies so it stays minimal in the entry bundle.
 */
export const PageLoadingFallback: React.FC<PageLoadingFallbackProps> = ({
  label = 'Loading TrustChain AI...',
  fullScreen = false,
  compact = false,
}) => {
  if (fullScreen) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-[#F7F5EF] px-4 text-sm font-medium text-[#526075]">
        <div className="flex items-center gap-3 rounded-xl border border-[#E7E2D8] bg-white px-5 py-3.5 shadow-sm">
          <span
            className="h-4 w-4 animate-spin rounded-full border-2 border-[#D6D0C4] border-t-[#2E8B8B]"
            aria-hidden="true"
          />
          <span>{label}</span>
        </div>
      </div>
    );
  }

  return (
    <div
      className={`rounded-xl border border-[#E7E2D8] bg-white shadow-sm ${
        compact ? 'p-6' : 'p-8'
      }`}
      role="status"
      aria-live="polite"
    >
      <div className="flex items-center gap-3">
        <span
          className="h-4 w-4 animate-spin rounded-full border-2 border-[#D6D0C4] border-t-[#2E8B8B]"
          aria-hidden="true"
        />
        <span className="text-sm font-medium text-[#526075]">{label}</span>
      </div>
      {!compact && (
        <div className="mt-6 space-y-3">
          <div className="h-4 w-48 animate-pulse rounded bg-[#EFECE4]" />
          <div className="grid grid-cols-1 gap-4 pt-2 sm:grid-cols-3">
            <div className="h-20 animate-pulse rounded-lg bg-[#F7F5EF]" />
            <div className="h-20 animate-pulse rounded-lg bg-[#F7F5EF]" />
            <div className="h-20 animate-pulse rounded-lg bg-[#F7F5EF]" />
          </div>
        </div>
      )}
    </div>
  );
};
