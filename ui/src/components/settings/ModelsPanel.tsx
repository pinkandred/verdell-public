/**
 * Which model answers, at every level a person may want to decide it.
 *
 * Top to bottom, most-used first:
 *
 *   Verdell Model      the model answering you in the VERDELL view
 *   Global default     used by anything that has not been given one
 *   This project       only when a project is open
 *   Advanced           the four orchestration roles, closed by default
 *
 * "Verdell Model" is a route of its own — the `conversation` role — not an alias
 * for editing whichever Collective member happens to be named as the planning
 * agent. Talking to Verdell and decomposing an objective are two different jobs
 * and belong on two independently configurable models.
 *
 * The Advanced disclosure exists so an ordinary setup is three controls. A
 * person who never opens it has still configured Verdell correctly.
 */
import React from 'react';
import {
  ORCHESTRATION_ROLES,
  type ClaudeCodeStatus,
  type CodexStatus,
  type ConfiguredRoute,
  type EffectiveRoute,
  type ExecutiveBackend,
  type ExecutionBackend,
  type ProviderDescription,
  type RouteRole,
  type RouteScope,
  type ProviderModel,
} from '../../lib/api';
import type { ModelsStatus } from '../../lib/models';
import { RouteChooser, type RouteChoice } from './RouteChooser';

const ROLE_LABEL: Record<RouteRole, string> = {
  conversation: 'Verdell Model',
  planning: 'Planning',
  worker: 'Doing the work',
  reviewer: 'Reviewing the work',
  deliverable_review: 'Checking what was delivered',
  vision: 'Looking at images',
  reasoning: 'Deep reasoning',
};

const ROLE_DESCRIPTION: Record<RouteRole, string> = {
  conversation: 'The model Verdell uses when you are talking to it.',
  planning: 'Breaking an objective into a plan.',
  worker: 'A member with no model of its own, carrying out a task.',
  reviewer: 'Judging one piece of work against its criteria.',
  deliverable_review: 'Checking a finished plan actually delivered what was asked.',
  vision: 'Describes images to members whose own model cannot see them. Never borrowed from another role.',
  reasoning: 'Architecture-level LAB work and repairs that keep failing. Optional: without it, that work plans first on the Verdell model.',
};

export interface ModelsPanelProps {
  providers: ProviderDescription[];
  routes: ConfiguredRoute[];
  effective: Partial<Record<RouteRole, EffectiveRoute>>;
  /** Effective routes resolved against the open project, when there is one. */
  projectEffective?: Partial<Record<RouteRole, EffectiveRoute>>;
  project?: { id: string; name: string } | null;
  busy?: boolean;
  onSetRoute: (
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
  onClearRoute: (
    scope: RouteScope,
    scopeId: string,
    role: RouteRole | ''
  ) => Promise<void> | void;
  modelsFor: (accountId: string) => Array<ProviderModel | string>;
  modelCatalogFor?: (accountId: string) => ProviderModel[];
  modelStatusFor?: (accountId: string) => ModelsStatus;
  onNeedModels?: (accountId: string) => void;
  executiveBackend?: ExecutiveBackend;
  claudeStatus?: ClaudeCodeStatus | null;
  codexStatus?: CodexStatus | null;
  onSetExecutiveBackend?: (backend: ExecutiveBackend) => Promise<void> | void;
}

function findRoute(
  routes: ConfiguredRoute[],
  scope: RouteScope,
  scopeId: string,
  role: RouteRole | ''
) {
  const found = routes.find(
    (route) => route.scope === scope && route.scope_id === scopeId && route.role === role
  );
  if (!found) return null;
  return {
    account: found.account,
    model: found.model,
    fallback: found.fallback,
    // The listing publishes the fallback account only; its model comes back on
    // the next read of the row it was written to. Not invented here.
    fallbackModel: '',
    backend: (found.backend || 'provider') as ExecutionBackend,
  };
}

export const ModelsPanel: React.FC<ModelsPanelProps> = ({
  providers,
  routes,
  effective,
  projectEffective = {},
  project = null,
  busy = false,
  onSetRoute,
  onClearRoute,
  modelsFor,
  modelCatalogFor,
  modelStatusFor,
  onNeedModels,
  executiveBackend = 'provider',
  claudeStatus = null,
  codexStatus = null,
  onSetExecutiveBackend,
}) => {
  const body = (choice: RouteChoice) => ({
    account: choice.account,
    model: choice.model,
    fallback_account: choice.fallback,
    fallback_model: choice.fallbackModel,
    backend: choice.backend || 'provider',
  });
  const codexModels = codexStatus?.models || [];
  // The executive resolves through the planning role, so that is the row its
  // model is written to. One record, so Settings and the runtime cannot
  // disagree about which model is the executive.
  const executiveModel = findRoute(routes, 'global', '', 'planning')?.model || '';
  const executiveResolved = effective.planning?.resolved || null;
  const setExecutiveModel = (model: string) =>
    onSetRoute('global', '', 'planning', {
      account: '',
      model,
      fallback_account: '',
      fallback_model: '',
      backend: executiveBackend as ExecutionBackend,
    });

  return (
    <div className="space-y-3.5">
      <div>
        <h3 className="font-display text-base font-bold text-verdell-chocolate">
          Models &amp; Providers
        </h3>
        <p className="font-serif italic text-xs text-verdell-chocolate/75 mt-0.5">
          Verdell never picks a model on its own. Anything without one says so rather than quietly
          using something else.
        </p>
      </div>

      <section
        className="space-y-2.5 p-4 rounded-xl border border-verdell-chocolate/20 bg-white/40"
        aria-labelledby="executive-brain-heading"
      >
        <div>
          <h4 id="executive-brain-heading" className="font-sans font-bold text-sm text-verdell-chocolate">
            Verdell Executive
          </h4>
          <p className="font-serif italic text-[11px] text-verdell-chocolate/75 mt-0.5">
            Who plans, casts and sets direction. Other roles below can use different backends.
          </p>
        </div>
        <div role="radiogroup" aria-label="Executive Brain" className="grid grid-cols-3 gap-2">
          {(
            [
              {
                id: 'provider' as const,
                title: 'Provider',
                detail: 'Configured planning model/provider.',
              },
              {
                id: 'claude-code' as const,
                title: 'Claude Code',
                detail: 'Local Claude Code subscription.',
              },
              {
                id: 'codex' as const,
                title: 'Codex',
                detail: 'Local Codex ChatGPT subscription.',
              },
            ] as const
          ).map((option) => (
            <label
              key={option.id}
              className={`p-2.5 rounded-xl border text-left cursor-pointer transition-all ${
                executiveBackend === option.id
                  ? 'border-verdell-chocolate bg-verdell-mustard text-verdell-chocolate font-bold shadow-xs'
                  : 'border-verdell-chocolate/20 bg-white/40 hover:bg-white text-verdell-chocolate'
              }`}
            >
              <input
                type="radio"
                name="executive-brain"
                aria-label={option.title}
                className="sr-only"
                checked={executiveBackend === option.id}
                onChange={() => void onSetExecutiveBackend?.(option.id)}
              />
              <div className="text-xs font-bold">{option.title}</div>
              <div className="text-[10px] opacity-75 mt-0.5 leading-snug font-normal">
                {option.detail}
              </div>
            </label>
          ))}
        </div>
        {/* A backend is a runtime, not a mind. One Codex installation holds
            Astra, Luna and Sol; picking Codex does not pick which of them does
            Verdell's executive thinking, so the model is chosen here and
            written onto the planning route the executive actually resolves. */}
        {executiveBackend !== 'provider' && (
          <div className="space-y-1.5">
            <label className="block">
              <span className="text-[11px] font-sans font-bold text-verdell-chocolate">
                Executive model
              </span>
              {executiveBackend === 'codex' && (codexModels.length > 0 || executiveModel) ? (
                <select
                  aria-label="Executive model"
                  value={executiveModel}
                  disabled={busy}
                  onChange={(event) => {
                    const next = event.target.value;
                    if (next && codexModels.length > 0 && !codexModels.includes(next)) return;
                    void setExecutiveModel(next);
                  }}
                  className="mt-1 w-full px-2 py-1.5 rounded-lg border border-verdell-chocolate/20 bg-white text-xs"
                >
                  <option value="">Codex runtime default</option>
                  {executiveModel && !codexModels.includes(executiveModel) ? (
                    <option value={executiveModel} disabled>
                      {`${executiveModel} — Not available on this account`}
                    </option>
                  ) : null}
                  {codexModels.map((item) => (
                    <option key={item} value={item}>
                      {item}
                    </option>
                  ))}
                </select>
              ) : (
                // The Claude CLI publishes no machine-readable model list, so
                // this is a field rather than a menu of names we made up.
                <input
                  aria-label="Executive model"
                  placeholder={
                    executiveBackend === 'claude-code'
                      ? 'Model alias or id, e.g. sonnet'
                      : 'Model id'
                  }
                  defaultValue={executiveModel}
                  disabled={busy}
                  onBlur={(event) => void setExecutiveModel(event.target.value)}
                  className="mt-1 w-full px-2 py-1.5 rounded-lg border border-verdell-chocolate/20 bg-white text-xs"
                />
              )}
            </label>
            <p
              className="text-[11px] font-sans"
              role="status"
              data-testid="executive-effective"
            >
              {executiveResolved ? (
                <span className="font-bold text-verdell-chocolate">
                  {`Executive work runs on ${
                    executiveResolved.backend === 'codex'
                      ? 'Codex'
                      : executiveResolved.backend === 'claude-code'
                        ? 'Claude Code'
                        : executiveResolved.account
                  } · ${executiveResolved.model || 'runtime default'}`}
                </span>
              ) : (
                <span className="text-verdell-chocolate/50">Reading the current setting…</span>
              )}
            </p>
          </div>
        )}

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
          {claudeStatus && (
            <ul
              className="text-[11px] font-sans text-verdell-chocolate/80 space-y-0.5 pl-1"
              aria-label="Claude Code status"
            >
              <li className="font-bold">Claude Code</li>
              <li>{claudeStatus.installed ? 'Installed' : 'Not installed'}</li>
              <li>{claudeStatus.authenticated ? 'Authenticated' : 'Sign-in required'}</li>
              {claudeStatus.subscription ? <li>{claudeStatus.subscription}</li> : null}
              <li>{claudeStatus.ready ? 'Ready' : claudeStatus.reason || 'Unavailable'}</li>
            </ul>
          )}
          {codexStatus && (
            <ul
              className="text-[11px] font-sans text-verdell-chocolate/80 space-y-0.5 pl-1"
              aria-label="Codex status"
            >
              <li className="font-bold">Codex</li>
              <li>{codexStatus.installed ? 'Installed' : 'Not installed'}</li>
              <li>{codexStatus.authenticated ? 'Authenticated' : 'Sign-in required'}</li>
              {codexStatus.subscription ? <li>{codexStatus.subscription}</li> : null}
              <li>{codexStatus.ready ? 'Ready' : codexStatus.reason || 'Unavailable'}</li>
              <li>
                {codexStatus.models.length
                  ? `Available models: ${codexStatus.models.join(', ')}`
                  : 'Available models: not verified'}
              </li>
            </ul>
          )}
        </div>
      </section>

      <RouteChooser
        label={ROLE_LABEL.conversation}
        description={ROLE_DESCRIPTION.conversation}
        providers={providers}
        configured={findRoute(routes, 'global', '', 'conversation')}
        effective={effective.conversation || null}
        allowFallback
        allowBackend
        busy={busy}
        modelsFor={modelsFor}
        modelCatalogFor={modelCatalogFor}
        modelStatusFor={modelStatusFor}
        onNeedModels={onNeedModels}
        codexModels={codexModels}
        onChoose={(choice) => void onSetRoute('global', '', 'conversation', body(choice))}
      />

      <RouteChooser
        label="Global default"
        description="Used by anything that has not been given a model of its own."
        providers={providers}
        configured={findRoute(routes, 'global', '', '')}
        effective={effective.worker || null}
        allowFallback
        allowBackend
        busy={busy}
        modelsFor={modelsFor}
        modelCatalogFor={modelCatalogFor}
        modelStatusFor={modelStatusFor}
        onNeedModels={onNeedModels}
        codexModels={codexModels}
        onChoose={(choice) => void onSetRoute('global', '', '', body(choice))}
      />

      {project && (
        <RouteChooser
          label={`This project — ${project.name}`}
          description="Everything in this project, unless a member or a role says otherwise."
          providers={providers}
          projectName={project.name}
          configured={findRoute(routes, 'project', project.id, '')}
          effective={projectEffective.worker || null}
          inheritLabel="Inherit the global default"
          allowFallback
          allowBackend
          busy={busy}
          modelsFor={modelsFor}
          modelCatalogFor={modelCatalogFor}
          modelStatusFor={modelStatusFor}
          onNeedModels={onNeedModels}
          codexModels={codexModels}
          onChoose={(choice) => void onSetRoute('project', project.id, '', body(choice))}
          onInherit={() => void onClearRoute('project', project.id, '')}
        />
      )}

      {/* Closed by default. A normal setup is the three controls above; this is
          for somebody who wants review on a different model from the work. */}
      <details className="space-y-2">
        <summary className="cursor-pointer font-sans font-bold text-xs text-verdell-chocolate/80">
          Advanced — how work is planned, done and reviewed
        </summary>
        <p className="font-serif italic text-[11px] text-verdell-chocolate/70 mt-1.5 mb-2">
          Each step of a job can answer on its own model. Anything left inheriting follows the
          setting above it.
        </p>
        <div className="space-y-2">
          {ORCHESTRATION_ROLES.map((role) => (
            <RouteChooser
              key={role}
              label={ROLE_LABEL[role]}
              description={ROLE_DESCRIPTION[role]}
              providers={providers}
              configured={findRoute(routes, 'global', '', role)}
              effective={effective[role] || null}
              inheritLabel="Inherit the global default"
              allowFallback
              allowBackend
              busy={busy}
              modelsFor={modelsFor}
              modelCatalogFor={modelCatalogFor}
              modelStatusFor={modelStatusFor}
              onNeedModels={onNeedModels}
              codexModels={codexModels}
              onChoose={(choice) => void onSetRoute('global', '', role, body(choice))}
              onInherit={() => void onClearRoute('global', '', role)}
            />
          ))}
        </div>

        {project && (
          <>
            <p className="font-sans font-bold text-xs text-verdell-chocolate/80 mt-3 mb-1.5">
              Just for {project.name}
            </p>
            <div className="space-y-2">
              {ORCHESTRATION_ROLES.map((role) => (
                <RouteChooser
                  key={`project-${role}`}
                  label={`${ROLE_LABEL[role]} in ${project.name}`}
                  providers={providers}
                  projectName={project.name}
                  configured={findRoute(routes, 'project', project.id, role)}
                  effective={projectEffective[role] || null}
                  inheritLabel={`Inherit ${project.name}'s default`}
                  allowFallback
                  allowBackend
                  busy={busy}
                  modelsFor={modelsFor}
                  codexModels={codexModels}
                  onChoose={(choice) => void onSetRoute('project', project.id, role, body(choice))}
                  onInherit={() => void onClearRoute('project', project.id, role)}
                />
              ))}
            </div>
          </>
        )}
      </details>
    </div>
  );
};
