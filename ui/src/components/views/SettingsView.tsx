import React, { useEffect, useState } from 'react';
import { Check, Info } from 'lucide-react';
import { SubscriptionUsage } from '../settings/SubscriptionUsage';
import {
  AutonomySettings,
  AutonomyProfile,
  DEFAULT_AUTONOMY_SETTINGS,
  AUTONOMY_PROFILE_DESCRIPTIONS,
} from '../../data/mockData';
import {
  AgentSummary,
  ClaudeCodeStatus,
  CodexStatus,
  ConfiguredRoute,
  EffectiveRoute,
  ExecutiveBackend,
  ExecutionBackend,
  IntegrationDescription,
  ProviderDescription,
  RouteRole,
  RouteScope,
  ProviderModel,
} from '../../lib/api';
import type { ModelsStatus } from '../../lib/models';
import { usePresentation } from '../../services/presentation';
import { ModelsPanel } from '../settings/ModelsPanel';
import { ProviderList } from '../settings/ProviderList';
import { IntegrationsPanel } from '../settings/IntegrationsPanel';
import { VerdellStyle } from '../settings/VerdellStyle';
import { FallbackSettings } from '../settings/FallbackSettings';

interface SettingsViewProps {
  canonicalPalette?: boolean;
  settings?: AutonomySettings;
  onUpdateSettings?: (newSettings: AutonomySettings) => void;
  providers?: ProviderDescription[];
  agents?: AgentSummary[];
  planningAgent?: string;
  maxOutputTokens?: number;
  onCreateProvider?: (input: {
    family: string;
    label: string;
    baseUrl: string;
    secret: string;
  }) => Promise<void> | void;
  onPutCredential?: (accountId: string, secret: string) => Promise<void> | void;
  onDeleteCredential?: (accountId: string) => Promise<void> | void;
  onDeleteProvider?: (accountId: string) => Promise<void> | void;
  onSaveOrchestration?: (planningAgent: string, maxOutputTokens: number) => Promise<void> | void;
  executiveBackend?: ExecutiveBackend;
  claudeStatus?: ClaudeCodeStatus | null;
  codexStatus?: CodexStatus | null;
  onSetExecutiveBackend?: (backend: ExecutiveBackend) => Promise<void> | void;
  error?: string;
  // Models & Providers. Every one is optional and defaulted, so the pre-product
  // shell in App.tsx keeps compiling and keeps behaving exactly as it did.
  integrations?: IntegrationDescription[];
  routes?: ConfiguredRoute[];
  effective?: Partial<Record<RouteRole, EffectiveRoute>>;
  projectEffective?: Partial<Record<RouteRole, EffectiveRoute>>;
  project?: { id: string; name: string } | null;
  modelsFor?: (accountId: string) => Array<ProviderModel | string>;
  modelCatalogFor?: (accountId: string) => ProviderModel[];
  modelStatusFor?: (accountId: string) => ModelsStatus;
  onNeedModels?: (accountId: string) => void;
  onSetRoute?: (
    scope: RouteScope,
    scopeId: string,
    role: RouteRole | '',
    body: {
      account: string;
      model: string;
      fallback_account: string;
      fallback_model: string;
      backend?: ExecutionBackend;
    }
  ) => Promise<void> | void;
  onClearRoute?: (
    scope: RouteScope,
    scopeId: string,
    role: RouteRole | ''
  ) => Promise<void> | void;
  onUpdateProvider?: (
    accountId: string,
    patch: { enabled?: boolean; default_model?: string }
  ) => Promise<void> | void;
  onPutIntegrationCredential?: (id: string, secret: string) => Promise<void> | void;
  onClearIntegrationCredential?: (id: string) => Promise<void> | void;
}

export const SettingsView: React.FC<SettingsViewProps> = ({
  canonicalPalette = false,
  settings: initialSettings = DEFAULT_AUTONOMY_SETTINGS,
  onUpdateSettings,
  providers = [],
  agents = [],
  planningAgent = '',
  maxOutputTokens = 8192,
  onCreateProvider,
  onPutCredential,
  onDeleteCredential,
  onDeleteProvider,
  onSaveOrchestration,
  executiveBackend = 'provider',
  claudeStatus = null,
  codexStatus = null,
  onSetExecutiveBackend,
  error,
  integrations = [],
  routes = [],
  effective = {},
  projectEffective = {},
  project = null,
  modelsFor,
  modelCatalogFor,
  modelStatusFor,
  onNeedModels,
  onSetRoute,
  onClearRoute,
  onUpdateProvider,
  onPutIntegrationCredential,
  onClearIntegrationCredential,
}) => {
  const presentation = usePresentation();
  const { t } = presentation;
  const [settings, setSettings] = useState<AutonomySettings>(initialSettings);
  const [planner, setPlanner] = useState(planningAgent);
  const [budget, setBudget] = useState(maxOutputTokens);

  // A stored policy is whatever an earlier release wrote, so a figure can be
  // missing. A missing number is a blank figure, never a thrown render.
  const money = (value: number | undefined) =>
    Number.isFinite(value as number) ? (value as number).toFixed(2) : '—';
  const limits = settings.spendingLimits || DEFAULT_AUTONOMY_SETTINGS.spendingLimits;

  useEffect(() => setSettings(initialSettings), [initialSettings]);

  const updateDailyLimit = (value: string) => {
    const daily = Number(value);
    if (!Number.isFinite(daily) || daily < 0) return;
    const updated = {
      ...settings,
      spendingLimits: {
        ...DEFAULT_AUTONOMY_SETTINGS.spendingLimits,
        ...settings.spendingLimits,
        daily,
      },
    };
    setSettings(updated);
    onUpdateSettings?.(updated);
  };

  const setProfile = (profile: AutonomyProfile) => {
    const updated = { ...settings, globalProfile: profile };
    setSettings(updated);
    if (onUpdateSettings) onUpdateSettings(updated);
  };

  const toggleField = (field: keyof AutonomySettings) => {
    const updated = { ...settings, [field]: !settings[field] };
    setSettings(updated);
    if (onUpdateSettings) onUpdateSettings(updated);
  };

  const profiles: AutonomyProfile[] = ['guided', 'balanced', 'high', 'custom'];

  return (
    <div className="flex-1 flex flex-col h-full bg-verdell-cream overflow-y-auto custom-scrollbar select-none p-8 text-verdell-chocolate">
      <div className="max-w-3xl mx-auto space-y-7 animate-fadeIn">
        {/* Header */}
        <div className="border-b border-verdell-chocolate/15 pb-4">
          <span className="text-[10px] font-bold tracking-wide-caps text-verdell-coral uppercase">
            {canonicalPalette ? 'HOW VERDELL WORKS FOR YOU' : 'SYSTEM CONTROLS & AUTONOMY POLICIES'}
          </span>
          <h2 className="font-display text-2xl text-verdell-chocolate font-bold mt-1">
            {canonicalPalette ? 'Settings' : 'System Settings'}
          </h2>
        </div>

        {error && (
          <div className="p-3 rounded-xl border border-verdell-coral/40 bg-verdell-coral/10 text-xs font-sans">
            {error}
          </div>
        )}

        <VerdellStyle projectId={project?.id} projectName={project?.name} />
        <FallbackSettings />

        {/* §21 & §21.8: Experience Section at top of Settings, not nested */}
        <div className="space-y-5 p-5 rounded-2xl border-1.5 border-verdell-chocolate bg-white/60 shadow-instrument">
          <div className="border-b border-verdell-chocolate/15 pb-3">
            <span className="text-[10px] font-bold tracking-wide-caps text-verdell-coral uppercase">
              {canonicalPalette ? 'Your preferences' : 'Presentation Architecture (§21)'}
            </span>
            <h3 className="font-display text-lg font-bold text-verdell-chocolate mt-0.5">
              Experience & Appearance
            </h3>
            <p className="font-serif italic text-xs text-verdell-chocolate/75 mt-0.5">
              {canonicalPalette ? 'Choose how Verdell and your collaborators express themselves.' : 'Three orthogonal presentation axes. Switching is instant, reversible, and preserves all underlying project data.'}
            </p>
          </div>

          {canonicalPalette ? <p>Verdell / Light</p> : <>
          {/* Axis 1: Experience Mode (Verdell / Standard) */}
          <div className="space-y-2">
            <div className="flex items-center justify-between text-xs font-bold">
              <span>Experience Mode</span>
              <span className="text-[10px] font-mono text-verdell-chocolate/60 uppercase">
                Active: {presentation.experience}
              </span>
            </div>
            <div className="grid grid-cols-2 gap-3">
              <button
                type="button"
                onClick={() => presentation.setExperience('verdell')}
                className={`p-3.5 rounded-xl border text-left transition-all ${
                  presentation.experience === 'verdell'
                    ? 'border-verdell-chocolate bg-verdell-mustard text-verdell-chocolate font-bold shadow-xs'
                    : 'border-verdell-chocolate/20 bg-white/40 hover:bg-white text-verdell-chocolate'
                }`}
              >
                <div className="flex items-center justify-between text-xs font-bold mb-1">
                  <span>Verdell Mode</span>
                  {presentation.experience === 'verdell' && <span className="w-2 h-2 rounded-full bg-verdell-chocolate" />}
                </div>
                <p className="font-serif italic text-[11px] leading-snug opacity-90">
                  Named collaborators with their own judgement, standards, and distinct voices.
                </p>
              </button>

              <button
                type="button"
                onClick={() => presentation.setExperience('standard')}
                className={`p-3.5 rounded-xl border text-left transition-all ${
                  presentation.experience === 'standard'
                    ? 'border-verdell-chocolate bg-verdell-mustard text-verdell-chocolate font-bold shadow-xs'
                    : 'border-verdell-chocolate/20 bg-white/40 hover:bg-white text-verdell-chocolate'
                }`}
              >
                <div className="flex items-center justify-between text-xs font-bold mb-1">
                  <span>Standard Mode</span>
                  {presentation.experience === 'standard' && <span className="w-2 h-2 rounded-full bg-verdell-chocolate" />}
                </div>
                <p className="font-serif italic text-[11px] leading-snug opacity-90">
                  Conventional professional AI-agent product with neutral terminology and streamlined views.
                </p>
              </button>
            </div>
          </div>

          {/* Axis 2: Appearance Mode (System / Light / Dark) */}
          <div className="space-y-2 pt-2 border-t border-verdell-chocolate/10">
            <div className="flex items-center justify-between text-xs font-bold">
              <span>Appearance</span>
              <span className="text-[10px] font-mono text-verdell-chocolate/60 uppercase">
                Resolved: {presentation.resolvedAppearance} ({presentation.resolvedTheme})
              </span>
            </div>
            <div className="grid grid-cols-3 gap-2.5">
              {[
                { id: 'system', label: 'System', desc: 'Follows OS preference' },
                { id: 'light', label: 'Light', desc: presentation.experience === 'verdell' ? 'Warm Cream' : 'Light Neutral' },
                { id: 'dark', label: 'Dark', desc: presentation.experience === 'verdell' ? 'Warm Espresso' : 'Dark Neutral' },
              ].map((opt) => (
                <button
                  key={opt.id}
                  type="button"
                  onClick={() => presentation.setAppearance(opt.id as any)}
                  className={`p-2.5 rounded-xl border text-left transition-all ${
                    presentation.appearance === opt.id
                      ? 'border-verdell-chocolate bg-verdell-mustard text-verdell-chocolate font-bold shadow-xs'
                      : 'border-verdell-chocolate/20 bg-white/40 hover:bg-white text-verdell-chocolate'
                  }`}
                >
                  <div className="flex items-center justify-between text-xs font-bold">
                    <span>{opt.label}</span>
                    {presentation.appearance === opt.id && <span className="w-1.5 h-1.5 rounded-full bg-verdell-chocolate" />}
                  </div>
                  <div className="text-[10.5px] opacity-75 mt-0.5">{opt.desc}</div>
                </button>
              ))}
            </div>
          </div>

          </>}
          {/* Axis 3: Agent Expression (Follow Experience / Expressive / Professional) */}
          <div className="space-y-2 pt-2 border-t border-verdell-chocolate/10">
            <div className="flex items-center justify-between text-xs font-bold">
              <span>{canonicalPalette ? 'How your collaborators speak' : 'Agent Expression (§21.5)'}</span>
              <span className="text-[10px] font-mono text-verdell-chocolate/60 uppercase">
                Resolved: {presentation.resolvedExpression}
              </span>
            </div>
            <div className="grid grid-cols-3 gap-2.5">
              {[
                { id: 'follow', label: 'Follow Experience', desc: `Resolves to ${presentation.experience === 'verdell' ? 'Expressive' : 'Professional'}` },
                { id: 'expressive', label: 'Expressive', desc: 'Distinctive voice and persona' },
                { id: 'professional', label: 'Professional', desc: 'Plain professional tone, slot 13 voice dropped' },
              ].map((opt) => (
                <button
                  key={opt.id}
                  type="button"
                  onClick={() => presentation.setAgentExpression(opt.id as any)}
                  className={`p-2.5 rounded-xl border text-left transition-all ${
                    presentation.agentExpression === opt.id
                      ? 'border-verdell-chocolate bg-verdell-mustard text-verdell-chocolate font-bold shadow-xs'
                      : 'border-verdell-chocolate/20 bg-white/40 hover:bg-white text-verdell-chocolate'
                  }`}
                >
                  <div className="flex items-center justify-between text-xs font-bold">
                    <span>{opt.label}</span>
                    {presentation.agentExpression === opt.id && <span className="w-1.5 h-1.5 rounded-full bg-verdell-chocolate" />}
                  </div>
                  <div className="text-[10px] opacity-75 mt-0.5 leading-snug">{opt.desc}</div>
                </button>
              ))}
            </div>
          </div>
        </div>

        {/* Models & Providers. First on the page because it is the thing a new
            installation has to do before anything else works. */}
        {onSetRoute && onClearRoute && modelsFor && (
          <ModelsPanel
            providers={providers}
            routes={routes}
            effective={effective}
            projectEffective={projectEffective}
            project={project}
            onSetRoute={onSetRoute}
            onClearRoute={onClearRoute}
            modelsFor={modelsFor}
            modelCatalogFor={modelCatalogFor}
            modelStatusFor={modelStatusFor}
            onNeedModels={onNeedModels}
            executiveBackend={executiveBackend}
            claudeStatus={claudeStatus}
            codexStatus={codexStatus}
            onSetExecutiveBackend={onSetExecutiveBackend}
          />
        )}

        <ProviderList
          providers={providers}
          modelsFor={modelsFor || (() => [])}
          onPutCredential={(id, secret) => onPutCredential?.(id, secret)}
          onClearCredential={(id) => onDeleteCredential?.(id)}
          onSetEnabled={(id, enabled) => onUpdateProvider?.(id, { enabled })}
          onSetDefaultModel={(id, model) => onUpdateProvider?.(id, { default_model: model })}
          onAddProvider={
            onCreateProvider
              ? (input) => onCreateProvider(input)
              : undefined
          }
          onRemoveProvider={onDeleteProvider ? (id) => onDeleteProvider(id) : undefined}
        />

        {onPutIntegrationCredential && onClearIntegrationCredential && (
          <IntegrationsPanel
            integrations={integrations}
            onPutCredential={onPutIntegrationCredential}
            onClearCredential={onClearIntegrationCredential}
          />
        )}


        {onSaveOrchestration && (
          <div className="space-y-3">
            <h3 className="font-display text-base font-bold text-verdell-chocolate">
              Orchestration
            </h3>
            <p className="font-serif italic text-xs text-verdell-chocolate/75">
              The planning agent decomposes outcomes and reviews Task results. Workers are whoever
              you grant agent.perform.
            </p>
            <div className="grid grid-cols-2 gap-2">
              <select
                value={planner}
                onChange={(event) => setPlanner(event.target.value)}
                className="px-2 py-1.5 rounded-lg border border-verdell-chocolate/20 bg-white text-xs"
              >
                <option value="">(none)</option>
                {agents.map((agent) => (
                  <option key={agent.id} value={agent.name}>
                    {agent.name}
                  </option>
                ))}
              </select>
              <input
                type="number"
                value={budget}
                onChange={(event) => setBudget(Number(event.target.value))}
                className="px-2 py-1.5 rounded-lg border border-verdell-chocolate/20 bg-white text-xs"
              />
            </div>
            <button
              className="px-3 py-1.5 rounded-lg border-1.5 border-verdell-chocolate bg-verdell-mustard text-xs font-bold"
              onClick={() => void onSaveOrchestration(planner, budget)}
            >
              Save orchestration
            </button>
          </div>
        )}

        {/* 1. Named Autonomy Profiles */}
        <div className="space-y-3.5">
          <div>
            <h3 className="font-display text-base font-bold text-verdell-chocolate">
              Global Autonomy Profiles
            </h3>
            <p className="font-serif italic text-xs text-verdell-chocolate/75 mt-0.5">
              {`Choose the global baseline autonomy. Projects and ${t('chapters').toLowerCase()} inherit this profile by default.`}
            </p>
          </div>

          <div className="grid grid-cols-2 gap-3">
            {profiles.map((p) => {
              const isSelected = settings.globalProfile === p;
              return (
                <div
                  key={p}
                  onClick={() => setProfile(p)}
                  className={`p-4 rounded-xl border-1.5 cursor-pointer transition-all space-y-1.5 ${
                    isSelected
                      ? 'border-verdell-chocolate bg-verdell-mustard text-verdell-chocolate font-bold shadow-xs'
                      : 'border-verdell-chocolate/20 bg-white/40 hover:bg-white text-verdell-chocolate'
                  }`}
                >
                  <div className="flex items-center justify-between text-xs font-bold">
                    <span>{AUTONOMY_PROFILE_DESCRIPTIONS[p].name}</span>
                    {isSelected && <span className="w-2 h-2 rounded-full bg-verdell-chocolate" />}
                  </div>
                  <p className="font-serif italic text-[11px] leading-snug opacity-90">
                    {AUTONOMY_PROFILE_DESCRIPTIONS[p].description}
                  </p>
                </div>
              );
            })}
          </div>
        </div>

        {/* Harmless Housekeeping Notice */}
        <div className="p-3.5 rounded-xl border border-verdell-chocolate/20 bg-verdell-cream-warm flex items-start space-x-3 text-xs font-serif text-verdell-chocolate/90">
          <Info size={16} className="text-verdell-coral flex-shrink-0 mt-0.5" />
          <div>
            <span className="font-sans font-bold text-[10px] text-verdell-coral uppercase tracking-wide block mb-0.5">
              Housekeeping Invariant
            </span>
            {`Tight autonomy does not halt harmless maintenance. Ingesting uploads, partitioning ${t('library').toLowerCase()} files, maintaining ${t('canon').toLowerCase()} indices, and executing authorized tasks remain automatic.`}
          </div>
        </div>

        {/* 2. Granular Sub-Toggles */}
        <div className="space-y-3 pt-2 border-t border-verdell-chocolate/15">
          <div className="flex items-center justify-between">
            <h3 className="font-display text-base font-bold text-verdell-chocolate">
              {canonicalPalette ? 'What Verdell may decide alone' : 'Discretionary Permissions Sub-Toggles'}
            </h3>
            {settings.globalProfile !== 'custom' && (
              <span className="text-[10px] font-sans font-bold text-verdell-chocolate/60">
                (Managed by {AUTONOMY_PROFILE_DESCRIPTIONS[settings.globalProfile].name})
              </span>
            )}
          </div>

          <div className="space-y-2 bg-white/50 p-4 rounded-xl border border-verdell-chocolate/20">
            {[
              {
                id: 'autoCreateSpecialists',
                label: 'Create specialist agents automatically when needed',
                desc: 'Permit Verdell to instantiate new global specialists for missing project domains.',
              },
              {
                id: 'autoSwitchModels',
                label: 'Hand work to another member when its owner can’t finish',
                desc: 'Moves a stuck work piece to another Collective member (who may use a different model). Never a silent model swap.',
              },
              {
                id: 'autoChooseCompetingSolutions',
                label: 'Choose between competing candidate solutions',
                desc: `Evaluate generated candidates against ${t('canon')} acceptance criteria without prompt.`,
              },
              {
                id: 'autoReplanJobs',
                label: 'Re-plan jobs dynamically during execution',
                desc: 'Allow Verdell to adjust task decomposition if friction arises.',
              },
              {
                id: 'autoInstallMCPs',
                label: 'Install / connect external MCP tools automatically',
                desc: 'Permit automated binding of validated simulation tools and engines.',
              },
              {
                id: 'autoModifyDirectives',
                label: 'Refine specialist Directives and Philosophy',
                desc: 'Permit Verdell to update agent directives based on accumulated lessons.',
              },
            ].map((item) => {
              const isChecked = (settings as any)[item.id];
              const enforced = !['autoCreateSpecialists', 'autoInstallMCPs', 'autoModifyDirectives', 'autoChooseCompetingSolutions'].includes(item.id);
              return (
                <div
                  key={item.id}
                  onClick={() => enforced && toggleField(item.id as any)}
                  className={`flex items-start justify-between p-2.5 rounded-lg ${enforced ? 'hover:bg-black/5 cursor-pointer' : 'opacity-60'} transition-colors`}
                >
                  <div className="pr-4">
                    <span className="font-sans font-bold text-xs text-verdell-chocolate block">
                      {item.label}
                    </span>
                    <span className="font-serif italic text-[11px] text-verdell-chocolate/70">
                      {item.desc}
                    </span>
                    {!enforced && <span className="text-[10px] font-bold text-verdell-coral block mt-1">Not enforced yet</span>}
                  </div>

                  <div
                    className={`w-4 h-4 rounded border mt-0.5 flex items-center justify-center transition-colors ${
                      isChecked
                        ? 'bg-verdell-coral border-verdell-coral text-white'
                        : 'border-verdell-chocolate/30 bg-white'
                    }`}
                  >
                    {isChecked && <Check size={11} strokeWidth={3} />}
                  </div>
                </div>
              );
            })}
          </div>
        </div>

        <SubscriptionUsage />

        {/* 3. Spending Limits */}
        <div className="space-y-3 pt-2 border-t border-verdell-chocolate/15">
          <h3 className="font-display text-base font-bold text-verdell-chocolate">
            Spending Guardrails
          </h3>

          <p className="font-serif italic text-xs text-verdell-chocolate/75">
            Verdell enforces the daily cap against known-priced telemetry before more work runs.
            Unknown model costs remain unpriced. Per-job and monthly figures are informational
            telemetry only and do not block work.
          </p>
          <div className="grid grid-cols-3 gap-3">
            <div className="p-3.5 rounded-xl border border-verdell-chocolate/20 bg-white/40 space-y-1">
              <span className="text-[9.5px] font-bold text-verdell-coral uppercase block">PER JOB · DISPLAY ONLY</span>
              <div className="font-mono text-base font-bold text-verdell-chocolate">${money(limits.perJob)}</div>
              <span className="text-[10px] text-verdell-chocolate/60 block">Not enforced</span>
            </div>
            <div className="p-3.5 rounded-xl border border-verdell-chocolate/20 bg-white/40 space-y-1">
              <label className="text-[9.5px] font-bold text-verdell-coral uppercase block" htmlFor="daily-spending-limit">DAILY LIMIT · ENFORCED</label>
              <div className="flex items-center gap-1 font-mono text-base font-bold text-verdell-chocolate">
                <span>$</span>
                <input id="daily-spending-limit" type="number" min="0" step="0.01" value={Number.isFinite(limits.daily) ? limits.daily : 0}
                  onChange={(event) => updateDailyLimit(event.target.value)}
                  className="w-24 bg-white/70 rounded px-1 border border-verdell-chocolate/20" />
              </div>
              <span className="text-[10px] text-verdell-seafoam-dark block">Known-priced usage only</span>
            </div>
            <div className="p-3.5 rounded-xl border border-verdell-chocolate/20 bg-white/40 space-y-1">
              <span className="text-[9.5px] font-bold text-verdell-coral uppercase block">MONTHLY · DISPLAY ONLY</span>
              <div className="font-mono text-base font-bold text-verdell-chocolate">${money(limits.monthly)}</div>
              <span className="text-[10px] text-verdell-chocolate/60 block">Not enforced</span>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};
