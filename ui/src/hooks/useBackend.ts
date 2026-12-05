import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AgentSummary,
  CapabilityInfo,
  ClaudeCodeStatus,
  CodexStatus,
  ExecutiveBackend,
  HealthReport,
  ProviderDescription,
  VerdellApi,
  VerdellApiError,
  verdellApi,
} from '../lib/api';

/**
 * Is Verdell there, and who is it hosting.
 *
 * Connection is observed rather than assumed: the health endpoint is polled,
 * and any other call that fails at the transport layer reports in here too, so
 * a daemon that dies between polls is visible immediately rather than at the
 * next tick. `unauthorized` is kept apart from `disconnected` because they are
 * different problems with different fixes — one is "start the daemon", the
 * other is "fix the token".
 */
export type ConnectionState = 'connecting' | 'connected' | 'disconnected' | 'unauthorized';

export const HEALTH_INTERVAL_MS = 10_000;

export interface BackendState {
  connection: ConnectionState;
  health: HealthReport | null;
  agents: AgentSummary[];
  providers: ProviderDescription[];
  capabilities: CapabilityInfo[];
  planningAgent: string;
  maxOutputTokens: number;
  executiveBackend: ExecutiveBackend;
  claudeStatus: ClaudeCodeStatus | null;
  codexStatus: CodexStatus | null;
  globalAutonomyProfile: string;
  globalAutonomyCustom: Record<string, unknown>;
  /** The model an agent with no provider account of its own actually uses. */
  machineModel: string;
  error: VerdellApiError | null;
  refresh: () => void;
  /** Let another caller's transport failure update the lamp. */
  reportFailure: (error: unknown) => void;
  reportSuccess: () => void;
}

export function useBackend(
  api: VerdellApi = verdellApi,
  intervalMs: number = HEALTH_INTERVAL_MS
): BackendState {
  const [connection, setConnection] = useState<ConnectionState>('connecting');
  const [health, setHealth] = useState<HealthReport | null>(null);
  const [agents, setAgents] = useState<AgentSummary[]>([]);
  const [providers, setProviders] = useState<ProviderDescription[]>([]);
  const [capabilities, setCapabilities] = useState<CapabilityInfo[]>([]);
  const [planningAgent, setPlanningAgent] = useState('');
  const [maxOutputTokens, setMaxOutputTokens] = useState(8192);
  const [executiveBackend, setExecutiveBackend] = useState<ExecutiveBackend>('provider');
  const [claudeStatus, setClaudeStatus] = useState<ClaudeCodeStatus | null>(null);
  const [codexStatus, setCodexStatus] = useState<CodexStatus | null>(null);
  const [globalAutonomyProfile, setGlobalAutonomyProfile] = useState('balanced');
  const [globalAutonomyCustom, setGlobalAutonomyCustom] = useState<Record<string, unknown>>({});
  const [error, setError] = useState<VerdellApiError | null>(null);
  const [nonce, setNonce] = useState(0);
  // What the last successful check saw. A reconnection has to reload the
  // roster; a run of successful checks must not reload it every ten seconds.
  const wasConnected = useRef(false);
  const loadedNonce = useRef(-1);

  const refresh = useCallback(() => setNonce((value) => value + 1), []);

  const reportFailure = useCallback((failure: unknown) => {
    if (failure instanceof VerdellApiError) {
      if (failure.kind === 'disconnected') {
        wasConnected.current = false;
        setConnection('disconnected');
        setError(failure);
      } else if (failure.kind === 'unauthorized') {
        wasConnected.current = false;
        setConnection('unauthorized');
        setError(failure);
      }
    }
  }, []);

  const reportSuccess = useCallback(() => {
    setConnection((current) => (current === 'connected' ? current : 'connected'));
  }, []);

  useEffect(() => {
    let cancelled = false;
    const controller = new AbortController();

    const check = async () => {
      try {
        const report = await api.health(controller.signal);
        if (cancelled) return;
        setHealth(report);
        setConnection('connected');
        setError(null);
        const shouldLoadRoster = !wasConnected.current || loadedNonce.current !== nonce;
        wasConnected.current = true;
        if (shouldLoadRoster) {
          loadedNonce.current = nonce;
          try {
            const [roster, accounts, caps, settings, autonomy] = await Promise.all([
              api.listAgents(controller.signal),
              api.listProviders(controller.signal),
              api.listCapabilities(controller.signal),
              api.getSettings(controller.signal),
              typeof api.getAutonomy === 'function' ? api.getAutonomy(controller.signal) : Promise.resolve(null),
            ]);
            if (!cancelled) {
              setAgents(roster);
              setProviders(accounts);
              setCapabilities(caps);
              setPlanningAgent(settings.orchestration?.planning_agent || '');
              setMaxOutputTokens(settings.orchestration?.max_output_tokens || 8192);
              setExecutiveBackend(
                settings.orchestration?.executive_backend === 'claude-code' ||
                  settings.orchestration?.executive_backend === 'codex'
                  ? settings.orchestration.executive_backend
                  : 'provider'
              );
              setClaudeStatus(settings.readonly?.claude_code || null);
              setCodexStatus(settings.readonly?.codex || null);
              setGlobalAutonomyProfile(autonomy?.profile || 'balanced');
              let custom = autonomy?.custom || {};
              if (Object.keys(custom).length === 0 && autonomy?.custom_json) {
                try {
                  const parsed = JSON.parse(autonomy.custom_json);
                  if (parsed && typeof parsed === 'object') custom = parsed;
                } catch {
                  custom = {};
                }
              }
              setGlobalAutonomyCustom(custom);
            }
          } catch (rosterError) {
            if (!cancelled) reportFailure(rosterError);
          }
        }
      } catch (healthError) {
        if (cancelled || (healthError as Error)?.name === 'AbortError') return;
        wasConnected.current = false;
        setAgents([]);
        if (healthError instanceof VerdellApiError) {
          setError(healthError);
          setConnection(healthError.kind === 'unauthorized' ? 'unauthorized' : 'disconnected');
        } else {
          setConnection('disconnected');
        }
      }
    };

    void check();
    const timer = setInterval(() => void check(), intervalMs);
    return () => {
      cancelled = true;
      controller.abort();
      clearInterval(timer);
    };
  }, [api, intervalMs, nonce, reportFailure]);

  const machineModel = health?.model || '';

  return useMemo(
    () => ({
      connection,
      health,
      agents,
      providers,
      capabilities,
      planningAgent,
      maxOutputTokens,
      executiveBackend,
      claudeStatus,
      codexStatus,
      globalAutonomyProfile,
      globalAutonomyCustom,
      machineModel,
      error,
      refresh,
      reportFailure,
      reportSuccess,
    }),
    [
      connection,
      health,
      agents,
      providers,
      capabilities,
      planningAgent,
      maxOutputTokens,
      executiveBackend,
      claudeStatus,
      codexStatus,
      globalAutonomyProfile,
      globalAutonomyCustom,
      machineModel,
      error,
      refresh,
      reportFailure,
      reportSuccess,
    ]
  );
}
