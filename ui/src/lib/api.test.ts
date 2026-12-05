import { describe, expect, it, vi } from 'vitest';
import { VerdellApi, VerdellApiError } from './api';

function respond(status: number, body: unknown): Response {
  return new Response(status === 204 ? null : JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

function apiWith(handler: (url: string, init?: RequestInit) => Promise<Response>) {
  const fetchImpl = vi.fn((input: RequestInfo | URL, init?: RequestInit) =>
    handler(String(input), init)
  ) as unknown as typeof fetch;
  return { api: new VerdellApi('/api', fetchImpl), fetchImpl };
}

describe('VerdellApi', () => {
  it('reads the agent roster from the daemon', async () => {
    const { api } = apiWith(async () =>
      respond(200, { agents: [{ id: 'agt_1', name: 'Verdell' }] })
    );
    const agents = await api.listAgents();
    expect(agents).toHaveLength(1);
    expect(agents[0].name).toBe('Verdell');
  });

  describe('failures stay distinguishable', () => {
    const cases: [number, string, string][] = [
      [401, 'missing bearer token', 'unauthorized'],
      [403, 'invalid bearer token', 'unauthorized'],
      [404, 'no such project', 'not_found'],
      [422, 'the outcome could not be planned: no tasks', 'unplannable'],
      [502, 'the planner output was truncated', 'planner_truncated'],
      [503, 'no planning agent is configured', 'planner_unavailable'],
      [500, 'boom', 'server'],
      [409, 'already exists', 'rejected'],
    ];

    it.each(cases)('maps %i to %s', async (status, detail, kind) => {
      const { api } = apiWith(async () => respond(status, { detail }));
      await expect(api.labProjects()).rejects.toMatchObject({ kind, status, detail });
    });
  });

  it('reports a dead daemon as disconnected rather than as a server error', async () => {
    const { api } = apiWith(async () => {
      throw new TypeError('Failed to fetch');
    });
    const error = await api.health().catch((thrown) => thrown);
    expect(error).toBeInstanceOf(VerdellApiError);
    expect(error.kind).toBe('disconnected');
    expect(error.humanMessage).toContain('not answering');
  });

  it('lets an aborted request stay an abort, not a dead backend', async () => {
    const { api } = apiWith(async () => {
      const error = new Error('aborted');
      error.name = 'AbortError';
      throw error;
    });
    await expect(api.labProjects()).rejects.toMatchObject({ name: 'AbortError' });
  });

  it('never invents a response when the daemon fails', async () => {
    const { api } = apiWith(async () => respond(503, { detail: 'planner down' }));
    await expect(api.labProjects()).rejects.toBeInstanceOf(VerdellApiError);
  });

  it('lists provider accounts from the daemon', async () => {
    const { api } = apiWith(async () =>
      respond(200, {
        providers: [{ id: 'local', family: 'ollama', credential_required: false, credential_present: false }],
      })
    );
    const providers = await api.listProviders();
    expect(providers[0].id).toBe('local');
    expect(providers[0].credential_required).toBe(false);
  });

  it('sends a credential and keeps only credential_present from the reply', async () => {
    const secret = 'sk-must-never-be-kept';
    let sent: unknown = null;
    const { api } = apiWith(async (_url, init) => {
      sent = JSON.parse(String(init?.body));
      return respond(200, { id: 'deepseek', credential_present: true });
    });
    const result = await api.putProviderCredential('deepseek', secret);
    expect(sent).toEqual({ secret });
    expect(result).toEqual({ id: 'deepseek', credential_present: true });
    expect(JSON.stringify(result)).not.toContain(secret);
  });

  it('patches the planning agent without a restart flag being required by the client', async () => {
    const { api } = apiWith(async () =>
      respond(200, {
        ok: true,
        settings: { orchestration: { planning_agent: 'Planner', max_output_tokens: 8192 } },
        restart_required: [],
      })
    );
    const result = await api.patchSettings({ orchestration: { planning_agent: 'Planner' } });
    expect(result.restart_required).toEqual([]);
    expect(result.settings.orchestration?.planning_agent).toBe('Planner');
  });

  it('patches the executive brain without a restart', async () => {
    const bodies: unknown[] = [];
    const { api } = apiWith(async (_url, init) => {
      bodies.push(init?.body ? JSON.parse(String(init.body)) : null);
      return respond(200, {
        ok: true,
        settings: {
          orchestration: { planning_agent: 'Planner', executive_backend: 'claude-code' },
        },
        restart_required: [],
      });
    });
    const result = await api.patchSettings({
      orchestration: { executive_backend: 'claude-code' },
    });
    expect(bodies[0]).toEqual({ orchestration: { executive_backend: 'claude-code' } });
    expect(result.restart_required).toEqual([]);
    expect(result.settings.orchestration?.executive_backend).toBe('claude-code');
  });
});

describe('routes and integrations', () => {
  it('asks for the effective route without putting anything sensitive in the URL', async () => {
    const urls: string[] = [];
    const { api } = apiWith(async (url) => {
      urls.push(url);
      return respond(200, { role: 'conversation', considered: [], resolved: null });
    });
    await api.effectiveRoute('conversation', { projectId: 'prj_1' });
    expect(urls[0]).toBe('/api/v1/providers/routes/effective/conversation?project_id=prj_1');
  });

  it('omits empty scoping rather than sending blank query values', async () => {
    const urls: string[] = [];
    const { api } = apiWith(async (url) => {
      urls.push(url);
      return respond(200, { role: 'worker', considered: [], resolved: null });
    });
    await api.effectiveRoute('worker');
    expect(urls[0]).toBe('/api/v1/providers/routes/effective/worker');
  });

  it('sends a route with an empty scope id and role as a dash', async () => {
    const seen: Array<[string, string | undefined]> = [];
    const { api } = apiWith(async (url, init) => {
      seen.push([url, init?.method]);
      return respond(200, { account: 'deepseek', model: 'deepseek-chat', origin: '', fallback: '' });
    });
    await api.setRoute('global', '', '', {
      account: 'deepseek',
      model: 'deepseek-chat',
      fallback_account: '',
      fallback_model: '',
    });
    expect(seen[0]).toEqual(['/api/v1/providers/routes/global/-/-', 'PUT']);
  });

  it('clears a project role override at its own scope', async () => {
    const seen: Array<[string, string | undefined]> = [];
    const { api } = apiWith(async (url, init) => {
      seen.push([url, init?.method]);
      return respond(200, { cleared: true });
    });
    await api.clearRoute('project', 'prj_1', 'reviewer');
    expect(seen[0]).toEqual(['/api/v1/providers/routes/project/prj_1/reviewer', 'DELETE']);
  });

  it('reads the configured routes', async () => {
    const { api } = apiWith(async () =>
      respond(200, {
        routes: [{ scope: 'global', scope_id: '', role: '', account: 'local', model: 'q', origin: '', fallback: '' }],
      })
    );
    const routes = await api.listRoutes();
    expect(routes).toHaveLength(1);
    expect(routes[0].account).toBe('local');
  });

  it('switches a provider off without sending anything else', async () => {
    let body: unknown = null;
    const { api } = apiWith(async (_url, init) => {
      body = JSON.parse(String(init?.body));
      return respond(200, { provider: { id: 'deepseek', enabled: false } });
    });
    const provider = await api.updateProvider('deepseek', { enabled: false });
    expect(body).toEqual({ enabled: false });
    expect(provider.enabled).toBe(false);
  });

  it('never puts an integration secret in the URL', async () => {
    const seen: Array<[string, BodyInit | null | undefined]> = [];
    const { api } = apiWith(async (url, init) => {
      seen.push([url, init?.body]);
      return respond(200, { id: 'pinterest', credential_present: true });
    });
    await api.putIntegrationCredential('pinterest', 'pina-secret');
    expect(seen[0][0]).toBe('/api/v1/integrations/pinterest/credential');
    expect(seen[0][0]).not.toContain('pina-secret');
    expect(seen[0][1]).toBe(JSON.stringify({ secret: 'pina-secret' }));
  });

  it('never puts a provider secret in the URL either', async () => {
    const seen: string[] = [];
    const { api } = apiWith(async (url) => {
      seen.push(url);
      return respond(200, { id: 'deepseek', credential_present: true });
    });
    await api.putProviderCredential('deepseek', 'sk-secret');
    expect(seen[0]).toBe('/api/v1/providers/deepseek/credential');
    expect(seen[0]).not.toContain('sk-secret');
  });

  it('reads the integrations listing', async () => {
    const { api } = apiWith(async () =>
      respond(200, {
        integrations: [
          { id: 'pinterest', label: 'Pinterest', credential_required: true, state: 'needs_credential' },
        ],
      })
    );
    const integrations = await api.listIntegrations();
    expect(integrations[0].id).toBe('pinterest');
  });

  it('clears an integration credential', async () => {
    const seen: Array<[string, string | undefined]> = [];
    const { api } = apiWith(async (url, init) => {
      seen.push([url, init?.method]);
      return respond(200, { id: 'pinterest', credential_present: false });
    });
    await api.deleteIntegrationCredential('pinterest');
    expect(seen[0]).toEqual(['/api/v1/integrations/pinterest/credential', 'DELETE']);
  });
});
