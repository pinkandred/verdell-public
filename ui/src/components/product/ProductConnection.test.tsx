import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { ProductShell } from './ProductShell';
import { verdellApi, VerdellApiError } from '../../lib/api';

/**
 * What the studio says when the daemon is not there.
 *
 * The header lamp is the only always-visible report on the backend, and it had
 * one word for four different situations: anything that was not `connected`
 * read as "Connecting…". A daemon that has died therefore looks exactly like a
 * daemon that is still starting up, and a submitted prompt that was refused at
 * the socket looks like a model taking its time. That is precisely the state a
 * person cannot diagnose, so these tests pin the distinction.
 */

// A mutable double, so each test can put the backend in the state it is about.
const backend = {
  connection: 'connected' as string,
  agents: [],
  providers: [],
  capabilities: [],
  planningAgent: '',
  maxOutputTokens: 8192,
  globalAutonomyProfile: 'balanced',
  globalAutonomyCustom: {},
  machineModel: '',
  error: null,
  refresh: () => undefined,
  reportFailure: vi.fn(),
  reportSuccess: vi.fn(),
};
vi.mock('../../hooks/useBackend', () => ({ useBackend: () => backend }));
vi.mock('../../services/presentation', async () => {
  const lexicon = await vi.importActual<typeof import('../../lib/lexicon')>('../../lib/lexicon');
  return {
    PresentationService: { setSettings: vi.fn() },
    usePresentation: () => ({ t: (key: string, fallback?: string) => lexicon.t(key, 'verdell', fallback) }),
  };
});
vi.mock('../../lib/api', async () => {
  const actual = await vi.importActual<typeof import('../../lib/api')>('../../lib/api');
  return {
    // The real error class: its `kind` and its human line are the behaviour
    // under test, and a stub would only prove the stub.
    VerdellApiError: actual.VerdellApiError,
    ROUTE_ROLES: actual.ROUTE_ROLES,
    ORCHESTRATION_ROLES: actual.ORCHESTRATION_ROLES,
    verdellApi: {
      productProjects: vi.fn(), productSession: vi.fn(), productMessage: vi.fn(),
      approveProduct: vi.fn(), rerollProduct: vi.fn(), deferProduct: vi.fn(), productAttention: vi.fn(), uploadLibraryFile: vi.fn(),
      productReference: vi.fn(), contributeReference: vi.fn(), productDrafts: vi.fn(),
      referenceImageUrl: (s: string, a: string) => `/api/v1/product/references/${s}/${a}/content`,
      libraryContentUrl: (p: string, f: string) => `/api/v1/projects/${p}/library/${f}/content`,
      listRoutes: vi.fn(), listIntegrations: vi.fn(), effectiveRoute: vi.fn(),
      listProviderModels: vi.fn(), setRoute: vi.fn(), clearRoute: vi.fn(),
      updateProvider: vi.fn(), putIntegrationCredential: vi.fn(),
      deleteIntegrationCredential: vi.fn(), putProviderCredential: vi.fn(),
      deleteProviderCredential: vi.fn(), createProvider: vi.fn(), deleteProvider: vi.fn(),
      putAutonomy: vi.fn(), patchSettings: vi.fn(), updateAgent: vi.fn(),
      startConversation: vi.fn(), listMessages: vi.fn(), sendTurn: vi.fn(), createCouncil: vi.fn(),
    },
  };
});

beforeEach(() => {
  localStorage.clear();
  backend.connection = 'connected';
  backend.reportFailure = vi.fn();
  vi.mocked(verdellApi.productProjects).mockResolvedValue([]);
  vi.mocked(verdellApi.productDrafts).mockResolvedValue([]);
  vi.mocked(verdellApi.productSession).mockResolvedValue({ proposal: null, messages: [] });
  vi.mocked(verdellApi.listRoutes).mockResolvedValue([]);
  vi.mocked(verdellApi.listIntegrations).mockResolvedValue([]);
  vi.mocked(verdellApi.effectiveRoute).mockResolvedValue({
    role: 'planning', provider: 'local', model: '', source: 'global', configured: false,
  } as never);
});
afterEach(cleanup);

describe('the connection lamp', () => {
  it('says the daemon is unreachable rather than "Connecting"', async () => {
    backend.connection = 'disconnected';
    render(<ProductShell />);
    const lamp = await screen.findByTestId('connection-state');
    expect(lamp.textContent).toMatch(/offline|not answering|unreachable/i);
    expect(lamp.textContent).not.toMatch(/connecting/i);
  });

  it('says the token is the problem when the daemon rejects the connection', async () => {
    backend.connection = 'unauthorized';
    render(<ProductShell />);
    const lamp = await screen.findByTestId('connection-state');
    expect(lamp.textContent).toMatch(/authoris|authoriz/i);
    expect(lamp.textContent).not.toMatch(/connecting/i);
  });

  it('still says "Connecting" before the first health check has answered', async () => {
    backend.connection = 'connecting';
    render(<ProductShell />);
    const lamp = await screen.findByTestId('connection-state');
    expect(lamp.textContent).toMatch(/connecting/i);
  });
});

describe('a message that never reaches the daemon', () => {
  it('tells the lamp immediately instead of waiting for the next health poll', async () => {
    vi.mocked(verdellApi.productMessage).mockRejectedValue(
      new VerdellApiError('disconnected', 0, 'Failed to fetch')
    );
    render(<ProductShell />);
    const box = screen.getByRole('textbox', { name: 'Message Verdell' });
    fireEvent.change(box, { target: { value: 'I want to make a small game about a mall.' } });
    fireEvent.keyDown(box, { key: 'Enter' });

    await waitFor(() =>
      expect(backend.reportFailure).toHaveBeenCalledWith(
        expect.objectContaining({ kind: 'disconnected' })
      )
    );
  });

  it('explains that the daemon may not be running, not "Failed to fetch"', async () => {
    vi.mocked(verdellApi.productMessage).mockRejectedValue(
      new VerdellApiError('disconnected', 0, 'Failed to fetch')
    );
    render(<ProductShell />);
    const box = screen.getByRole('textbox', { name: 'Message Verdell' });
    fireEvent.change(box, { target: { value: 'I want to make a small game about a mall.' } });
    fireEvent.keyDown(box, { key: 'Enter' });

    expect(await screen.findByText(/daemon may not be running/i)).toBeTruthy();
  });
});
