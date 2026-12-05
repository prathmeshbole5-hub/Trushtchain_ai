import React, { Suspense, useEffect, useState } from 'react';
import { NavLink, Outlet } from 'react-router-dom';
import {
  LayoutDashboard,
  FilePlus2,
  History,
  Settings,
  ShieldCheck,
  Activity,
  FolderKanban,
  GitCompare,
  Layers,
  Network,
  Award,
  Bot,
  Gauge,
  Coins,
  ShieldAlert,
  FileBarChart2,
  FlaskConical,
  Lock,
  Server,
  Users,
  LogOut,
  Menu,
  X,
  Rocket,
  HelpCircle,
} from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { OnboardingWizard } from '../components/OnboardingWizard';
import { PageLoadingFallback } from '../components/PageLoadingFallback';
import { cachedFetchJson } from '../services/apiBase';

const NAV_ITEMS = [
  { to: '/', label: 'Dashboard', icon: LayoutDashboard, end: true },
  { to: '/new-audit', label: 'New Audit', icon: FilePlus2, end: false },
  { to: '/investigations', label: 'Investigations', icon: FolderKanban, end: false },
  { to: '/investigation-orchestrator', label: 'AI Orchestrator', icon: Bot, end: false },
  { to: '/orchestrator-dashboard', label: 'Agent Dashboard', icon: Gauge, end: false },
  { to: '/domain-intelligence', label: 'Domain Intel', icon: Layers, end: false },
  { to: '/knowledge-graph', label: 'Knowledge Graph', icon: Network, end: false },
  { to: '/compare', label: 'Version Compare', icon: GitCompare, end: false },
  { to: '/history', label: 'Audit History', icon: History, end: false },
  { to: '/self-audit', label: 'Self-Audit', icon: Activity, end: false },
  { to: '/evaluation-lab', label: 'Evaluation Lab', icon: FlaskConical, end: false },
  { to: '/benchmarks', label: 'Benchmark Lab', icon: Award, end: false },
  { to: '/cost-performance', label: 'AI Cost & Perf', icon: Coins, end: false },
  { to: '/red-team', label: 'Red Team', icon: ShieldAlert, end: false },
  { to: '/executive', label: 'Executive', icon: FileBarChart2, end: false },
  { to: '/integrity', label: 'Audit Integrity', icon: Lock, end: false },
  { to: '/monitoring', label: 'Monitoring', icon: Server, end: false },
  { to: '/admin', label: 'Admin & Roles', icon: Users, end: false },
  { to: '/launch-readiness', label: 'Launch Readiness', icon: Rocket, end: false },
  { to: '/settings', label: 'Settings', icon: Settings, end: false },
];

export const AppLayout: React.FC = () => {
  const [mobileOpen, setMobileOpen] = useState(false);
  const [showOnboarding, setShowOnboarding] = useState(false);
  const [onboardingStep, setOnboardingStep] = useState(0);
  const { user, activeOrgId, activeRole, setActiveOrgId, logout } = useAuth();

  useEffect(() => {
    if (!user) {
      setShowOnboarding(false);
      return;
    }
    if (user.onboarding_completed === true || user.onboarding_skipped === true) {
      setOnboardingStep(user.onboarding_step || 0);
      setShowOnboarding(false);
      return;
    }
    if (user.onboarding_completed === false && user.onboarding_skipped === false) {
      setOnboardingStep(user.onboarding_step || 0);
      setShowOnboarding(true);
    }
    let active = true;
    cachedFetchJson<{ onboarding_step?: number; should_show?: boolean }>('/api/onboarding/status', {
      ttlMs: 60_000,
    })
      .then((d) => {
        if (active && d) {
          setOnboardingStep(d.onboarding_step || 0);
          setShowOnboarding(Boolean(d.should_show));
        }
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, [user?.id, user?.onboarding_completed, user?.onboarding_skipped]);

  const sidebarContent = (
    <div className="flex h-full flex-col overflow-hidden bg-[#23354D] text-white">
      <div className="flex min-h-0 flex-1 flex-col">
        {/* Brand */}
        <div className="flex shrink-0 items-center justify-between border-b border-white/10 px-5 py-6">
          <div className="flex items-center gap-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-[#2E8B8B] text-white shadow-sm">
              <ShieldCheck className="h-5 w-5" />
            </div>
            <div>
              <span className="block text-base font-bold tracking-tight text-white">
                TrustChain AI
              </span>
              <span className="block text-[11px] font-medium text-[#9BB0C9]">
                Audit Intelligence
              </span>
            </div>
          </div>
          <button
            onClick={() => setMobileOpen(false)}
            className="rounded-md p-1 text-white/70 hover:bg-white/10 lg:hidden"
            aria-label="Close navigation"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        {/* Navigation */}
        <nav className="mt-5 flex-1 space-y-1 overflow-y-auto px-3 pb-3">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            return (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.end}
                onClick={() => setMobileOpen(false)}
                className={({ isActive }) =>
                  `group flex items-center gap-3 rounded-lg px-3.5 py-2.5 text-sm font-medium transition-all ${
                    isActive
                      ? 'bg-white/12 text-white shadow-sm ring-1 ring-white/15'
                      : 'text-[#B8C7D9] hover:bg-white/8 hover:text-white'
                  }`
                }
              >
                <Icon className="h-4.5 w-4.5 shrink-0" />
                <span>{item.label}</span>
              </NavLink>
            );
          })}
        </nav>
      </div>

      {/* Bottom Profile, Org Switcher & Branding */}
      <div className="shrink-0 space-y-3 border-t border-white/10 p-4">
        {user && user.organizations.length > 0 && (
          <div>
            <label className="block px-1 text-[10px] font-semibold uppercase tracking-wider text-[#9BB0C9]">
              Organization
            </label>
            <select
              value={activeOrgId}
              onChange={(e) => {
                setActiveOrgId(e.target.value);
                window.location.reload();
              }}
              className="mt-1 w-full rounded-lg border border-white/15 bg-white/10 px-2.5 py-1.5 text-xs font-medium text-white focus:outline-none"
            >
              {user.organizations.map((org) => (
                <option key={org.organization_id} value={org.organization_id} className="text-[#1B263B]">
                  {org.name} ({org.role})
                </option>
              ))}
            </select>
          </div>
        )}
        <div className="flex items-center justify-between gap-2 rounded-lg bg-white/5 px-3 py-2.5">
          <div className="min-w-0 flex-1">
            <p className="truncate text-xs font-semibold text-white">{user?.full_name || 'Audit Workspace'}</p>
            <p className="truncate text-[11px] text-[#9BB0C9]">{activeRole}</p>
          </div>
          <button
            onClick={() => setShowOnboarding(true)}
            title="Product Tour & Onboarding"
            className="rounded-md p-1.5 text-[#B8C7D9] hover:bg-white/10 hover:text-white"
          >
            <HelpCircle className="h-4 w-4" />
          </button>
          <button
            onClick={logout}
            title="Sign out"
            className="rounded-md p-1.5 text-[#B8C7D9] hover:bg-white/10 hover:text-white"
          >
            <LogOut className="h-4 w-4" />
          </button>
        </div>
      </div>
    </div>
  );

  return (
    <div className="flex min-h-screen bg-[#F7F5EF] text-[#1B263B]">
      {/* Desktop Sidebar */}
      <aside className="hidden lg:fixed lg:inset-y-0 lg:left-0 lg:z-30 lg:block lg:w-64">
        {sidebarContent}
      </aside>

      {/* Mobile Header */}
      <div className="fixed inset-x-0 top-0 z-30 flex items-center justify-between border-b border-[#E7E2D8] bg-[#23354D] px-4 py-3 text-white lg:hidden">
        <div className="flex items-center gap-2.5">
          <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-[#2E8B8B]">
            <ShieldCheck className="h-4 w-4" />
          </div>
          <span className="font-bold text-sm">TrustChain AI</span>
        </div>
        <button
          onClick={() => setMobileOpen(true)}
          className="rounded-md p-1.5 text-white/80 hover:bg-white/10"
          aria-label="Open navigation"
        >
          <Menu className="h-5 w-5" />
        </button>
      </div>

      {/* Mobile Drawer */}
      {mobileOpen && (
        <div className="fixed inset-0 z-40 flex lg:hidden">
          <div
            className="fixed inset-0 bg-black/40"
            onClick={() => setMobileOpen(false)}
          />
          <div className="relative z-50 w-64">{sidebarContent}</div>
        </div>
      )}

      {/* Main Content */}
      <main className="min-w-0 flex-1 pt-14 lg:pl-64 lg:pt-0">
        <div className="mx-auto max-w-7xl px-4 py-6 sm:px-6 lg:px-8 lg:py-8">
          <Suspense fallback={<PageLoadingFallback label="Loading workspace..." />}>
            <Outlet />
          </Suspense>
        </div>
      </main>

      {showOnboarding && (
        <OnboardingWizard
          initialStep={onboardingStep}
          onClose={() => setShowOnboarding(false)}
          onComplete={() => setShowOnboarding(false)}
          onSkip={() => setShowOnboarding(false)}
        />
      )}
    </div>
  );
};
