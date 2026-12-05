import { act, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AgentSummary, HealthReport, VerdellApi, VerdellApiError, VerdellSettings } from '../lib/api';
import { useBackend } from './useBackend';

const health: HealthReport = {
  status: 'ready',
  version: '0.1.0',
  bind: '127.0.0.1:17622',
  provider: 'ready',
  model: 'qwen3.8:27b',
  tools: 54,
};

const roster: AgentSummary[] = [
  {
    id: 'agt_1',
    name: 'Verdell',
    description: '',
    enabled: true,
    reasoning_route: 'local',
    model: '',
    provider: null,
    philosophy: '',
    directives: '',
    capabilities: [],
    created_at: 1,
    updated_at: 1,
  },
];

class FakeApi {
  health = vi.fn(async () => health);
  listAgents = vi.fn(async () => roster);
  listProviders = vi.fn(async () => []);
  listCapabilities = vi.fn(async () => []);
  getSettings = vi.fn(async (): Promise<VerdellSettings> => ({
    orchestration: { planning_agent: '', max_output_tokens: 8192 },
  }));
}

function setup(api: FakeApi) {
  return renderHook(() => useBackend(api as unknown as VerdellApi, 100));
}

beforeEach(() => vi.useFakeTimers({ shouldAdvanceTime: true }));
afterEach(() => vi.useRealTimers());

describe('backend connection', () => {
  it('loads the persisted executive brain from settings', async () => {
    const api = new FakeApi();
    api.getSettings.mockResolvedValue({
      orchestration: {
        planning_agent: '',
        max_output_tokens: 8192,
        executive_backend: 'claude-code',
      },
      readonly: {
        claude_code: {
          installed: true,
          authenticated: true,
          subscription: 'Claude Pro',
          ready: true,
          reason: '',
        },
        codex: {
          installed: true,
          authenticated: true,
          subscription: 'ChatGPT',
          ready: true,
          reason: '',
          models: ['gpt-5.6-luna'],
        },
      },
    });
    const { result } = setup(api);
    await waitFor(() => expect(result.current.connection).toBe('connected'));
    expect(result.current.executiveBackend).toBe('claude-code');
    expect(result.current.claudeStatus?.subscription).toBe('Claude Pro');
    expect(result.current.codexStatus?.subscription).toBe('ChatGPT');
    expect(result.current.codexStatus?.models).toContain('gpt-5.6-luna');
    expect(JSON.stringify(result.current.claudeStatus)).not.toMatch(/token|sk-/);
    expect(JSON.stringify(result.current.codexStatus)).not.toMatch(/token|sk-/);
  });

  it('reports Connected and loads the real roster', async () => {
    const api = new FakeApi();
    const { result } = setup(api);
    await waitFor(() => expect(result.current.connection).toBe('connected'));
    expect(result.current.agents).toEqual(roster);
    expect(result.current.machineModel).toBe('qwen3.8:27b');
  });

  it('reports Disconnected rather than pretending, and empties the roster', async () => {
    const api = new FakeApi();
    api.health.mockRejectedValue(new VerdellApiError('disconnected', 0, 'no response'));
    const { result } = setup(api);
    await waitFor(() => expect(result.current.connection).toBe('disconnected'));
    expect(result.current.agents).toEqual([]);
    expect(result.current.error?.kind).toBe('disconnected');
  });

  it('keeps "not authorised" apart from "not running"', async () => {
    const api = new FakeApi();
    api.health.mockRejectedValue(new VerdellApiError('unauthorized', 401, 'missing bearer token'));
    const { result } = setup(api);
    await waitFor(() => expect(result.current.connection).toBe('unauthorized'));
  });

  it('recovers when the daemon comes back, and reloads the roster once', async () => {
    const api = new FakeApi();
    api.health.mockRejectedValueOnce(new VerdellApiError('disconnected', 0, 'no response'));
    const { result } = setup(api);
    await waitFor(() => expect(result.current.connection).toBe('disconnected'));

    await act(async () => { await vi.advanceTimersByTimeAsync(150); });
    await waitFor(() => expect(result.current.connection).toBe('connected'));
    expect(result.current.agents).toEqual(roster);

    // Still connected several polls later: the roster is not refetched every tick.
    await act(async () => { await vi.advanceTimersByTimeAsync(400); });
    expect(api.listAgents).toHaveBeenCalledTimes(1);
  });

  it('lets another call’s transport failure move the lamp', async () => {
    const api = new FakeApi();
    const { result } = setup(api);
    await waitFor(() => expect(result.current.connection).toBe('connected'));
    act(() => {
      result.current.reportFailure(new VerdellApiError('disconnected', 0, 'no response'));
    });
    expect(result.current.connection).toBe('disconnected');
  });
});
