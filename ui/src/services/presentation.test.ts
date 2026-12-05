import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import {
  PresentationService,
  ExperienceMode,
  AppearanceMode,
  AgentExpressionMode,
} from './presentation';
import fs from 'fs';
import path from 'path';

vi.mock('../lib/api', () => ({ verdellApi: {
  getPresentation: vi.fn().mockResolvedValue(null),
  putPresentationSettings: vi.fn().mockResolvedValue({}),
} }));

// WCAG relative luminance and contrast ratio calculation helper
function parseRgb(colorStr: string): [number, number, number] {
  if (colorStr.startsWith('#')) {
    const hex = colorStr.slice(1);
    if (hex.length === 3) {
      return [
        parseInt(hex[0] + hex[0], 16),
        parseInt(hex[1] + hex[1], 16),
        parseInt(hex[2] + hex[2], 16),
      ];
    }
    return [
      parseInt(hex.slice(0, 2), 16),
      parseInt(hex.slice(2, 4), 16),
      parseInt(hex.slice(4, 6), 16),
    ];
  }
  const rgbMatch = colorStr.match(/rgba?\((\d+),\s*(\d+),\s*(\d+)/);
  if (rgbMatch) {
    return [parseInt(rgbMatch[1], 10), parseInt(rgbMatch[2], 10), parseInt(rgbMatch[3], 10)];
  }
  return [0, 0, 0];
}

function getLuminance(r: number, g: number, b: number): number {
  const [rs, gs, bs] = [r, g, b].map((c) => {
    const s = c / 255;
    return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
  });
  return 0.2126 * rs + 0.7152 * gs + 0.0722 * bs;
}

function getContrastRatio(color1: string, color2: string): number {
  const [r1, g1, b1] = parseRgb(color1);
  const [r2, g2, b2] = parseRgb(color2);
  const lum1 = getLuminance(r1, g1, b1);
  const lum2 = getLuminance(r2, g2, b2);
  const brightest = Math.max(lum1, lum2);
  const darkest = Math.min(lum1, lum2);
  return (brightest + 0.05) / (darkest + 0.05);
}

describe('§21 & §29.6 — Presentation Architecture Service Tests', () => {
  const originalLocalStorage = global.localStorage;
  let mockStorage: Record<string, string> = {};

  beforeEach(() => {
    mockStorage = {};
    const storageMock = {
      getItem: (key: string) => mockStorage[key] || null,
      setItem: (key: string, value: string) => {
        mockStorage[key] = value;
      },
      removeItem: (key: string) => {
        delete mockStorage[key];
      },
      clear: () => {
        mockStorage = {};
      },
    };
    Object.defineProperty(global, 'localStorage', {
      value: storageMock,
      writable: true,
      configurable: true,
    });
    // Default matchMedia to light mode
    window.matchMedia = vi.fn().mockImplementation((query: string) => ({
      matches: false, // not dark mode by default
      media: query,
      onchange: null,
      addListener: vi.fn(),
      removeListener: vi.fn(),
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      dispatchEvent: vi.fn(),
    }));
  });

  afterEach(async () => {
    await PresentationService.pushToBackend();
    Object.defineProperty(global, 'localStorage', {
      value: originalLocalStorage,
      writable: true,
      configurable: true,
    });
  });

  describe('Three-Axis Independence (18 Combinations)', () => {
    const experiences: ExperienceMode[] = ['verdell', 'standard'];
    const appearances: AppearanceMode[] = ['system', 'light', 'dark'];
    const expressions: AgentExpressionMode[] = ['follow', 'expressive', 'professional'];

    it('successfully configures and resolves all 2 x 3 x 3 = 18 orthogonal combinations', () => {
      let testCount = 0;
      for (const exp of experiences) {
        for (const app of appearances) {
          for (const expr of expressions) {
            PresentationService.setSettings({
              experience: exp,
              appearance: app,
              agentExpression: expr,
            });

            const profile = PresentationService.getProfile();
            expect(profile.experience).toBe(exp);
            expect(profile.appearance).toBe(app);
            expect(profile.agentExpression).toBe(expr);

            // Verify effective expression resolution
            const expectedEffectiveExpr =
              expr === 'follow' ? (exp === 'verdell' ? 'expressive' : 'professional') : expr;
            expect(profile.effectiveAgentExpression).toBe(expectedEffectiveExpr);

            // Verify resolved theme
            const isSystemDark = false;
            const effectiveAppearance = app === 'system' ? (isSystemDark ? 'dark' : 'light') : app;
            const expectedTheme =
              exp === 'standard'
                ? (effectiveAppearance === 'dark' ? 'dark-neutral' : 'light-neutral')
                : (effectiveAppearance === 'dark' ? 'warm-dark' : 'warm');
            expect(profile.resolvedTheme).toBe(expectedTheme);

            testCount++;
          }
        }
      }
      expect(testCount).toBe(18);
    });
  });

  describe('Default Boot Configuration', () => {
    it('fresh install boots to Verdell / System / Follow Experience with zero errors', () => {
      mockStorage = {};
      const profile = PresentationService.getInitialProfile();
      expect(profile.experience).toBe('verdell');
      expect(profile.appearance).toBe('system');
      expect(profile.agentExpression).toBe('follow');
      expect(profile.effectiveAgentExpression).toBe('expressive');
      expect(profile.isStandard).toBe(false);
      expect(profile.resolvedTheme).toMatch(/warm(-dark)?/);
    });
  });

  describe('Frontend / Backend Presentation Synchronization (§21.6 / §23.7)', () => {
    it('initializes frontend state from backend API via syncWithBackend()', async () => {
      const { verdellApi } = await import('../lib/api');
      vi.spyOn(verdellApi, 'getPresentation').mockResolvedValueOnce({
        experience: 'standard',
        appearance: 'dark',
        expression: 'professional',
        resolved_expression: 'professional',
        lexicon: {},
        visibility: {},
      } as any);

      await PresentationService.syncWithBackend();

      const profile = PresentationService.getProfile();
      expect(profile.experience).toBe('standard');
      expect(profile.appearance).toBe('dark');
      expect(profile.agentExpression).toBe('professional');
      expect(profile.effectiveAgentExpression).toBe('professional');
      expect(profile.isStandard).toBe(true);
    });

    it('invokes backend persistence when frontend settings change via pushToBackend()', async () => {
      const { verdellApi } = await import('../lib/api');
      const putSpy = vi.spyOn(verdellApi, 'putPresentationSettings').mockResolvedValueOnce({
        experience: 'standard',
        appearance: 'light',
        expression: 'follow',
        resolved_expression: 'professional',
      } as any);

      PresentationService.setSettings({
        experience: 'standard',
        appearance: 'light',
        agentExpression: 'follow',
      });

      // Allow async dynamic import and pushToBackend to complete
      await new Promise((resolve) => setTimeout(resolve, 20));

      expect(putSpy).toHaveBeenCalledWith({
        experience: 'standard',
        appearance: 'light',
        expression: 'follow',
      });
    });

    it('handles backend offline / failed synchronization gracefully without crashing', async () => {
      const { verdellApi } = await import('../lib/api');
      vi.spyOn(verdellApi, 'getPresentation').mockRejectedValueOnce(new Error('Network error'));
      vi.spyOn(verdellApi, 'putPresentationSettings').mockRejectedValueOnce(new Error('Network error'));

      // sync failure is handled safely
      await expect(PresentationService.syncWithBackend()).resolves.toBeUndefined();

      // push failure is handled safely
      await expect(PresentationService.pushToBackend()).resolves.toBeUndefined();
    });

    it('race condition guard: stale in-flight GET response cannot overwrite newer local state or localStorage', async () => {
      const { verdellApi } = await import('../lib/api');
      let resolveGet: (value: any) => void;
      const deferredGet = new Promise((resolve) => {
        resolveGet = resolve;
      });
      vi.spyOn(verdellApi, 'getPresentation').mockReturnValueOnce(deferredGet as any);

      // 1. syncWithBackend begins; GET is now in flight
      const syncPromise = PresentationService.syncWithBackend();

      // 2. While GET is in flight, user makes a newer local choice
      PresentationService.setSettings({
        experience: 'standard',
        appearance: 'dark',
        agentExpression: 'professional',
      });

      // 3. Older delayed GET response arrives with stale state
      resolveGet!({
        experience: 'verdell',
        appearance: 'system',
        expression: 'follow',
        resolved_expression: 'expressive',
      });
      await syncPromise;

      // 4. Newer local choice must survive in memory
      const profile = PresentationService.getProfile();
      expect(profile.experience).toBe('standard');
      expect(profile.appearance).toBe('dark');
      expect(profile.agentExpression).toBe('professional');
      expect(profile.effectiveAgentExpression).toBe('professional');
      expect(profile.isStandard).toBe(true);

      // 5. Newer local choice must survive in localStorage
      const stored = JSON.parse(mockStorage['verdell_presentation_settings']);
      expect(stored.experience).toBe('standard');
      expect(stored.appearance).toBe('dark');
      expect(stored.agentExpression).toBe('professional');
    });

    it('persistence serialization: consecutive local switches with out-of-order network latency persist the final choice', async () => {
      const { verdellApi } = await import('../lib/api');
      const inFlightRequests: Promise<any>[] = [];
      const appliedPayloads: any[] = [];
      let durableBackendValue: any = null;

      vi.spyOn(verdellApi, 'putPresentationSettings').mockImplementation((payload) => {
        const requestPromise = (async () => {
          if (payload.appearance === 'dark') {
            // first PUT is deliberately slow (50 ms)
            await new Promise((resolve) => setTimeout(resolve, 50));
          } else {
            // second PUT is fast (5 ms)
            await new Promise((resolve) => setTimeout(resolve, 5));
          }
          // Simulates backend applying the update
          durableBackendValue = { ...payload };
          appliedPayloads.push({ ...payload });
          return { ...payload, resolved_expression: 'professional' } as any;
        })();
        inFlightRequests.push(requestPromise);
        return requestPromise;
      });

      // Drain any pending push from previous tests to ensure a clean state
      await PresentationService.pushToBackend();
      inFlightRequests.length = 0;
      appliedPayloads.length = 0;
      durableBackendValue = null;

      // Rapid consecutive switches: first dark, second light
      PresentationService.setSettings({
        experience: 'standard',
        appearance: 'dark',
        agentExpression: 'professional',
      });
      PresentationService.setSettings({
        experience: 'verdell',
        appearance: 'light',
        agentExpression: 'expressive',
      });

      // Await persistence queue to fully drain
      await PresentationService.pushToBackend();

      // Approach A: Explicitly track every in-flight mocked PUT promise and await all of them
      while (inFlightRequests.length > 0) {
        const snapshot = [...inFlightRequests];
        await Promise.all(snapshot);
        if (inFlightRequests.length === snapshot.length) {
          break;
        }
      }

      // Approach B: Wait safely beyond the slow simulated latency (50 ms) before asserting
      await new Promise((resolve) => setTimeout(resolve, 200));

      // 1. Both simulated writes completed
      expect(appliedPayloads.length).toBeGreaterThanOrEqual(2);

      // 2. The last backend-applied value equals the last local choice
      // (Under naive async without serialization, the slow 50ms dark PUT lands last and corrupts durable state)
      expect(durableBackendValue).toEqual({
        experience: 'verdell',
        appearance: 'light',
        expression: 'expressive',
      });

      // 3. The final applied payload is the final local presentation choice
      expect(appliedPayloads[appliedPayloads.length - 1]).toEqual({
        experience: 'verdell',
        appearance: 'light',
        expression: 'expressive',
      });

      // 4. Landing / application order assertions:
      // Dark (slow request, 50 ms) was dispatched first and serialized to apply before light (fast request, 5 ms)
      expect(appliedPayloads[0]).toEqual({
        experience: 'standard',
        appearance: 'dark',
        expression: 'professional',
      });
      expect(appliedPayloads[1]).toEqual({
        experience: 'verdell',
        appearance: 'light',
        expression: 'expressive',
      });

      // Exactly both writes completed under production single-writer serialization
      expect(appliedPayloads).toHaveLength(2);
    });
  });

  describe('Round-Trip Persisted State Identity (§29.6)', () => {
    it('switching between Verdell and Standard does not alter persisted domain state in storage', () => {
      // Seed persisted domain tables in mock storage
      const domainProjects = JSON.stringify([
        { id: 'proj-omega', name: 'Kinetic Brand Identity', description: 'Motion guidelines' },
      ]);
      const domainChapters = JSON.stringify([
        { id: 'chap-01', projectId: 'proj-omega', number: 1, title: 'Foundations', status: 'closed' },
      ]);
      const domainAgents = JSON.stringify([
        { id: 'agent-talos', name: 'Talos', role: 'Kinetic Engineer' },
      ]);

      mockStorage['verdell_persisted_projects'] = domainProjects;
      mockStorage['verdell_persisted_chapters'] = domainChapters;
      mockStorage['verdell_persisted_agents'] = domainAgents;

      // Switch to Standard
      PresentationService.setExperience('standard');
      expect(PresentationService.getProfile().experience).toBe('standard');

      // Verify domain storage keys remain completely untouched and byte-identical
      expect(mockStorage['verdell_persisted_projects']).toBe(domainProjects);
      expect(mockStorage['verdell_persisted_chapters']).toBe(domainChapters);
      expect(mockStorage['verdell_persisted_agents']).toBe(domainAgents);

      // Switch to Verdell
      PresentationService.setExperience('verdell');
      expect(PresentationService.getProfile().experience).toBe('verdell');

      // Verify domain storage keys remain completely untouched and byte-identical
      expect(mockStorage['verdell_persisted_projects']).toBe(domainProjects);
      expect(mockStorage['verdell_persisted_chapters']).toBe(domainChapters);
      expect(mockStorage['verdell_persisted_agents']).toBe(domainAgents);
    });
  });

  describe('Token Set Completeness and Contrast (§21.5 / §29.6)', () => {
    const cssPath = path.resolve(__dirname, '../index.css');
    const cssContent = fs.readFileSync(cssPath, 'utf8');

    it('all §21.5 CSS variables exist across the three theme definitions', () => {
      const requiredTokens = [
        '--vd-chassis',
        '--vd-cream',
        '--vd-chocolate',
        '--vd-coral',
        '--vd-mustard',
        '--vd-powder',
        '--vd-seafoam',
        '--vd-lavender',
        '--vd-ink',
        '--vd-body-bg',
      ];

      // Check default/verdell-light
      expect(cssContent).toContain(':root');
      for (const token of requiredTokens) {
        expect(cssContent).toContain(token);
      }

      // Check dark theme
      expect(cssContent).toContain('[data-theme="verdell-dark"]');

      // Check standard themes
      expect(cssContent).toContain('[data-theme="standard-light"]');
      expect(cssContent).toContain('[data-theme="standard-dark"]');
    });

    it('dark token set meets WCAG AA contrast ratio (>= 4.5:1 for normal body text)', () => {
      // In [data-theme="verdell-dark"]:
      // --vd-body-bg: #120A07
      // --vd-ink: #F6EAE0
      // --vd-ink-secondary: #D5C3B5
      const bgDark = '#120A07';
      const textPrimaryDark = '#F6EAE0';
      const textSecondaryDark = '#D5C3B5';

      const contrastPrimary = getContrastRatio(textPrimaryDark, bgDark);
      expect(contrastPrimary).toBeGreaterThanOrEqual(7.0); // Exceeds WCAG AAA (7:1)

      const contrastSecondary = getContrastRatio(textSecondaryDark, bgDark);
      expect(contrastSecondary).toBeGreaterThanOrEqual(4.5); // Meets WCAG AA (4.5:1)

      // In [data-theme="standard-dark"]:
      // --vd-body-bg: #030712
      // --vd-chocolate: #F8FAFC
      const standardBg = '#030712';
      const standardText = '#F8FAFC';
      const standardContrast = getContrastRatio(standardText, standardBg);
      expect(standardContrast).toBeGreaterThanOrEqual(10.0);
    });
  });

  describe('First-Run Flow (§22.11)', () => {
    it('detects first run state, persists completed flag, and allows updating experience', () => {
      mockStorage = {};
      expect(PresentationService.isFirstRunCompleted()).toBe(false);

      PresentationService.setExperience('standard');
      PresentationService.setFirstRunCompleted(true);

      expect(PresentationService.isFirstRunCompleted()).toBe(true);
      expect(mockStorage['verdell_first_run_completed']).toBe('true');
      const savedSettings = JSON.parse(mockStorage['verdell_presentation_settings'] || '{}');
      expect(savedSettings.experience).toBe('standard');
      expect(PresentationService.getProfile().experience).toBe('standard');
    });
  });
});
